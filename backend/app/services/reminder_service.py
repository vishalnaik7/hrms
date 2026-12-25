"""Configurable reminder rules (Phase 7, feature ``strength.advanced_notifications``).

Each company can switch on one rule per kind. The worker evaluates enabled rules (``run``);
every reminder has a dedupe key built from the subject and its *scheduled slot*, so running the
same day twice — or two workers at once — never sends a reminder twice, and a missed day is
caught up once, not repeatedly.

Slots for something with a due date: ``days_before`` the due date, then (if
``repeat_every_days``) every N days after it, up to ``max_reminders`` reminders in total. Slots
older than a week are not sent. Pending approvals use the submission date plus ``days_before``
as the first slot and are sent as one digest per reviewer.

Reminders go through the normal notification service, so in-app/e-mail preferences apply and
e-mail subjects stay generic. Titles never contain names, amounts or decisions.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import and_, func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import REMINDER_RULES
from app.core.context import AuthContext
from app.core.errors import PermissionDeniedError
from app.core.permissions import Perm
from app.models import (
    AssetAssignment,
    AttendanceCorrection,
    DocumentCategory,
    Employee,
    EmployeeDocument,
    ExpenseClaim,
    LeaveRequest,
    MembershipStatus,
    OffboardingRecord,
    OffboardingTask,
    OnboardingRecord,
    OnboardingTask,
    OvertimeRequest,
    ReminderRule,
    Survey,
    SurveyInvitation,
    Tenant,
    TenantMembership,
    TravelRequest,
)
from app.models.strength import REMINDER_KINDS
from app.schemas.reminders import ReminderRuleOut, ReminderRuleWrite
from app.services import audit_service, notification_service

DEFAULTS = {
    "onboarding_task_due": (1, 2, 3),
    "pending_approvals": (2, 1, 5),
    "document_expiry": (30, 7, 3),
    "asset_return_due": (3, 2, 3),
    "survey_due": (2, 2, 3),
    "travel_upcoming": (2, None, 1),
}
DESCRIPTIONS = {
    "onboarding_task_due": "Onboarding and offboarding task owners, before a task is due and while it is overdue.",
    "pending_approvals": "Managers with leave, attendance, overtime, expense or travel requests waiting for them.",
    "document_expiry": "Employees whose documents are about to expire.",
    "asset_return_due": "Employees (and the person who assigned it) before an asset is due back.",
    "survey_due": "People who have not answered a survey they were invited to.",
    "travel_upcoming": "Travellers shortly before an approved trip starts.",
}
STALE = timedelta(days=7)


def _require(ctx: AuthContext) -> None:
    if not ctx.has(Perm.REMINDERS_MANAGE):
        raise PermissionDeniedError("You cannot configure reminders")


def _out(kind: str, rule: ReminderRule | None) -> ReminderRuleOut:
    days, repeat, max_n = DEFAULTS[kind]
    return ReminderRuleOut(
        kind=kind,
        description=DESCRIPTIONS[kind],
        enabled=rule.enabled if rule else False,
        days_before=rule.days_before if rule else days,
        repeat_every_days=rule.repeat_every_days if rule else repeat,
        max_reminders=rule.max_reminders if rule else max_n,
        configured=rule is not None,
        last_run_on=rule.last_run_on if rule else None,
    )


def list_rules(db: Session, ctx: AuthContext) -> list[ReminderRuleOut]:
    _require(ctx)
    rules = {r.kind: r for r in db.scalars(select(ReminderRule).where(ReminderRule.tenant_id == ctx.tenant_id))}
    return [_out(k, rules.get(k)) for k in REMINDER_KINDS]


def save_rule(db: Session, ctx: AuthContext, kind: str, data: ReminderRuleWrite) -> ReminderRuleOut:
    _require(ctx)
    values = data.model_dump()
    stmt = pg_insert(ReminderRule).values(
        id=uuid.uuid4(), tenant_id=ctx.tenant_id, kind=kind, updated_by=ctx.user_id, **values
    )
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["tenant_id", "kind"], set_={**values, "updated_by": ctx.user_id, "updated_at": func.now()}
        )
    )
    audit_service.record(
        db, ctx=ctx, action="reminder_rule.saved", resource_type="reminder_rule", resource_id=kind, metadata=values
    )
    db.commit()
    rule = db.scalar(select(ReminderRule).where(ReminderRule.tenant_id == ctx.tenant_id, ReminderRule.kind == kind))
    return _out(kind, rule)


# --- Evaluation (worker) ----------------------------------------------------------------


def slot(today: date, due: date, rule: ReminderRule) -> date | None:
    """The latest reminder slot on or before ``today`` (None if none is due or it is stale)."""
    slots = [due - timedelta(days=rule.days_before)]
    if rule.repeat_every_days:
        slots += [due + timedelta(days=rule.repeat_every_days * k) for k in range(1, rule.max_reminders)]
    slots = sorted(slots)[: rule.max_reminders]
    passed = [s for s in slots if s <= today]
    if not passed or today - passed[-1] > STALE:
        return None
    return passed[-1]


def _users_by_employee(db: Session, tenant_id: uuid.UUID, employee_ids: set[uuid.UUID]) -> dict[Any, uuid.UUID]:
    if not employee_ids:
        return {}
    return dict(
        db.execute(
            select(TenantMembership.employee_id, TenantMembership.user_id).where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.employee_id.in_(employee_ids),
                TenantMembership.status == MembershipStatus.ACTIVE,
            )
        )
        .tuples()
        .all()
    )


def _send(
    db: Session, tenant_id: uuid.UUID, users: list[uuid.UUID | None], kind: str, title: str, key: str, **kw: Any
) -> int:
    return notification_service.notify(
        db, tenant_id=tenant_id, user_ids=users, type=kind, title=title, dedupe_key=key[:120], **kw
    )


def _tasks(db: Session, tenant_id: uuid.UUID, rule: ReminderRule, today: date) -> int:
    sent = 0
    horizon = today + timedelta(days=rule.days_before)
    for name, T, R in (
        ("onboarding", OnboardingTask, OnboardingRecord),
        ("offboarding", OffboardingTask, OffboardingRecord),
    ):
        rows = db.execute(
            select(T.id, T.record_id, T.assignee_user_id, T.due_date)
            .join(R, R.id == T.record_id)
            .where(
                T.tenant_id == tenant_id,
                T.status == "pending",
                T.assignee_user_id.is_not(None),
                T.due_date.is_not(None),
                T.due_date <= horizon,
                R.status.in_(("not_started", "in_progress")),
            )
        ).all()
        for task_id, record_id, user_id, due in rows:
            s = slot(today, due, rule)
            if s is None:
                continue
            overdue = due < today
            sent += _send(
                db,
                tenant_id,
                [user_id],
                f"{name}.task_reminder",
                f"Reminder: a {name} task is {'overdue' if overdue else 'due soon'}",
                f"rule:task:{task_id}:{s.isoformat()}",
                resource_type=name,
                resource_id=record_id,
                link=f"/{name}/{record_id}",
            )
    return sent


def _approvals(db: Session, tenant_id: uuid.UUID, rule: ReminderRule, today: date) -> int:
    """One digest per reviewer (the requester's manager) listing how many requests wait."""
    threshold = datetime.combine(today - timedelta(days=rule.days_before), datetime.min.time(), tzinfo=UTC)
    pending: list[Any] = []
    for model, statuses, submitted in (
        (LeaveRequest, ("pending",), LeaveRequest.created_at),
        (AttendanceCorrection, ("pending",), AttendanceCorrection.created_at),
        (OvertimeRequest, ("pending",), OvertimeRequest.created_at),
        (ExpenseClaim, ("submitted", "under_review"), ExpenseClaim.submitted_at),
        (TravelRequest, ("submitted", "under_review"), TravelRequest.submitted_at),
    ):
        pending += (
            db.execute(
                select(model.employee_id).where(
                    model.tenant_id == tenant_id, model.status.in_(statuses), submitted <= threshold
                )
            )
            .scalars()
            .all()
        )
    if not pending:
        return 0
    managers = dict(
        db.execute(select(Employee.id, Employee.manager_id).where(Employee.id.in_(set(pending)))).tuples().all()
    )
    counts: dict[uuid.UUID, int] = {}
    for emp in pending:
        mgr = managers.get(emp)
        if mgr:
            counts[mgr] = counts.get(mgr, 0) + 1
    users = _users_by_employee(db, tenant_id, set(counts))
    bucket = today.toordinal() // (rule.repeat_every_days or 1)
    sent = 0
    for mgr, n in counts.items():
        sent += _send(
            db,
            tenant_id,
            [users.get(mgr)],
            "approvals.reminder",
            f"Reminder: {n} request{'s' if n > 1 else ''} waiting for your approval",
            f"rule:approvals:{mgr}:{bucket}",
            link="/approvals",
        )
    return sent


def _documents(db: Session, tenant_id: uuid.UUID, rule: ReminderRule, today: date) -> int:
    rows = db.execute(
        select(EmployeeDocument.id, EmployeeDocument.employee_id, EmployeeDocument.expires_on)
        .join(DocumentCategory, DocumentCategory.id == EmployeeDocument.category_id)
        .where(
            EmployeeDocument.tenant_id == tenant_id,
            EmployeeDocument.status == "active",
            EmployeeDocument.expires_on.is_not(None),
            EmployeeDocument.expires_on <= today + timedelta(days=rule.days_before),
            EmployeeDocument.expires_on >= today - timedelta(days=30),
        )
    ).all()
    users = _users_by_employee(db, tenant_id, {r[1] for r in rows})
    sent = 0
    for doc_id, emp, expires in rows:
        s = slot(today, expires, rule)
        if s is not None:
            sent += _send(
                db,
                tenant_id,
                [users.get(emp)],
                "document.expiry_reminder",
                "Reminder: a document on your record expires soon"
                if expires >= today
                else "Reminder: a document has expired",
                f"rule:doc:{doc_id}:{s.isoformat()}",
                link="/profile",
            )
    return sent


def _assets(db: Session, tenant_id: uuid.UUID, rule: ReminderRule, today: date) -> int:
    rows = db.execute(
        select(
            AssetAssignment.id,
            AssetAssignment.employee_id,
            AssetAssignment.assigned_by,
            AssetAssignment.expected_return_date,
        ).where(
            AssetAssignment.tenant_id == tenant_id,
            AssetAssignment.returned_at.is_(None),
            AssetAssignment.expected_return_date.is_not(None),
            AssetAssignment.expected_return_date <= today + timedelta(days=rule.days_before),
        )
    ).all()
    users = _users_by_employee(db, tenant_id, {r[1] for r in rows})
    sent = 0
    for assignment_id, emp, assigned_by, due in rows:
        s = slot(today, due, rule)
        if s is not None:
            sent += _send(
                db,
                tenant_id,
                [users.get(emp), assigned_by],
                "asset.return_reminder",
                "Reminder: a company asset is due back" if due >= today else "Reminder: a company asset is overdue",
                f"rule:asset:{assignment_id}:{s.isoformat()}",
                link="/my-assets",
            )
    return sent


def _surveys(db: Session, tenant_id: uuid.UUID, rule: ReminderRule, today: date) -> int:
    due = func.coalesce(SurveyInvitation.due_on, func.date(Survey.closes_at))
    rows = db.execute(
        select(SurveyInvitation.id, SurveyInvitation.user_id, Survey.id, due)
        .join(Survey, Survey.id == SurveyInvitation.survey_id)
        .where(
            SurveyInvitation.tenant_id == tenant_id,
            SurveyInvitation.status == "pending",
            Survey.status == "open",
            due.is_not(None),
            due <= today + timedelta(days=rule.days_before),
        )
    ).all()
    sent = 0
    for inv_id, user_id, survey_id, due_on in rows:
        s = slot(today, due_on, rule)
        if s is not None:
            sent += _send(
                db,
                tenant_id,
                [user_id],
                "survey.reminder",
                "Reminder: a survey is waiting for your answers",
                f"rule:survey:{inv_id}:{s.isoformat()}",
                link=f"/surveys/{survey_id}/answer",
            )
    return sent


def _travel(db: Session, tenant_id: uuid.UUID, rule: ReminderRule, today: date) -> int:
    rows = db.execute(
        select(TravelRequest.id, TravelRequest.employee_id, TravelRequest.start_date).where(
            TravelRequest.tenant_id == tenant_id,
            TravelRequest.status == "approved",
            TravelRequest.start_date >= today,
            TravelRequest.start_date <= today + timedelta(days=rule.days_before),
        )
    ).all()
    users = _users_by_employee(db, tenant_id, {r[1] for r in rows})
    sent = 0
    for trip_id, emp, start in rows:
        s = slot(today, start, rule)
        if s is not None:
            sent += _send(
                db,
                tenant_id,
                [users.get(emp)],
                "travel.reminder",
                "Reminder: your approved trip starts soon",
                f"rule:travel:{trip_id}:{s.isoformat()}",
                link=f"/travel/{trip_id}",
            )
    return sent


EVALUATORS = {
    "onboarding_task_due": _tasks,
    "pending_approvals": _approvals,
    "document_expiry": _documents,
    "asset_return_due": _assets,
    "survey_due": _surveys,
    "travel_upcoming": _travel,
}


def run(db: Session, now: datetime | None = None) -> int:
    """Evaluate every enabled rule of every active company. Idempotent (dedupe keys)."""
    now = now or datetime.now(UTC)
    sent = 0
    tenants = db.execute(
        select(Tenant.id, Tenant.timezone)
        .join(ReminderRule, and_(ReminderRule.tenant_id == Tenant.id, ReminderRule.enabled.is_(True)))
        .where(Tenant.status == "active")
        .distinct()
    ).all()
    for tenant_id, tz in tenants:
        if not entitlements.allowed(db, tenant_id, REMINDER_RULES):
            continue
        try:
            today = now.astimezone(ZoneInfo(tz)).date()
        except Exception:
            today = now.date()
        rules = db.scalars(
            select(ReminderRule).where(ReminderRule.tenant_id == tenant_id, ReminderRule.enabled.is_(True))
        ).all()
        for rule in rules:
            sent += EVALUATORS[rule.kind](db, tenant_id, rule, today)
            rule.last_run_on = today
        db.commit()
    return sent
