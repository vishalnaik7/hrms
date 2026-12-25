"""Surveys: exit, pulse and engagement (Phase 7).

Features: ``strength.exit_surveys`` (exit), ``strength.employee_pulse`` (pulse) and
``strength.employee_surveys`` (engagement).

Privacy model, fixed when the survey is created:
- **Anonymous**: answers are stored without the respondent's user, employee or invitation, and
  with only the month of submission. The invitation records that the person answered (for
  completion rates and reminders) but not when. Nobody can retrieve individual answers through
  the application or its exports, results are shown only once at least ``min_group_size``
  people have answered, and free-text answers are listed in random order. No audit entry is
  written for an anonymous submission, since it would carry the person and the time.
  Limits (documented): server request logs record that a user called the submit endpoint, and a
  database administrator with access to internal row metadata could try to correlate rows
  written in the same transaction. The application never does either.
- **Identifiable**: answers are stored with the respondent. Individual answers are visible only
  with ``surveys:responses:read`` (every view is audited); aggregated results with
  ``surveys:manage``.

Answers are never used to score people, never appear in employee timelines, and are deleted
``retention_days`` after the survey closes (exit surveys: after submission month).
"""

import random
import uuid
from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Date, String, Uuid, delete, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import EMPLOYEE_SURVEYS, EXIT_SURVEYS, PULSE_SURVEYS
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Department,
    Employee,
    EmployeeStatus,
    Location,
    MembershipStatus,
    OffboardingRecord,
    Permission,
    Survey,
    SurveyAnswer,
    SurveyInvitation,
    SurveyQuestion,
    SurveyResponse,
    TenantMembership,
    User,
    role_permissions,
)
from app.schemas.common import Page
from app.schemas.surveys import (
    CHOICE_TYPES,
    AnswerIn,
    AssignIn,
    IndividualResponse,
    InviteResult,
    MySurvey,
    QuestionOut,
    QuestionResult,
    ResponseIn,
    SurveyDetail,
    SurveyForm,
    SurveyOut,
    SurveyResults,
    SurveyWrite,
)
from app.services import audit_service, notification_service
from app.services.checklist_service import OPEN, company_today

FEATURE_BY_KIND = {"exit": EXIT_SURVEYS, "pulse": PULSE_SURVEYS, "engagement": EMPLOYEE_SURVEYS}

ANONYMOUS_NOTE = (
    "Anonymous: your answers are stored without your name or any link to you, and results are "
    "shown only in groups. The organisation can see whether you answered, not what."
)
NAMED_NOTE = "Not anonymous: your answers are stored with your name and can be read by authorised HR staff."


def _now() -> datetime:
    return datetime.now(UTC)


def _note(s: Survey) -> str:
    return ANONYMOUS_NOTE if s.anonymous else NAMED_NOTE


def _check_feature(db: Session, ctx: AuthContext, kind: str, *, write: bool = False) -> None:
    entitlements.ensure(db, ctx.tenant_id, FEATURE_BY_KIND[kind], write=write)


def _manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.SURVEYS_MANAGE):
        raise PermissionDeniedError("You cannot manage surveys")


def _load(db: Session, ctx: AuthContext, survey_id: uuid.UUID, *, lock: bool = False) -> Survey:
    stmt = select(Survey).where(Survey.id == survey_id, Survey.tenant_id == ctx.tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    s = db.scalar(stmt)
    if s is None:
        raise NotFoundError("Survey not found")
    return s


def _questions(db: Session, survey_id: uuid.UUID) -> list[SurveyQuestion]:
    return list(
        db.scalars(
            select(SurveyQuestion).where(SurveyQuestion.survey_id == survey_id).order_by(SurveyQuestion.position)
        )
    )


def _q_out(q: SurveyQuestion) -> QuestionOut:
    return QuestionOut(id=q.id, position=q.position, text=q.text, type=q.type, options=q.options, required=q.required)


def _counts(db: Session, ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[int, int, int]]:
    if not ids:
        return {}
    inv = db.execute(
        select(
            SurveyInvitation.survey_id,
            func.count().filter(SurveyInvitation.status != "cancelled"),
            func.count().filter(SurveyInvitation.status == "completed"),
        )
        .where(SurveyInvitation.survey_id.in_(ids))
        .group_by(SurveyInvitation.survey_id)
    ).all()
    qs = dict(
        db.execute(
            select(SurveyQuestion.survey_id, func.count())
            .where(SurveyQuestion.survey_id.in_(ids))
            .group_by(SurveyQuestion.survey_id)
        )
        .tuples()
        .all()
    )
    found = {sid: (a, b) for sid, a, b in inv}
    return {sid: (*found.get(sid, (0, 0)), qs.get(sid, 0)) for sid in ids}


def _out(s: Survey, counts: tuple[int, int, int]) -> dict:
    return {
        "id": s.id,
        "kind": s.kind,
        "title": s.title,
        "description": s.description,
        "anonymous": s.anonymous,
        "status": s.status,
        "audience": s.audience,
        "opens_at": s.opens_at,
        "closes_at": s.closes_at,
        "response_days": s.response_days,
        "min_group_size": s.min_group_size,
        "retention_days": s.retention_days,
        "opened_at": s.opened_at,
        "closed_at": s.closed_at,
        "created_at": s.created_at,
        "invited": counts[0],
        "completed": counts[1],
        "question_count": counts[2],
        "privacy_note": _note(s),
    }


def _detail(db: Session, s: Survey) -> SurveyDetail:
    return SurveyDetail(**_out(s, _counts(db, [s.id])[s.id]), questions=[_q_out(q) for q in _questions(db, s.id)])


# --- Administration ---------------------------------------------------------------------


def list_surveys(
    db: Session, ctx: AuthContext, *, kind: str | None, status: str | None, page: int, page_size: int
) -> Page[SurveyOut]:
    _manage(ctx)
    allowed = [k for k, f in FEATURE_BY_KIND.items() if entitlements.allowed(db, ctx.tenant_id, f)]
    conditions: list[Any] = [Survey.tenant_id == ctx.tenant_id, Survey.kind.in_(allowed)]
    if kind:
        conditions.append(Survey.kind == kind)
    if status:
        conditions.append(Survey.status == status)
    total = db.scalar(select(func.count()).select_from(Survey).where(*conditions)) or 0
    rows = list(
        db.scalars(
            select(Survey)
            .where(*conditions)
            .order_by(Survey.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    counts = _counts(db, [s.id for s in rows])
    return Page.build([SurveyOut(**_out(s, counts[s.id])) for s in rows], total, page, page_size)


def get_survey(db: Session, ctx: AuthContext, survey_id: uuid.UUID) -> SurveyDetail:
    _manage(ctx)
    s = _load(db, ctx, survey_id)
    _check_feature(db, ctx, s.kind)
    return _detail(db, s)


def _validate_audience(db: Session, ctx: AuthContext, data: SurveyWrite) -> None:
    for model, ids, field in (
        (Department, data.audience.department_ids, "audience.department_ids"),
        (Location, data.audience.location_ids, "audience.location_ids"),
    ):
        if ids:
            found = set(db.scalars(select(model.id).where(model.tenant_id == ctx.tenant_id, model.id.in_(ids))))
            if found != set(ids):
                raise ValidationFailedError("Invalid audience", details=[{"field": field, "message": "Unknown value"}])


def _set_questions(db: Session, ctx: AuthContext, s: Survey, data: SurveyWrite) -> None:
    db.execute(delete(SurveyQuestion).where(SurveyQuestion.survey_id == s.id))
    for i, q in enumerate(data.questions):
        db.add(
            SurveyQuestion(
                tenant_id=ctx.tenant_id,
                survey_id=s.id,
                position=i,
                text=q.text,
                type=q.type,
                options=q.options,
                required=q.required,
            )
        )


def _apply(s: Survey, data: SurveyWrite) -> None:
    s.title = data.title
    s.description = data.description
    s.audience = data.audience.model_dump(mode="json") if data.kind != "exit" else None
    s.opens_at = data.opens_at
    s.closes_at = data.closes_at
    s.response_days = data.response_days if data.kind == "exit" else None
    s.min_group_size = data.min_group_size
    s.retention_days = data.retention_days


def create_survey(db: Session, ctx: AuthContext, data: SurveyWrite) -> SurveyDetail:
    _manage(ctx)
    _check_feature(db, ctx, data.kind, write=True)
    _validate_audience(db, ctx, data)
    s = Survey(tenant_id=ctx.tenant_id, kind=data.kind, anonymous=data.anonymous, created_by=ctx.user_id)
    _apply(s, data)
    db.add(s)
    db.flush()
    _set_questions(db, ctx, s, data)
    audit_service.record(
        db,
        ctx=ctx,
        action="survey.created",
        resource_type="survey",
        resource_id=s.id,
        metadata={"kind": s.kind, "anonymous": s.anonymous, "questions": len(data.questions)},
    )
    db.commit()
    return _detail(db, s)


def update_survey(db: Session, ctx: AuthContext, survey_id: uuid.UUID, data: SurveyWrite) -> SurveyDetail:
    _manage(ctx)
    s = _load(db, ctx, survey_id, lock=True)
    _check_feature(db, ctx, s.kind, write=True)
    if s.status != "draft":
        raise ConflictError("Only draft surveys can be edited", code="not_draft")
    if data.kind != s.kind or data.anonymous != s.anonymous:
        raise ValidationFailedError("The kind and privacy model of a survey cannot be changed")
    _validate_audience(db, ctx, data)
    _apply(s, data)
    _set_questions(db, ctx, s, data)
    audit_service.record(db, ctx=ctx, action="survey.updated", resource_type="survey", resource_id=s.id)
    db.commit()
    return _detail(db, s)


def _respondents(ctx: AuthContext, audience: dict | None):
    """Active members with an employee record in the audience whose role allows answering."""
    can_respond = (
        select(role_permissions.c.role_id)
        .join(Permission, Permission.id == role_permissions.c.permission_id)
        .where(Permission.code == Perm.SURVEYS_RESPOND.value)
    )
    conditions: list[Any] = [
        TenantMembership.tenant_id == ctx.tenant_id,
        TenantMembership.status == MembershipStatus.ACTIVE,
        TenantMembership.role_id.in_(can_respond),
        Employee.archived_at.is_(None),
        Employee.status != EmployeeStatus.EXITED,
    ]
    if audience and not audience.get("all", True):
        depts = [uuid.UUID(d) for d in audience.get("department_ids", [])]
        locs = [uuid.UUID(x) for x in audience.get("location_ids", [])]
        conditions.append(Employee.department_id.in_(depts) | Employee.location_id.in_(locs))
    return (
        select(TenantMembership.user_id, TenantMembership.employee_id)
        .join(Employee, Employee.id == TenantMembership.employee_id)
        .where(*conditions)
    )


def _invite_audience(db: Session, ctx: AuthContext, s: Survey) -> int:
    rows = _respondents(ctx, s.audience).subquery()
    today = company_today(db, ctx.tenant_id)
    stmt = (
        pg_insert(SurveyInvitation)
        .from_select(
            ["id", "tenant_id", "survey_id", "user_id", "employee_id", "status", "invited_on", "due_on"],
            select(
                func.gen_random_uuid(),
                literal(ctx.tenant_id, Uuid),
                literal(s.id, Uuid),
                rows.c.user_id,
                rows.c.employee_id,
                literal("pending", String),
                literal(today, Date),
                literal(s.closes_at.date() if s.closes_at else None, Date),
            ),
        )
        .on_conflict_do_nothing(index_elements=["survey_id", "user_id"])
        .returning(SurveyInvitation.user_id)
    )
    invited = list(db.scalars(stmt))
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=invited,
        type="survey.invited",
        title="You are invited to answer a survey",
        resource_type="survey",
        resource_id=s.id,
        link=f"/surveys/{s.id}/answer",
        dedupe_key=f"survey-invite:{s.id}",
    )
    return len(invited)


def open_survey(db: Session, ctx: AuthContext, survey_id: uuid.UUID) -> SurveyDetail:
    _manage(ctx)
    s = _load(db, ctx, survey_id, lock=True)
    _check_feature(db, ctx, s.kind, write=True)
    if s.status != "draft":
        raise ConflictError("Only draft surveys can be opened", code="not_draft")
    if s.closes_at and s.closes_at <= _now():
        raise ValidationFailedError("The closing time is in the past")
    s.status, s.opened_at = "open", _now()
    invited = _invite_audience(db, ctx, s) if s.kind != "exit" else 0
    audit_service.record(
        db, ctx=ctx, action="survey.opened", resource_type="survey", resource_id=s.id, metadata={"invited": invited}
    )
    db.commit()
    return _detail(db, s)


def invite_new_members(db: Session, ctx: AuthContext, survey_id: uuid.UUID) -> InviteResult:
    _manage(ctx)
    s = _load(db, ctx, survey_id, lock=True)
    _check_feature(db, ctx, s.kind, write=True)
    if s.kind == "exit" or s.status != "open":
        raise ConflictError("Only open pulse or engagement surveys invite their audience", code="not_open")
    invited = _invite_audience(db, ctx, s)
    if invited:
        audit_service.record(
            db,
            ctx=ctx,
            action="survey.invited",
            resource_type="survey",
            resource_id=s.id,
            metadata={"invited": invited},
        )
    db.commit()
    return InviteResult(invited=invited)


def transition(db: Session, ctx: AuthContext, survey_id: uuid.UUID, action: str) -> SurveyDetail:
    _manage(ctx)
    s = _load(db, ctx, survey_id, lock=True)
    _check_feature(db, ctx, s.kind, write=True)
    allowed = {"close": ("open", "closed"), "archive": ("closed", "archived")}
    if action not in allowed:
        raise NotFoundError("Unknown action")
    source, target = allowed[action]
    if s.status != source:
        raise ConflictError(f"Only {source} surveys can be {target}", code=f"not_{source}")
    s.status = target
    if action == "close":
        s.closed_at = _now()
        db.execute(
            update(SurveyInvitation)
            .where(SurveyInvitation.survey_id == s.id, SurveyInvitation.status == "pending")
            .values(status="cancelled")
        )
    audit_service.record(db, ctx=ctx, action=f"survey.{target}", resource_type="survey", resource_id=s.id)
    db.commit()
    return _detail(db, s)


def assign_exit_survey(db: Session, ctx: AuthContext, survey_id: uuid.UUID, data: AssignIn) -> InviteResult:
    """Invite a leaver (the employee of an open offboarding) to an open exit survey."""
    _manage(ctx)
    if not ctx.has(Perm.OFFBOARDING_READ) and not ctx.has(Perm.OFFBOARDING_MANAGE):
        raise PermissionDeniedError("You cannot view offboarding")
    s = _load(db, ctx, survey_id)
    _check_feature(db, ctx, s.kind, write=True)
    if s.kind != "exit" or s.status != "open":
        raise ConflictError("Only open exit surveys can be assigned", code="not_open_exit_survey")
    rec = db.scalar(
        select(OffboardingRecord).where(
            OffboardingRecord.id == data.offboarding_record_id, OffboardingRecord.tenant_id == ctx.tenant_id
        )
    )
    if rec is None or rec.status not in OPEN:
        raise NotFoundError("Open offboarding not found")
    user_id = db.scalar(
        select(TenantMembership.user_id).where(
            TenantMembership.tenant_id == ctx.tenant_id,
            TenantMembership.employee_id == rec.employee_id,
            TenantMembership.status == MembershipStatus.ACTIVE,
        )
    )
    if user_id is None:
        raise ConflictError("The leaver has no active user account to answer with", code="no_user")
    today = company_today(db, ctx.tenant_id)
    created = db.scalar(
        pg_insert(SurveyInvitation)
        .values(
            id=uuid.uuid4(),
            tenant_id=ctx.tenant_id,
            survey_id=s.id,
            user_id=user_id,
            employee_id=rec.employee_id,
            offboarding_record_id=rec.id,
            status="pending",
            invited_on=today,
            due_on=today + timedelta(days=s.response_days or 14),
        )
        .on_conflict_do_nothing(index_elements=["survey_id", "user_id"])
        .returning(SurveyInvitation.id)
    )
    if created is None:
        raise ConflictError("This person was already invited to this survey", code="already_invited")
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[user_id],
        type="survey.invited",
        title="You are invited to answer an exit survey",
        resource_type="survey",
        resource_id=s.id,
        link=f"/surveys/{s.id}/answer",
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="survey.assigned",
        resource_type="survey",
        resource_id=s.id,
        metadata={"offboarding_id": str(rec.id)},
    )
    db.commit()
    return InviteResult(invited=1)


# --- Answering --------------------------------------------------------------------------


def _accepting(s: Survey) -> bool:
    now = _now()
    return (
        s.status == "open" and (s.opens_at is None or s.opens_at <= now) and (s.closes_at is None or now < s.closes_at)
    )


def my_surveys(db: Session, ctx: AuthContext) -> list[MySurvey]:
    if not ctx.has(Perm.SURVEYS_RESPOND):
        raise PermissionDeniedError("You cannot answer surveys")
    rows = db.execute(
        select(SurveyInvitation, Survey)
        .join(Survey, Survey.id == SurveyInvitation.survey_id)
        .where(
            SurveyInvitation.tenant_id == ctx.tenant_id,
            SurveyInvitation.user_id == ctx.user_id,
            SurveyInvitation.status.in_(("pending", "completed")),
            Survey.status == "open",
        )
        .order_by(SurveyInvitation.status.desc(), Survey.closes_at.nulls_last())
    ).all()
    counts = _counts(db, [s.id for _, s in rows])
    out = []
    for inv, s in rows:
        if not entitlements.allowed(db, ctx.tenant_id, FEATURE_BY_KIND[s.kind]):
            continue
        if inv.status == "pending" and not _accepting(s):
            continue
        out.append(
            MySurvey(
                survey_id=s.id,
                kind=s.kind,
                title=s.title,
                description=s.description,
                anonymous=s.anonymous,
                privacy_note=_note(s),
                status=inv.status,
                due_on=inv.due_on,
                closes_at=s.closes_at,
                question_count=counts[s.id][2],
            )
        )
    return out


def _invitation(db: Session, ctx: AuthContext, s: Survey, *, lock: bool = False) -> SurveyInvitation:
    stmt = select(SurveyInvitation).where(SurveyInvitation.survey_id == s.id, SurveyInvitation.user_id == ctx.user_id)
    if lock:
        stmt = stmt.with_for_update()
    inv = db.scalar(stmt)
    if inv is None:  # not in the audience: indistinguishable from a survey that does not exist
        raise NotFoundError("Survey not found")
    return inv


def form(db: Session, ctx: AuthContext, survey_id: uuid.UUID) -> SurveyForm:
    if not ctx.has(Perm.SURVEYS_RESPOND):
        raise PermissionDeniedError("You cannot answer surveys")
    s = _load(db, ctx, survey_id)
    _invitation(db, ctx, s)
    _check_feature(db, ctx, s.kind)
    return SurveyForm(
        survey_id=s.id,
        title=s.title,
        description=s.description,
        anonymous=s.anonymous,
        privacy_note=_note(s),
        questions=[_q_out(q) for q in _questions(db, s.id)],
    )


def _validate_answers(
    questions: list[SurveyQuestion], answers: list[AnswerIn]
) -> list[tuple[SurveyQuestion, AnswerIn]]:
    by_id = {q.id: q for q in questions}
    seen: set[uuid.UUID] = set()
    out = []
    errors = []
    for a in answers:
        q = by_id.get(a.question_id)
        if q is None or a.question_id in seen:
            errors.append({"field": str(a.question_id), "message": "Unknown or repeated question"})
            continue
        seen.add(q.id)
        n_opts = len(q.options or [])
        ok = {
            "rating": a.number is not None and 1 <= a.number <= 5,
            "scale_10": a.number is not None and 0 <= a.number <= 10,
            "yes_no": a.number in (0, 1),
            "single_choice": a.choices is not None and len(a.choices) == 1 and 0 <= a.choices[0] < n_opts,
            "multi_choice": bool(a.choices)
            and len(set(a.choices or [])) == len(a.choices or [])
            and all(0 <= c < n_opts for c in a.choices or []),
            "text": bool(a.text and a.text.strip()),
        }[q.type]
        if not ok:
            errors.append({"field": str(q.id), "message": "Invalid answer"})
        out.append((q, a))
    missing = [q for q in questions if q.required and q.id not in seen]
    errors += [{"field": str(q.id), "message": "Required"} for q in missing]
    if errors:
        raise ValidationFailedError("Some answers are missing or invalid", details=errors)
    return out


def respond(db: Session, ctx: AuthContext, survey_id: uuid.UUID, data: ResponseIn) -> MySurvey:
    if not ctx.has(Perm.SURVEYS_RESPOND):
        raise PermissionDeniedError("You cannot answer surveys")
    s = _load(db, ctx, survey_id)
    _check_feature(db, ctx, s.kind, write=True)
    inv = _invitation(db, ctx, s, lock=True)  # serialises duplicate submissions
    if inv.status == "completed":
        raise ConflictError("You have already answered this survey", code="already_answered")
    if inv.status != "pending" or not _accepting(s):
        raise ConflictError("This survey is not accepting answers", code="not_open")
    pairs = _validate_answers(_questions(db, s.id), data.answers)
    today = company_today(db, ctx.tenant_id)
    response = SurveyResponse(
        tenant_id=ctx.tenant_id,
        survey_id=s.id,
        anonymous=s.anonymous,
        invitation_id=None if s.anonymous else inv.id,
        respondent_user_id=None if s.anonymous else ctx.user_id,
        respondent_employee_id=None if s.anonymous else inv.employee_id,
        # Anonymous: the month only, so the row cannot be matched to the person by date.
        submitted_on=today.replace(day=1) if s.anonymous else today,
    )
    db.add(response)
    db.flush()
    for q, a in pairs:
        db.add(
            SurveyAnswer(
                tenant_id=ctx.tenant_id,
                response_id=response.id,
                question_id=q.id,
                number_value=a.number if q.type in ("rating", "scale_10", "yes_no") else None,
                text_value=a.text.strip() if q.type == "text" and a.text else None,
                choice_values=a.choices if q.type in CHOICE_TYPES else None,
            )
        )
    inv.status = "completed"
    inv.completed_on = None if s.anonymous else today
    if not s.anonymous:
        audit_service.record(
            db, ctx=ctx, action="survey.answered", resource_type="survey", resource_id=s.id, metadata={"named": True}
        )
    db.commit()
    return next(m for m in my_surveys(db, ctx) if m.survey_id == s.id)


# --- Results ----------------------------------------------------------------------------


def results(db: Session, ctx: AuthContext, survey_id: uuid.UUID) -> SurveyResults:
    _manage(ctx)
    s = _load(db, ctx, survey_id)
    _check_feature(db, ctx, s.kind)
    invited, completed, _ = _counts(db, [s.id])[s.id]
    n = db.scalar(select(func.count()).select_from(SurveyResponse).where(SurveyResponse.survey_id == s.id)) or 0
    hidden = s.anonymous and n < s.min_group_size
    questions: list[QuestionResult] = []
    for q in _questions(db, s.id):
        base = QuestionResult(question_id=q.id, text=q.text, type=q.type, answered=0)
        if hidden:
            questions.append(base)
            continue
        answered = (
            db.scalar(select(func.count()).select_from(SurveyAnswer).where(SurveyAnswer.question_id == q.id)) or 0
        )
        base.answered = answered
        if q.type in ("rating", "scale_10", "yes_no"):
            rows = dict(
                db.execute(
                    select(SurveyAnswer.number_value, func.count())
                    .where(SurveyAnswer.question_id == q.id)
                    .group_by(SurveyAnswer.number_value)
                )
                .tuples()
                .all()
            )
            scale = {"rating": range(1, 6), "scale_10": range(0, 11), "yes_no": range(0, 2)}[q.type]
            labels = {0: "No", 1: "Yes"} if q.type == "yes_no" else {}
            base.distribution = [{"value": v, "label": labels.get(v, str(v)), "count": rows.get(v, 0)} for v in scale]
            if q.type != "yes_no":
                avg = db.scalar(select(func.avg(SurveyAnswer.number_value)).where(SurveyAnswer.question_id == q.id))
                base.average = round(float(avg), 2) if avg is not None else None
        elif q.type in CHOICE_TYPES:
            option = func.jsonb_array_elements_text(SurveyAnswer.choice_values).table_valued("value").alias("opt")
            chosen: dict[Any, int] = dict(
                db.execute(
                    select(option.c.value, func.count())
                    .select_from(SurveyAnswer)
                    .join(option, literal(True))
                    .where(SurveyAnswer.question_id == q.id)
                    .group_by(option.c.value)
                )
                .tuples()
                .all()
            )
            base.distribution = [
                {"value": i, "label": label, "count": chosen.get(str(i), 0)} for i, label in enumerate(q.options or [])
            ]
        else:
            texts: list[str] = list(
                db.scalars(
                    select(func.coalesce(SurveyAnswer.text_value, ""))
                    .where(SurveyAnswer.question_id == q.id, SurveyAnswer.text_value.is_not(None))
                    .limit(500)
                )
            )
            if s.anonymous:
                random.SystemRandom().shuffle(texts)
            base.texts = texts
        questions.append(base)
    return SurveyResults(
        survey_id=s.id,
        anonymous=s.anonymous,
        invited=invited,
        completed=completed,
        responses=n,
        completion_rate=round(completed * 100 / invited, 1) if invited else None,
        min_group_size=s.min_group_size,
        hidden=hidden,
        questions=questions,
    )


def results_rows(db: Session, ctx: AuthContext, survey_id: uuid.UUID) -> Iterator[list[Any]]:
    res = results(db, ctx, survey_id)
    return _results_rows(res)


def _results_rows(res: SurveyResults) -> Iterator[list[Any]]:
    yield ["Question", "Type", "Answer", "Count", "Average"]
    if res.hidden:
        yield [f"Fewer than {res.min_group_size} responses: results are not shown", "", "", "", ""]
        return
    for q in res.questions:
        for d in q.distribution or []:
            yield [q.text, q.type, d["label"], d["count"], q.average if q.average is not None else ""]
        for t in q.texts or []:
            yield [q.text, q.type, t, "", ""]


def _answer_text(q: SurveyQuestion, a: SurveyAnswer) -> str:
    if q.type in CHOICE_TYPES:
        return "; ".join((q.options or [])[i] for i in a.choice_values or [] if i < len(q.options or []))
    if q.type == "yes_no":
        return "Yes" if a.number_value == 1 else "No"
    if q.type == "text":
        return a.text_value or ""
    return str(a.number_value) if a.number_value is not None else ""


def _named_check(db: Session, ctx: AuthContext, survey_id: uuid.UUID) -> Survey:
    if not ctx.has(Perm.SURVEYS_RESPONSES_READ):
        raise PermissionDeniedError("You cannot read individual survey answers")
    s = _load(db, ctx, survey_id)
    _check_feature(db, ctx, s.kind)
    if s.anonymous:
        raise ConflictError("This survey is anonymous: individual answers are not stored with names", code="anonymous")
    return s


def individual_responses(
    db: Session, ctx: AuthContext, survey_id: uuid.UUID, *, page: int, page_size: int
) -> Page[IndividualResponse]:
    s = _named_check(db, ctx, survey_id)
    total = db.scalar(select(func.count()).select_from(SurveyResponse).where(SurveyResponse.survey_id == s.id)) or 0
    rows = db.execute(
        select(SurveyResponse, Employee.employee_code, User.full_name)
        .outerjoin(Employee, Employee.id == SurveyResponse.respondent_employee_id)
        .outerjoin(User, User.id == SurveyResponse.respondent_user_id)
        .where(SurveyResponse.survey_id == s.id)
        .order_by(SurveyResponse.submitted_on.desc(), SurveyResponse.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    questions = {q.id: q for q in _questions(db, s.id)}
    ids = [r.id for r, _, _ in rows]
    answers: dict[uuid.UUID, dict[str, str]] = {i: {} for i in ids}
    for a in db.scalars(select(SurveyAnswer).where(SurveyAnswer.response_id.in_(ids))) if ids else []:
        q = questions[a.question_id]
        answers[a.response_id][q.text] = _answer_text(q, a)
    audit_service.record(
        db,
        ctx=ctx,
        action="survey.responses_viewed",
        resource_type="survey",
        resource_id=s.id,
        metadata={"page": page, "count": len(ids)},
    )
    db.commit()
    return Page.build(
        [
            IndividualResponse(
                response_id=r.id, employee_code=code, full_name=name, submitted_on=r.submitted_on, answers=answers[r.id]
            )
            for r, code, name in rows
        ],
        total,
        page,
        page_size,
    )


def individual_rows(db: Session, ctx: AuthContext, survey_id: uuid.UUID) -> Iterator[list[Any]]:
    s = _named_check(db, ctx, survey_id)
    audit_service.record(db, ctx=ctx, action="survey.responses_exported", resource_type="survey", resource_id=s.id)
    db.commit()
    return _individual_rows(db, s)


def _individual_rows(db: Session, s: Survey) -> Iterator[list[Any]]:
    questions = _questions(db, s.id)
    # Name and employee code only: no other personal data goes into survey exports.
    yield ["Employee code", "Name", "Submitted on", *[q.text for q in questions]]
    rows = db.execute(
        select(SurveyResponse, Employee.employee_code, User.full_name)
        .outerjoin(Employee, Employee.id == SurveyResponse.respondent_employee_id)
        .outerjoin(User, User.id == SurveyResponse.respondent_user_id)
        .where(SurveyResponse.survey_id == s.id)
        .order_by(SurveyResponse.submitted_on, SurveyResponse.id)
        .execution_options(yield_per=500)
    )
    for r, code, name in rows:
        found = {a.question_id: a for a in db.scalars(select(SurveyAnswer).where(SurveyAnswer.response_id == r.id))}
        yield [
            code or "",
            name or "",
            r.submitted_on.isoformat(),
            *[_answer_text(q, found[q.id]) if q.id in found else "" for q in questions],
        ]


# --- Retention (worker) -----------------------------------------------------------------


def purge_expired(db: Session) -> int:
    """Delete answers older than each survey's retention period. Returns responses deleted."""
    deleted = 0
    today = datetime.now(UTC).date()
    surveys = db.scalars(select(Survey).where(Survey.retention_days.is_not(None))).all()
    for s in surveys:
        days = timedelta(days=s.retention_days or 0)
        if s.kind == "exit":
            cutoff: date | None = today - days
            condition = SurveyResponse.submitted_on < cutoff
        elif s.closed_at and s.closed_at.date() + days < today:
            condition = literal(True)
        else:
            continue
        result = db.execute(
            delete(SurveyResponse).where(SurveyResponse.survey_id == s.id, condition).returning(SurveyResponse.id)
        ).all()
        if result:
            deleted += len(result)
            audit_service.record(
                db,
                action="survey.responses_purged",
                resource_type="survey",
                resource_id=s.id,
                tenant_id=s.tenant_id,
                metadata={"responses": len(result)},
            )
    db.commit()
    return deleted
