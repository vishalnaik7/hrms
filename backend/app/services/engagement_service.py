"""Engagement analytics and action plans (Phase 14). Surveys, polls and recognition are the
existing Phase 6–7 modules; this adds:

- **Trend**: one engagement score (0–100) per engagement or pulse survey over time, from rating
  (1–5 → 0–100) and 0–10 scale questions. A survey with fewer responses than its minimum group size
  shows no score — the same privacy rule as its results page. Anonymous responses carry no
  department, so the trend is company-wide.
- **Department scores** (Phase 1 hardening): per department for one survey, named responses only,
  with minimum group size and complementary suppression (``department_scores``).
- **Action plans**: findings with owned, dated actions and a status, linked to a survey and/or a
  department. Managed and ticked off by ``engagement:manage``; action owners are notified when
  assigned (they do not edit plans themselves).
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import EMPLOYEE_SURVEYS
from app.core.context import AuthContext
from app.core.errors import NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Department,
    Employee,
    EngagementActionPlan,
    MembershipStatus,
    Survey,
    SurveyAnswer,
    SurveyQuestion,
    SurveyResponse,
    TenantMembership,
)
from app.services import audit_service, notification_service

LOW_SCORE = 60  # below this a survey is flagged for an action plan


def _manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.ENGAGEMENT_MANAGE):
        raise PermissionDeniedError("You cannot manage engagement")


def trend(db: Session, ctx: AuthContext, *, limit: int = 24) -> dict:
    _manage(ctx)
    entitlements.ensure(db, ctx.tenant_id, EMPLOYEE_SURVEYS)
    surveys = db.scalars(
        select(Survey)
        .where(
            Survey.tenant_id == ctx.tenant_id,
            Survey.kind.in_(("engagement", "pulse")),
            Survey.status.in_(("open", "closed", "archived")),
        )
        .order_by(func.coalesce(Survey.opened_at, Survey.created_at).desc())
        .limit(limit)
    ).all()
    points: list[dict[str, Any]] = []
    for s in reversed(surveys):
        n = db.scalar(select(func.count()).select_from(SurveyResponse).where(SurveyResponse.survey_id == s.id)) or 0
        score = None
        if n >= s.min_group_size:
            normalised = case(
                (SurveyQuestion.type == "rating", (SurveyAnswer.number_value - 1) * 25.0),
                else_=SurveyAnswer.number_value * 10.0,
            )
            avg = db.scalar(
                select(func.avg(normalised))
                .select_from(SurveyAnswer)
                .join(SurveyQuestion, SurveyQuestion.id == SurveyAnswer.question_id)
                .where(
                    SurveyQuestion.survey_id == s.id,
                    SurveyQuestion.type.in_(("rating", "scale_10")),
                    SurveyAnswer.number_value.is_not(None),
                )
            )
            score = round(float(avg), 1) if avg is not None else None
        points.append(
            {
                "survey_id": s.id,
                "title": s.title,
                "kind": s.kind,
                "date": (s.opened_at or s.created_at).date(),
                "responses": n,
                "min_group_size": s.min_group_size,
                "score": score,
                "hidden": n < s.min_group_size,
                "low": score is not None and score < LOW_SCORE,
            }
        )
    scored: list[float] = [p["score"] for p in points if p["score"] is not None]
    return {
        "points": points,
        "latest_score": scored[-1] if scored else None,
        "change": round(scored[-1] - scored[-2], 1) if len(scored) >= 2 else None,
        "low_threshold": LOW_SCORE,
        "definition": (
            "Average of rating (1–5 mapped to 0–100) and 0–10 scale answers; "
            "hidden below the survey's minimum group size."
        ),
    }


def _normalised():
    return case(
        (SurveyQuestion.type == "rating", (SurveyAnswer.number_value - 1) * 25.0),
        else_=SurveyAnswer.number_value * 10.0,
    )


def department_scores(db: Session, ctx: AuthContext, survey_id: uuid.UUID) -> dict:
    """Engagement score per department for one survey, from **named** responses only (anonymous
    responses carry no respondent and are only counted). Privacy:
    - a department with fewer named responses than the survey's minimum group size shows no score;
    - complementary suppression: if exactly one department is hidden, the smallest visible one is
      hidden too, so a hidden score cannot be worked out from the others;
    - departments are the respondents' current departments.
    """
    _manage(ctx)
    entitlements.ensure(db, ctx.tenant_id, EMPLOYEE_SURVEYS)
    s = db.scalar(
        select(Survey).where(
            Survey.id == survey_id, Survey.tenant_id == ctx.tenant_id, Survey.kind.in_(("engagement", "pulse"))
        )
    )
    if s is None:
        raise NotFoundError("Survey not found")
    counts: dict[bool, int] = dict(
        db.execute(
            select(SurveyResponse.anonymous, func.count())
            .where(SurveyResponse.survey_id == s.id)
            .group_by(SurveyResponse.anonymous)
        )
        .tuples()
        .all()
    )
    named_resp = (
        select(SurveyResponse.id, Employee.department_id)
        .join(Employee, Employee.id == SurveyResponse.respondent_employee_id)
        .where(SurveyResponse.survey_id == s.id, SurveyResponse.anonymous.is_(False))
        .subquery()
    )
    per_dept = {
        dep: int(n)
        for dep, n in db.execute(
            select(named_resp.c.department_id, func.count()).group_by(named_resp.c.department_id)
        ).all()
    }
    scores: dict[uuid.UUID | None, Any] = dict(
        db.execute(
            select(named_resp.c.department_id, func.avg(_normalised()))
            .select_from(SurveyAnswer)
            .join(named_resp, named_resp.c.id == SurveyAnswer.response_id)
            .join(SurveyQuestion, SurveyQuestion.id == SurveyAnswer.question_id)
            .where(SurveyQuestion.type.in_(("rating", "scale_10")), SurveyAnswer.number_value.is_not(None))
            .group_by(named_resp.c.department_id)
        )
        .tuples()
        .all()
    )
    hidden = {d for d, n in per_dept.items() if n < s.min_group_size}
    visible = sorted((d for d in per_dept if d not in hidden), key=lambda d: (per_dept[d], str(d)))
    if len(hidden) == 1 and visible:
        hidden.add(visible[0])
    names: dict[uuid.UUID, str] = dict(
        db.execute(select(Department.id, Department.name).where(Department.tenant_id == ctx.tenant_id)).tuples().all()
    )
    rows = [
        {
            "department_id": d,
            "department": names.get(d, "No department") if d else "No department",
            "responses": per_dept[d],
            "score": round(float(scores[d]), 1) if scores.get(d) is not None else None,
            "low": scores.get(d) is not None and float(scores[d]) < LOW_SCORE,
        }
        for d in per_dept
        if d not in hidden
    ]
    rows.sort(key=lambda r: r["department"])
    return {
        "survey_id": s.id,
        "title": s.title,
        "min_group_size": s.min_group_size,
        "anonymous_responses": int(counts.get(True, 0)),
        "named_responses": int(counts.get(False, 0)),
        "departments": rows,
        "hidden_departments": len(hidden),
        "note": "Named responses only, by the respondent's current department; groups smaller than the "
        "minimum group size (and one more, when only one would be hidden) show no score.",
    }


def _plan_out(p: EngagementActionPlan) -> dict:
    return {
        "id": p.id,
        "survey_id": p.survey_id,
        "department_id": p.department_id,
        "title": p.title,
        "finding": p.finding,
        "actions": p.actions,
        "status": p.status,
        "owner_user_id": p.owner_user_id,
        "created_at": p.created_at,
        "updated_at": p.updated_at,
    }


def _validate(db: Session, ctx: AuthContext, data: dict) -> list[dict]:
    if data.get("survey_id") and not db.scalar(
        select(Survey.id).where(Survey.id == data["survey_id"], Survey.tenant_id == ctx.tenant_id)
    ):
        raise ValidationFailedError("Unknown survey", details=[{"field": "survey_id"}])
    if data.get("department_id") and not db.scalar(
        select(Department.id).where(Department.id == data["department_id"], Department.tenant_id == ctx.tenant_id)
    ):
        raise ValidationFailedError("Unknown department", details=[{"field": "department_id"}])
    owners = {a["owner_user_id"] for a in data.get("actions") or [] if a.get("owner_user_id")}
    if data.get("owner_user_id"):
        owners.add(data["owner_user_id"])
    if owners:
        active = set(
            db.scalars(
                select(TenantMembership.user_id).where(
                    TenantMembership.tenant_id == ctx.tenant_id,
                    TenantMembership.user_id.in_(owners),
                    TenantMembership.status == MembershipStatus.ACTIVE,
                )
            )
        )
        if active != owners:
            raise ValidationFailedError("Action owners must be active users of the company")
    return [
        {
            "title": a["title"],
            "owner_user_id": str(a["owner_user_id"]) if a.get("owner_user_id") else None,
            "due_date": a["due_date"].isoformat() if a.get("due_date") else None,
            "done": bool(a.get("done")),
        }
        for a in data.get("actions") or []
    ]


def list_plans(db: Session, ctx: AuthContext, status: str | None) -> list[dict]:
    _manage(ctx)
    cond: list[Any] = [EngagementActionPlan.tenant_id == ctx.tenant_id]
    if status:
        cond.append(EngagementActionPlan.status == status)
    rows = db.scalars(select(EngagementActionPlan).where(*cond).order_by(EngagementActionPlan.created_at.desc()))
    return [_plan_out(p) for p in rows]


def save_plan(db: Session, ctx: AuthContext, data: dict, plan_id: uuid.UUID | None = None) -> dict:
    _manage(ctx)
    entitlements.ensure(db, ctx.tenant_id, EMPLOYEE_SURVEYS, write=True)
    actions = _validate(db, ctx, data)
    if plan_id:
        p = db.scalar(
            select(EngagementActionPlan)
            .where(EngagementActionPlan.id == plan_id, EngagementActionPlan.tenant_id == ctx.tenant_id)
            .with_for_update()
        )
        if p is None:
            raise NotFoundError("Action plan not found")
        before = {a["title"] for a in p.actions or []}
    else:
        p = EngagementActionPlan(tenant_id=ctx.tenant_id, created_by=ctx.user_id)
        db.add(p)
        before = set()
    p.survey_id, p.department_id = data.get("survey_id"), data.get("department_id")
    p.title, p.finding = data["title"], data["finding"]
    p.actions, p.owner_user_id = actions, data.get("owner_user_id")
    p.status = data.get("status") or p.status or "open"
    db.flush()
    new_owners = [uuid.UUID(a["owner_user_id"]) for a in actions if a["owner_user_id"] and a["title"] not in before]
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=new_owners,
        type="engagement.action_assigned",
        title=f"You own an engagement action: {p.title}",
        resource_type="engagement_action_plan",
        resource_id=p.id,
        link="/engagement",
        dedupe_key=f"eng:{p.id}:{datetime.now(UTC):%Y%m%d%H%M}",
        exclude_user=ctx.user_id,
    )
    audit_service.record(
        db, ctx=ctx, action="engagement.action_plan_saved", resource_type="engagement_action_plan", resource_id=p.id
    )
    db.commit()
    return _plan_out(p)
