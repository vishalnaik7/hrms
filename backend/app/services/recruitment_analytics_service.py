"""Recruitment analytics (Phase 18), computed only from recorded recruitment data: requisitions,
applications, their stage history (``application_events``), interviews and offers. Nothing is
estimated, sampled or simulated; an empty company returns zeros and ``None`` medians.

Scope: ``recruitment:read`` sees the whole company; a hiring manager without it sees only their
own requisitions; others are refused. Candidate names and contact details are never included.

Definitions (all dates in UTC):
- *cohort*: applications created in [from, to] (optionally one requisition or department).
- *funnel*: cohort applications that ever reached each active stage (current stage or any
  stage-history row), then hired / rejected / withdrawn as recorded.
- *time to hire*: days from application to its first ``hired`` event, for hires in [from, to].
- *time to fill*: days from requisition approval (else creation) to its first hire, for
  requisitions whose first hire falls in [from, to].
- *offer acceptance*: offers sent in [from, to]; accepted ÷ (accepted + declined + expired).
"""

import statistics
import uuid
from collections import Counter, defaultdict
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    Application,
    ApplicationEvent,
    Department,
    Interview,
    JobRequisition,
    Offer,
    RecruitmentStage,
)

NOTE = (
    "Computed from recorded requisitions, applications, stage history, interviews and offers. "
    "No estimated or sample data."
)


def _start(d: date) -> datetime:
    return datetime.combine(d, time.min, tzinfo=UTC)


def _end(d: date) -> datetime:
    return datetime.combine(d + timedelta(days=1), time.min, tzinfo=UTC)


def _pct(num: int, den: int) -> str | None:
    return None if den == 0 else f"{num * 100 / den:.1f}"


def _days_stats(values: list[float]) -> dict[str, Any]:
    if not values:
        return {"count": 0, "median_days": None, "average_days": None}
    return {
        "count": len(values),
        "median_days": f"{statistics.median(values):.1f}",
        "average_days": f"{sum(values) / len(values):.1f}",
    }


def _requisition_scope(
    ctx: AuthContext, stmt: Select, requisition_id: uuid.UUID | None, department_id: uuid.UUID | None
):
    stmt = stmt.where(JobRequisition.tenant_id == ctx.tenant_id)
    if not ctx.has(Perm.RECRUITMENT_READ):
        stmt = stmt.where(JobRequisition.hiring_manager_id == ctx.employee_id)
    if requisition_id:
        stmt = stmt.where(JobRequisition.id == requisition_id)
    if department_id:
        stmt = stmt.where(JobRequisition.department_id == department_id)
    return stmt


def analytics(
    db: Session,
    ctx: AuthContext,
    *,
    date_from: date,
    date_to: date,
    requisition_id: uuid.UUID | None = None,
    department_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    if not ctx.has(Perm.RECRUITMENT_READ) and ctx.employee_id is None:
        raise PermissionDeniedError("Recruitment analytics need the recruitment read permission")
    if not ctx.has(Perm.RECRUITMENT_READ):
        mine = db.scalar(
            select(func.count()).where(
                JobRequisition.tenant_id == ctx.tenant_id, JobRequisition.hiring_manager_id == ctx.employee_id
            )
        )
        if not mine:
            raise PermissionDeniedError("Recruitment analytics need the recruitment read permission")
    if date_to < date_from or (date_to - date_from).days > 731:
        raise ValidationFailedError("Choose a range of at most two years", details=[{"field": "to"}])
    lo, hi = _start(date_from), _end(date_to)

    # --- Cohort -------------------------------------------------------------------------------
    cohort_stmt = _requisition_scope(
        ctx,
        select(Application.id, Application.stage_id, Application.status, Application.source, Application.created_at)
        .join(JobRequisition, JobRequisition.id == Application.requisition_id)
        .where(Application.tenant_id == ctx.tenant_id, Application.created_at >= lo, Application.created_at < hi),
        requisition_id,
        department_id,
    )
    cohort = db.execute(cohort_stmt).all()
    ids = [a.id for a in cohort]
    reached: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for a in cohort:
        reached[a.stage_id].add(a.id)
    if ids:
        for app_id, stage_id in db.execute(
            select(ApplicationEvent.application_id, ApplicationEvent.to_stage_id).where(
                ApplicationEvent.tenant_id == ctx.tenant_id,
                ApplicationEvent.application_id.in_(ids),
                ApplicationEvent.to_stage_id.is_not(None),
            )
        ):
            reached[stage_id].add(app_id)
    stages = list(
        db.scalars(
            select(RecruitmentStage)
            .where(RecruitmentStage.tenant_id == ctx.tenant_id, RecruitmentStage.kind == "active")
            .order_by(RecruitmentStage.position)
        )
    )
    statuses = Counter(a.status for a in cohort)
    funnel = []
    prev = len(cohort)
    for s in stages:
        n = len(reached.get(s.id, set()))
        funnel.append({"stage_id": s.id, "key": s.key, "label": s.label, "count": n, "conversion_pct": _pct(n, prev)})
        prev = n
    funnel.append(
        {
            "stage_id": None,
            "key": "hired",
            "label": "Hired",
            "count": statuses["hired"],
            "conversion_pct": _pct(statuses["hired"], prev),
        }
    )

    by_source: dict[str, dict[str, int]] = defaultdict(lambda: {"applications": 0, "hired": 0})
    for a in cohort:
        by_source[a.source]["applications"] += 1
        if a.status == "hired":
            by_source[a.source]["hired"] += 1
    sources = sorted(
        ({"source": k, **v, "hire_rate_pct": _pct(v["hired"], v["applications"])} for k, v in by_source.items()),
        key=lambda x: (-int(x["applications"] or 0), str(x["source"])),
    )

    # --- Hires in range: time to hire, departments ---------------------------------------------
    first_hire = (
        select(ApplicationEvent.application_id, func.min(ApplicationEvent.created_at).label("hired_at"))
        .where(ApplicationEvent.tenant_id == ctx.tenant_id, ApplicationEvent.status == "hired")
        .group_by(ApplicationEvent.application_id)
        .subquery()
    )
    hires = db.execute(
        _requisition_scope(
            ctx,
            select(
                Application.id,
                Application.created_at,
                first_hire.c.hired_at,
                JobRequisition.id.label("rid"),
                JobRequisition.department_id,
            )
            .join(first_hire, first_hire.c.application_id == Application.id)
            .join(JobRequisition, JobRequisition.id == Application.requisition_id)
            .where(Application.tenant_id == ctx.tenant_id, first_hire.c.hired_at >= lo, first_hire.c.hired_at < hi),
            requisition_id,
            department_id,
        )
    ).all()
    tth = [(h.hired_at - h.created_at).total_seconds() / 86400 for h in hires]
    dept_names: dict[uuid.UUID, str] = dict(
        db.execute(select(Department.id, Department.name).where(Department.tenant_id == ctx.tenant_id)).tuples().all()
    )
    by_dept = Counter(h.department_id for h in hires)
    departments = sorted(
        (
            {"department_id": k, "department": dept_names.get(k, "No department"), "hires": v}
            for k, v in by_dept.items()
        ),
        key=lambda x: (-x["hires"], x["department"]),
    )

    # --- Time to fill -------------------------------------------------------------------------------
    req_first = (
        select(Application.requisition_id, func.min(first_hire.c.hired_at).label("filled_at"))
        .join(first_hire, first_hire.c.application_id == Application.id)
        .where(Application.tenant_id == ctx.tenant_id)
        .group_by(Application.requisition_id)
        .subquery()
    )
    fills = db.execute(
        _requisition_scope(
            ctx,
            select(JobRequisition.approved_at, JobRequisition.created_at, req_first.c.filled_at)
            .join(req_first, req_first.c.requisition_id == JobRequisition.id)
            .where(req_first.c.filled_at >= lo, req_first.c.filled_at < hi),
            requisition_id,
            department_id,
        )
    ).all()
    ttf = [(f.filled_at - (f.approved_at or f.created_at)).total_seconds() / 86400 for f in fills]

    # --- Offers and interviews ----------------------------------------------------------------------
    offers = Counter(
        s
        for (s,) in db.execute(
            _requisition_scope(
                ctx,
                select(Offer.status)
                .join(Application, Application.id == Offer.application_id)
                .join(JobRequisition, JobRequisition.id == Application.requisition_id)
                .where(Offer.tenant_id == ctx.tenant_id, Offer.sent_at >= lo, Offer.sent_at < hi),
                requisition_id,
                department_id,
            )
        )
    )
    responded = offers["accepted"] + offers["declined"] + offers["expired"]
    interviews = Counter(
        s
        for (s,) in db.execute(
            _requisition_scope(
                ctx,
                select(Interview.status)
                .join(Application, Application.id == Interview.application_id)
                .join(JobRequisition, JobRequisition.id == Application.requisition_id)
                .where(Interview.tenant_id == ctx.tenant_id, Interview.starts_at >= lo, Interview.starts_at < hi),
                requisition_id,
                department_id,
            )
        )
    )

    # --- Requisitions now ------------------------------------------------------------------------------
    reqs = db.execute(
        _requisition_scope(
            ctx,
            select(
                JobRequisition.status,
                JobRequisition.vacancies,
                JobRequisition.published_at,
                JobRequisition.approved_at,
                JobRequisition.created_at,
            ).where(JobRequisition.status != "archived"),
            requisition_id,
            department_id,
        )
    ).all()
    now = datetime.now(UTC)
    open_reqs = [r for r in reqs if r.status in ("approved", "published", "on_hold")]
    ages = [(now - (r.published_at or r.approved_at or r.created_at)).total_seconds() / 86400 for r in open_reqs]
    rejections = Counter(
        reason
        for (reason,) in db.execute(
            select(Application.rejection_reason).where(
                Application.id.in_(ids) if ids else Application.id.is_(None),
                Application.status == "rejected",
                Application.rejection_reason.is_not(None),
            )
        )
    )

    return {
        "from": date_from,
        "to": date_to,
        "scope": "company" if ctx.has(Perm.RECRUITMENT_READ) else "my_requisitions",
        "note": NOTE,
        "applications": {
            "total": len(cohort),
            "active": statuses["active"],
            "hired": statuses["hired"],
            "rejected": statuses["rejected"],
            "withdrawn": statuses["withdrawn"],
        },
        "funnel": funnel,
        "sources": sources,
        "time_to_hire": _days_stats(tth),
        "time_to_fill": _days_stats(ttf),
        "hires_by_department": departments,
        "offers": {
            "sent": sum(offers.values()),
            "accepted": offers["accepted"],
            "declined": offers["declined"],
            "expired": offers["expired"],
            "pending": offers["sent"],
            "acceptance_rate_pct": _pct(offers["accepted"], responded),
        },
        "interviews": {
            "total": sum(interviews.values()),
            "completed": interviews["completed"],
            "cancelled": interviews["cancelled"],
            "no_show": interviews["no_show"],
            "scheduled": interviews["scheduled"],
            "per_hire": f"{sum(interviews.values()) / len(hires):.1f}" if hires else None,
        },
        "requisitions": {
            "open": len(open_reqs),
            "open_vacancies": sum(r.vacancies for r in open_reqs),
            "by_status": dict(Counter(r.status for r in reqs)),
            "open_age": _days_stats(ages),
        },
        "top_rejection_reasons": [{"reason": r, "count": n} for r, n in rejections.most_common(5)],
    }


def export_rows(db: Session, ctx: AuthContext, **kw: Any) -> tuple[list[str], list[list[Any]]]:
    a = analytics(db, ctx, **kw)
    rows: list[list[Any]] = [["Period", f"{a['from']} to {a['to']}", ""]]
    rows += [["Applications", k, v] for k, v in a["applications"].items()]
    rows += [["Funnel", f["label"], f"{f['count']} ({f['conversion_pct'] or '-'}%)"] for f in a["funnel"]]
    rows += [["Source", s["source"], f"{s['applications']} applications, {s['hired']} hired"] for s in a["sources"]]
    for key in ("time_to_hire", "time_to_fill"):
        t = a[key]
        rows.append([key.replace("_", " ").capitalize(), "median days", t["median_days"] or "-"])
    rows += [["Offers", k, v if v is not None else "-"] for k, v in a["offers"].items()]
    rows += [["Interviews", k, v if v is not None else "-"] for k, v in a["interviews"].items()]
    rows.append(["Requisitions", "open", a["requisitions"]["open"]])
    return ["Section", "Measure", "Value"], rows
