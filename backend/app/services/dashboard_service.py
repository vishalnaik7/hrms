from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, joinedload

from app.billing import usage
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.permissions import Perm
from app.core.redis import cache_get_json, cache_set_json
from app.models import (
    AuditLog,
    Department,
    Designation,
    Employee,
    EmployeeStatus,
    InvitationStatus,
    Location,
    Team,
    TenantMembership,
    User,
    UserImport,
    UserInvitation,
)
from app.repositories.employee_repository import reporting_line_ids
from app.schemas.dashboard import (
    AdminActivity,
    AdminOverview,
    CompanyDashboard,
    CountBucket,
    SelfDashboard,
    TeamDashboard,
    UsageItem,
)
from app.schemas.employee import EmployeeRef
from app.schemas.user import AccountStatus
from app.services.employee_service import dashboard_cache_key, to_list_item
from app.services.user_service import status_condition


def _current(org_id) -> list:
    return [
        Employee.tenant_id == org_id,
        Employee.archived_at.is_(None),
        Employee.status != EmployeeStatus.EXITED,
    ]


def _buckets(rows) -> list[CountBucket]:
    return [CountBucket(label=label or "Unassigned", count=count) for label, count in rows]


def _month_starts(n: int, today: date) -> list[date]:
    months = []
    year, month = today.year, today.month
    for _ in range(n):
        months.append(date(year, month, 1))
        month -= 1
        if month == 0:
            year, month = year - 1, 12
    return list(reversed(months))


def company_dashboard(db: Session, ctx: AuthContext) -> CompanyDashboard:
    key = dashboard_cache_key(ctx.tenant_id)
    if cached := cache_get_json(key):
        return CompanyDashboard.model_validate(cached)

    org = ctx.tenant_id
    current = _current(org)
    today = date.today()

    headcount, active, probation, on_notice, new_joiners = db.execute(
        select(
            func.count(),
            func.count().filter(Employee.status == EmployeeStatus.ACTIVE),
            func.count().filter(Employee.status == EmployeeStatus.PROBATION),
            func.count().filter(Employee.status == EmployeeStatus.ON_NOTICE),
            func.count().filter(Employee.date_of_joining >= today - timedelta(days=30)),
        ).where(*current)
    ).one()

    by_department = db.execute(
        select(Department.name, func.count())
        .select_from(Employee)
        .outerjoin(Department, Department.id == Employee.department_id)
        .where(*current)
        .group_by(Department.name)
        .order_by(func.count().desc())
    ).all()
    by_location = db.execute(
        select(Location.name, func.count())
        .select_from(Employee)
        .outerjoin(Location, Location.id == Employee.location_id)
        .where(*current)
        .group_by(Location.name)
        .order_by(func.count().desc())
    ).all()
    by_type = db.execute(
        select(Employee.employment_type, func.count()).where(*current).group_by(Employee.employment_type)
    ).all()

    months = _month_starts(12, today)
    month_col = func.date_trunc("month", Employee.date_of_joining)
    joined: dict[Any, int] = dict(
        db.execute(  # type: ignore[arg-type]  # rows are (month, count) pairs
            select(month_col, func.count())
            .where(Employee.tenant_id == org, Employee.archived_at.is_(None), Employee.date_of_joining >= months[0])
            .group_by(month_col)
        ).all()
    )
    joined = {k.date() if isinstance(k, datetime) else k: v for k, v in joined.items()}

    result = CompanyDashboard(
        headcount=headcount,
        active=active,
        probation=probation,
        on_notice=on_notice,
        new_joiners_30d=new_joiners,
        by_department=_buckets(by_department),
        by_location=_buckets(by_location),
        by_employment_type=[CountBucket(label=t.value, count=c) for t, c in by_type],
        joiners_by_month=[CountBucket(label=m.strftime("%b %Y"), count=joined.get(m, 0)) for m in months],
        generated_at=datetime.now(UTC),
    )
    cache_set_json(key, result.model_dump(mode="json"), get_settings().dashboard_cache_seconds)
    return result


def team_dashboard(db: Session, ctx: AuthContext) -> TeamDashboard:
    if ctx.employee_id is None:
        return TeamDashboard(team_size=0, direct_reports=0, by_status=[], by_designation=[], direct_report_list=[])
    org = ctx.tenant_id
    team = [
        Employee.tenant_id == org,
        Employee.archived_at.is_(None),
        Employee.id.in_(reporting_line_ids(org, ctx.employee_id)),
    ]

    team_size = db.scalar(select(func.count()).select_from(Employee).where(*team)) or 0
    by_status = db.execute(select(Employee.status, func.count()).where(*team).group_by(Employee.status)).all()
    by_designation = db.execute(
        select(Designation.title, func.count())
        .select_from(Employee)
        .outerjoin(Designation, Designation.id == Employee.designation_id)
        .where(*team)
        .group_by(Designation.title)
        .order_by(func.count().desc())
    ).all()
    direct = (
        db.scalars(
            select(Employee)
            .options(
                joinedload(Employee.department),
                joinedload(Employee.designation),
                joinedload(Employee.location),
                joinedload(Employee.manager),
            )
            .where(Employee.tenant_id == org, Employee.archived_at.is_(None), Employee.manager_id == ctx.employee_id)
            .order_by(Employee.last_name, Employee.first_name)
            .limit(50)
        )
        .unique()
        .all()
    )
    direct_count = (
        db.scalar(
            select(func.count())
            .select_from(Employee)
            .where(Employee.tenant_id == org, Employee.archived_at.is_(None), Employee.manager_id == ctx.employee_id)
        )
        or 0
    )

    return TeamDashboard(
        team_size=team_size,
        direct_reports=direct_count,
        by_status=[CountBucket(label=s.value, count=c) for s, c in by_status],
        by_designation=_buckets(by_designation),
        direct_report_list=[to_list_item(e) for e in direct],
    )


def self_dashboard(db: Session, ctx: AuthContext) -> SelfDashboard:
    emp = None
    if ctx.employee_id:
        emp = (
            db.scalars(
                select(Employee)
                .options(
                    joinedload(Employee.department),
                    joinedload(Employee.designation),
                    joinedload(Employee.location),
                    joinedload(Employee.manager),
                )
                .where(Employee.id == ctx.employee_id, Employee.tenant_id == ctx.tenant_id)
            )
            .unique()
            .one_or_none()
        )
    if emp is None:
        return SelfDashboard(
            employee_id=None,
            full_name=None,
            employee_code=None,
            department=None,
            designation=None,
            location=None,
            date_of_joining=None,
            tenure_days=None,
            manager=None,
            status=None,
        )
    return SelfDashboard(
        employee_id=emp.id,
        full_name=emp.full_name,
        employee_code=emp.employee_code,
        department=emp.department.name if emp.department else None,
        designation=emp.designation.title if emp.designation else None,
        location=emp.location.name if emp.location else None,
        date_of_joining=emp.date_of_joining,
        tenure_days=max(0, (date.today() - emp.date_of_joining).days),
        manager=EmployeeRef.model_validate(emp.manager) if emp.manager else None,
        status=emp.status.value,
    )


ADMIN_AUDIT_PREFIXES = ("user.", "role.", "department.", "location.", "team.", "company.", "import.", "designation.")


def admin_overview(db: Session, ctx: AuthContext) -> AdminOverview:
    t = ctx.tenant_id
    now = datetime.now(UTC)

    def by_status(model) -> dict[str, int]:
        rows = db.execute(
            select(model.status, func.count()).where(model.tenant_id == t).group_by(model.status)
        ).tuples()
        counts = {"active": 0, "inactive": 0}
        counts.update(dict(rows.all()))
        return counts

    users_by_status = pending = imports = None
    if ctx.has(Perm.USERS_READ):
        users_by_status = {}
        for status in AccountStatus:
            users_by_status[status.value] = (
                db.scalar(
                    select(func.count())
                    .select_from(TenantMembership)
                    .join(User, User.id == TenantMembership.user_id)
                    .where(TenantMembership.tenant_id == t, status_condition(status, now))
                )
                or 0
            )
        pending = (
            db.scalar(
                select(func.count())
                .select_from(UserInvitation)
                .where(
                    UserInvitation.tenant_id == t,
                    UserInvitation.status == InvitationStatus.PENDING,
                    UserInvitation.expires_at > now,
                )
            )
            or 0
        )
        imports = (
            db.scalar(
                select(func.count())
                .select_from(UserImport)
                .where(UserImport.tenant_id == t, UserImport.created_at > now - timedelta(days=30))
            )
            or 0
        )

    live = [Employee.tenant_id == t, Employee.archived_at.is_(None)]
    employees, no_manager, no_department, no_location = db.execute(
        select(
            func.count(),
            func.count().filter(Employee.manager_id.is_(None)),
            func.count().filter(Employee.department_id.is_(None)),
            func.count().filter(Employee.location_id.is_(None)),
        ).where(*live)
    ).one()

    usage_items = None
    if ctx.has(Perm.BILLING_READ):
        usage_items = [
            UsageItem(key=line.key, description=line.description, used=line.used, limit=line.limit)
            for line in usage.report(db, t)
            if line.enforced
        ]

    activity = None
    if ctx.has(Perm.AUDIT_READ):
        actor = User.__table__.alias("actor")
        rows = db.execute(
            select(AuditLog.action, actor.c.full_name, AuditLog.resource_type, AuditLog.created_at)
            .outerjoin(actor, actor.c.id == AuditLog.actor_user_id)
            .where(
                AuditLog.tenant_id == t,
                or_(*(AuditLog.action.startswith(p) for p in ADMIN_AUDIT_PREFIXES)),
            )
            .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
            .limit(10)
        ).all()
        activity = [AdminActivity(action=a, actor=n, resource_type=r, created_at=c) for a, n, r, c in rows]

    return AdminOverview(
        users_by_status=users_by_status,
        pending_invitations=pending,
        departments=by_status(Department),
        locations=by_status(Location),
        teams=by_status(Team),
        employees=employees,
        employees_without_manager=no_manager,
        employees_without_department=no_department,
        employees_without_location=no_location,
        usage=usage_items,
        recent_activity=activity,
        recent_imports=imports,
    )
