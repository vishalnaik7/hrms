"""Learning assessments (Phase 19, module 12).

HR (``learning:manage``) writes one assessment per course: single-choice, multiple-choice and
true/false questions with points, a pass mark, an attempt limit and an optional time limit. Once
anyone has attempted it, its questions are frozen (a published test never changes under people).

A learner with an open enrolment starts an attempt and receives the questions **without** the
correct answers; answers are graded on the server (all-or-nothing per question). The time limit is
enforced on the server: a submission after the deadline is recorded as expired and does not pass.
A pass sets the enrolment score and, when the assessment is required, completes the course
(certificate, skills, learning paths). Results are visible to the learner and to HR.
"""

import secrets
import uuid
from datetime import UTC, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import AssessmentAttempt, AssessmentQuestion, Course, Employee, Enrolment, LearningAssessment
from app.services import audit_service

GRACE = timedelta(seconds=30)


def _now() -> datetime:
    return datetime.now(UTC)


def _manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.LEARNING_MANAGE):
        raise PermissionDeniedError("You cannot manage assessments")


def _course(db: Session, ctx: AuthContext, course_id: uuid.UUID) -> Course:
    c = db.scalar(select(Course).where(Course.id == course_id, Course.tenant_id == ctx.tenant_id))
    if c is None or (c.status != "published" and not ctx.has(Perm.LEARNING_MANAGE)):
        raise NotFoundError("Course not found")
    return c


def _assessment(db: Session, ctx: AuthContext, course_id: uuid.UUID, *, lock: bool = False) -> LearningAssessment:
    stmt = select(LearningAssessment).where(
        LearningAssessment.course_id == course_id, LearningAssessment.tenant_id == ctx.tenant_id
    )
    a = db.scalar(stmt.with_for_update() if lock else stmt)
    if a is None or (a.status != "published" and not ctx.has(Perm.LEARNING_MANAGE)):
        raise NotFoundError("Assessment not found")
    return a


def _questions(db: Session, assessment_id: uuid.UUID) -> list[AssessmentQuestion]:
    return list(
        db.scalars(
            select(AssessmentQuestion)
            .where(AssessmentQuestion.assessment_id == assessment_id)
            .order_by(AssessmentQuestion.position)
        )
    )


def _attempt_count(db: Session, assessment_id: uuid.UUID) -> int:
    return (
        db.scalar(
            select(func.count()).select_from(AssessmentAttempt).where(AssessmentAttempt.assessment_id == assessment_id)
        )
        or 0
    )


def _out(db: Session, a: LearningAssessment, *, with_answers: bool) -> dict[str, Any]:
    qs = _questions(db, a.id)
    return {
        "id": a.id,
        "course_id": a.course_id,
        "title": a.title,
        "instructions": a.instructions,
        "pass_mark": a.pass_mark,
        "max_attempts": a.max_attempts,
        "time_limit_minutes": a.time_limit_minutes,
        "required_for_completion": a.required_for_completion,
        "status": a.status,
        "questions_count": len(qs),
        "total_points": sum(q.points for q in qs),
        "attempts": _attempt_count(db, a.id),
        "questions": [_question_out(q, with_answers=with_answers) for q in qs] if with_answers else [],
    }


def _question_out(q: AssessmentQuestion, *, with_answers: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": q.id,
        "kind": q.kind,
        "prompt": q.prompt,
        "options": q.options,
        "points": q.points,
    }
    if with_answers:
        out.update(correct=q.correct, explanation=q.explanation, position=q.position)
    return out


def get_for_manager(db: Session, ctx: AuthContext, course_id: uuid.UUID) -> dict[str, Any] | None:
    _manage(ctx)
    _course(db, ctx, course_id)
    a = db.scalar(
        select(LearningAssessment).where(
            LearningAssessment.course_id == course_id, LearningAssessment.tenant_id == ctx.tenant_id
        )
    )
    return _out(db, a, with_answers=True) if a else None


def _validate_question(q: dict[str, Any]) -> dict[str, Any]:
    kind = q["kind"]
    if kind == "true_false":
        options = [{"id": "true", "text": "True"}, {"id": "false", "text": "False"}]
    else:
        options = []
        for i, o in enumerate(q.get("options") or []):
            text_ = (o.get("text") or "").strip()
            if not text_:
                raise ValidationFailedError("Options cannot be empty", code="invalid_question")
            options.append({"id": str(o.get("id") or chr(97 + i))[:8], "text": text_[:500]})
        if not 2 <= len(options) <= 8:
            raise ValidationFailedError("A question needs 2 to 8 options", code="invalid_question")
        if len({o["id"] for o in options}) != len(options):
            raise ValidationFailedError("Option ids must be unique", code="invalid_question")
    ids = {o["id"] for o in options}
    correct = list(dict.fromkeys(str(c) for c in q.get("correct") or []))
    if not correct or not set(correct) <= ids:
        raise ValidationFailedError("Mark the correct answer among the options", code="invalid_question")
    if kind in ("single", "true_false") and len(correct) != 1:
        raise ValidationFailedError("This question has exactly one correct answer", code="invalid_question")
    prompt = (q.get("prompt") or "").strip()
    if len(prompt) < 3:
        raise ValidationFailedError("Write the question", code="invalid_question")
    return {
        "kind": kind,
        "prompt": prompt,
        "options": options,
        "correct": correct,
        "points": q.get("points") or 1,
        "explanation": (q.get("explanation") or "").strip() or None,
    }


def save(db: Session, ctx: AuthContext, course_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    """Create or replace the assessment of a course (settings and, while unused, questions)."""
    _manage(ctx)
    c = _course(db, ctx, course_id)
    a = db.scalar(
        select(LearningAssessment)
        .where(LearningAssessment.course_id == c.id, LearningAssessment.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    used = bool(a and _attempt_count(db, a.id))
    if a is None:
        a = LearningAssessment(tenant_id=ctx.tenant_id, course_id=c.id, created_by=ctx.user_id, title=data["title"])
        db.add(a)
        db.flush()
    a.title = data["title"].strip()
    a.instructions = (data.get("instructions") or "").strip() or None
    a.pass_mark, a.max_attempts = data["pass_mark"], data["max_attempts"]
    a.time_limit_minutes = data.get("time_limit_minutes")
    a.required_for_completion = bool(data.get("required_for_completion", True))
    if data.get("questions") is not None:
        if used:
            raise ConflictError("People have taken this assessment; its questions are frozen", code="assessment_in_use")
        cleaned = [_validate_question(q) for q in data["questions"]]
        if len(cleaned) > 100:
            raise ValidationFailedError("At most 100 questions", code="invalid_question")
        for old in _questions(db, a.id):
            db.delete(old)
        db.flush()
        for pos, q in enumerate(cleaned):
            db.add(AssessmentQuestion(tenant_id=ctx.tenant_id, assessment_id=a.id, position=pos, **q))
    status = data.get("status")
    if status and status != a.status:
        if status == "published":
            db.flush()
            if not _questions(db, a.id):
                raise ConflictError("Add questions before publishing", code="no_questions")
        a.status = status
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="learning.assessment_saved",
        resource_type="course",
        resource_id=c.id,
        metadata={"status": a.status, "pass_mark": a.pass_mark, "questions_changed": data.get("questions") is not None},
    )
    db.commit()
    return _out(db, a, with_answers=True)


def requires_pass(db: Session, course_id: uuid.UUID) -> bool:
    """True when the course's completion depends on passing its published assessment."""
    return bool(
        db.scalar(
            select(LearningAssessment.id).where(
                LearningAssessment.course_id == course_id,
                LearningAssessment.status == "published",
                LearningAssessment.required_for_completion.is_(True),
            )
        )
    )


# --- Taking it ----------------------------------------------------------------------------------


def _my_enrolment(db: Session, ctx: AuthContext, course_id: uuid.UUID) -> Enrolment:
    if ctx.employee_id is None:
        raise ConflictError("Your account is not linked to an employee", code="no_employee")
    e = db.scalar(
        select(Enrolment)
        .where(
            Enrolment.tenant_id == ctx.tenant_id,
            Enrolment.course_id == course_id,
            Enrolment.employee_id == ctx.employee_id,
            Enrolment.status.in_(("enrolled", "in_progress")),
        )
        .with_for_update()
    )
    if e is None:
        raise ConflictError("Enrol in the course before taking its assessment", code="not_enrolled")
    return e


def _attempt_out(db: Session, t: AssessmentAttempt, a: LearningAssessment, *, questions: bool) -> dict[str, Any]:
    out: dict[str, Any] = {
        "id": t.id,
        "assessment_id": a.id,
        "attempt_no": t.attempt_no,
        "status": t.status,
        "started_at": t.started_at,
        "deadline_at": t.deadline_at,
        "submitted_at": t.submitted_at,
        "score_pct": t.score_pct,
        "score_points": t.score_points,
        "max_points": t.max_points,
        "passed": t.passed,
        "pass_mark": a.pass_mark,
        "attempts_left": max(0, a.max_attempts - t.attempt_no) if t.status != "in_progress" else None,
    }
    if questions:
        by_id = {str(q.id): q for q in _questions(db, a.id)}
        out["questions"] = [_question_out(by_id[i], with_answers=False) for i in t.question_ids if i in by_id]
        out["answers"] = t.answers
    return out


def my_status(db: Session, ctx: AuthContext, course_id: uuid.UUID) -> dict[str, Any]:
    """The learner's view: settings (no questions) and their attempts."""
    _course(db, ctx, course_id)
    a = _assessment(db, ctx, course_id)
    attempts = list(
        db.scalars(
            select(AssessmentAttempt)
            .where(AssessmentAttempt.assessment_id == a.id, AssessmentAttempt.employee_id == ctx.employee_id)
            .order_by(AssessmentAttempt.created_at)
        )
    )
    info = _out(db, a, with_answers=False)
    return {**info, "my_attempts": [_attempt_out(db, t, a, questions=False) for t in attempts]}


def start(db: Session, ctx: AuthContext, course_id: uuid.UUID) -> dict[str, Any]:
    _course(db, ctx, course_id)
    a = _assessment(db, ctx, course_id)
    if a.status != "published":
        raise ConflictError("This assessment is not open", code="not_published")
    e = _my_enrolment(db, ctx, course_id)
    attempts = list(
        db.scalars(
            select(AssessmentAttempt)
            .where(AssessmentAttempt.enrolment_id == e.id)
            .order_by(AssessmentAttempt.attempt_no)
            .with_for_update()
        )
    )
    open_ = next((t for t in attempts if t.status == "in_progress"), None)
    if open_ is not None:
        if open_.deadline_at is None or _now() <= open_.deadline_at + GRACE:
            return _attempt_out(db, open_, a, questions=True)
        _expire(db, ctx, open_, a)
    if any(t.passed for t in attempts):
        raise ConflictError("You have already passed this assessment", code="already_passed")
    if len(attempts) >= a.max_attempts:
        raise ConflictError("No attempts left", code="no_attempts_left")
    qs = _questions(db, a.id)
    if not qs:
        raise ConflictError("This assessment has no questions", code="no_questions")
    order = [str(q.id) for q in qs]
    secrets.SystemRandom().shuffle(order)
    now = _now()
    t = AssessmentAttempt(
        tenant_id=ctx.tenant_id,
        assessment_id=a.id,
        enrolment_id=e.id,
        employee_id=e.employee_id,
        attempt_no=len(attempts) + 1,
        question_ids=order,
        started_at=now,
        deadline_at=now + timedelta(minutes=a.time_limit_minutes) if a.time_limit_minutes else None,
        answers={},
    )
    try:
        with db.begin_nested():
            db.add(t)
            db.flush()
    except IntegrityError:
        raise ConflictError("An attempt is already open", code="attempt_open") from None
    if e.status == "enrolled":
        e.status = "in_progress"
    audit_service.record(
        db,
        ctx=ctx,
        action="learning.assessment_started",
        resource_type="course_enrolment",
        resource_id=e.id,
        metadata={"attempt_no": t.attempt_no},
    )
    db.commit()
    return _attempt_out(db, t, a, questions=True)


def _expire(db: Session, ctx: AuthContext, t: AssessmentAttempt, a: LearningAssessment) -> None:
    t.status, t.submitted_at, t.passed = "expired", _now(), False
    audit_service.record(
        db,
        ctx=ctx,
        action="learning.assessment_expired",
        resource_type="course_enrolment",
        resource_id=t.enrolment_id,
        metadata={"attempt_no": t.attempt_no},
    )
    db.flush()


def submit(
    db: Session, ctx: AuthContext, course_id: uuid.UUID, attempt_id: uuid.UUID, answers: dict[str, list[str]]
) -> dict[str, Any]:
    from app.services import learning_service  # noqa: PLC0415 - import cycle

    _course(db, ctx, course_id)
    a = _assessment(db, ctx, course_id)
    t = db.scalar(
        select(AssessmentAttempt)
        .where(
            AssessmentAttempt.id == attempt_id,
            AssessmentAttempt.assessment_id == a.id,
            AssessmentAttempt.tenant_id == ctx.tenant_id,
        )
        .with_for_update()
    )
    if t is None or t.employee_id != ctx.employee_id:
        raise NotFoundError("Attempt not found")
    if t.status != "in_progress":
        raise ConflictError("This attempt is already closed", code="attempt_closed")
    if t.deadline_at is not None and _now() > t.deadline_at + GRACE:
        _expire(db, ctx, t, a)
        db.commit()
        raise ConflictError("The time limit has passed; this attempt does not count as a pass", code="time_up")
    by_id = {str(q.id): q for q in _questions(db, a.id) if str(q.id) in set(t.question_ids)}
    unknown = set(answers) - set(by_id)
    if unknown:
        raise ValidationFailedError("Answers refer to questions outside this attempt", code="invalid_answers")
    clean: dict[str, list[str]] = {}
    score = maxp = 0
    for qid, q in by_id.items():
        valid = {o["id"] for o in q.options}
        given = list(dict.fromkeys(str(x) for x in answers.get(qid) or []))
        if not set(given) <= valid:
            raise ValidationFailedError("An answer is not one of the options", code="invalid_answers")
        if q.kind in ("single", "true_false") and len(given) > 1:
            raise ValidationFailedError("Choose one answer", code="invalid_answers")
        clean[qid] = given
        maxp += q.points
        if set(given) == set(q.correct):
            score += q.points
    pct = (Decimal(score) * 100 / Decimal(maxp)).quantize(Decimal("0.01"), ROUND_HALF_UP) if maxp else Decimal(0)
    t.answers, t.score_points, t.max_points, t.score_pct = clean, score, maxp, pct
    t.passed = pct >= a.pass_mark
    t.status, t.submitted_at = "submitted", _now()
    e = db.get_one(Enrolment, t.enrolment_id)
    audit_service.record(
        db,
        ctx=ctx,
        action="learning.assessment_submitted",
        resource_type="course_enrolment",
        resource_id=e.id,
        metadata={"attempt_no": t.attempt_no, "score_pct": str(pct), "passed": t.passed},
    )
    if t.passed:
        e.score = pct
        if a.required_for_completion and e.status in ("enrolled", "in_progress"):
            learning_service.complete_enrolment(db, ctx, e, db.get_one(Course, e.course_id), verified_by=None)
    db.commit()
    out = _attempt_out(db, t, a, questions=False)
    # After submitting, show which answers were right (the attempt is closed).
    out["review"] = [
        {
            "question_id": qid,
            "correct": set(clean[qid]) == set(q.correct),
            "correct_options": q.correct,
            "explanation": q.explanation,
        }
        for qid, q in by_id.items()
    ]
    out["enrolment_status"] = e.status
    return out


def results(db: Session, ctx: AuthContext, course_id: uuid.UUID) -> list[dict[str, Any]]:
    """Every attempt of a course's assessment (HR and learning readers)."""
    if not ctx.has_any(Perm.LEARNING_MANAGE, Perm.LEARNING_READ_ALL):
        raise PermissionDeniedError("You cannot see assessment results")
    _course(db, ctx, course_id)
    a = _assessment(db, ctx, course_id)
    rows = db.execute(
        select(AssessmentAttempt, Employee)
        .join(Employee, Employee.id == AssessmentAttempt.employee_id)
        .where(AssessmentAttempt.assessment_id == a.id)
        .order_by(AssessmentAttempt.created_at.desc())
        .limit(1000)
    ).tuples()
    return [
        {**_attempt_out(db, t, a, questions=False), "employee_id": emp.id, "employee_name": emp.full_name}
        for t, emp in rows
    ]
