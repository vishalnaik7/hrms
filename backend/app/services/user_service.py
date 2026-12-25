"""Company users: listing, details, role changes, deactivation, reactivation and unlock.

All operations act on the caller's tenant membership rows; a user's account in another
company is never visible or affected. A caller may manage a user only if they could
assign that user's current role (see ``can_delegate``), and nobody manages themself.
New users join through invitations (``invitation_service``).
"""

import uuid
from datetime import UTC, datetime

from sqlalchemy import ColumnElement, and_, asc, desc, func, not_, or_, select, update
from sqlalchemy.orm import Session

from app.billing import usage
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import RoleCode, can_delegate
from app.models import (
    AuditLog,
    Department,
    Designation,
    Employee,
    InvitationStatus,
    Location,
    MembershipStatus,
    Role,
    Team,
    TeamMembership,
    TenantMembership,
    User,
    UserInvitation,
    UserStatus,
)
from app.repositories.employee_repository import escape_like
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef, NamedRef
from app.schemas.user import (
    AccountStatus,
    DeactivateRequest,
    InvitationSummary,
    RoleChange,
    RoleRef,
    UserActivity,
    UserDetail,
    UserListItem,
    UserSort,
)
from app.services import audit_service, role_service
from app.services.auth_service import revoke_all_sessions

USER_AUDIT_ACTIONS = (
    "user.invited",
    "user.invitation_resent",
    "user.invitation_revoked",
    "user.invitation_accepted",
    "user.role_changed",
    "user.deactivated",
    "user.reactivated",
    "user.unlocked",
    "user.locked",
    "auth.login",
    "auth.login_failed",
)


def account_status(user: User, membership: TenantMembership, now: datetime | None = None) -> AccountStatus:
    now = now or datetime.now(UTC)
    if membership.status == MembershipStatus.INVITED:
        return AccountStatus.INVITED
    if membership.status == MembershipStatus.DEACTIVATED or user.status != UserStatus.ACTIVE:
        return AccountStatus.DEACTIVATED
    if user.locked_until is not None and user.locked_until > now:
        return AccountStatus.LOCKED
    if user.email_verified_at is None and get_settings().require_email_verification:
        return AccountStatus.PENDING_VERIFICATION
    return AccountStatus.ACTIVE


def status_condition(status: AccountStatus, now: datetime) -> ColumnElement[bool]:
    m_active = TenantMembership.status == MembershipStatus.ACTIVE
    u_active = User.status == UserStatus.ACTIVE
    locked = and_(User.locked_until.is_not(None), User.locked_until > now)
    unverified = User.email_verified_at.is_(None)
    if not get_settings().require_email_verification:
        unverified = func.false()  # type: ignore[assignment]
    if status == AccountStatus.INVITED:
        return TenantMembership.status == MembershipStatus.INVITED
    if status == AccountStatus.DEACTIVATED:
        return or_(TenantMembership.status == MembershipStatus.DEACTIVATED, and_(m_active, not_(u_active)))
    if status == AccountStatus.LOCKED:
        return and_(m_active, u_active, locked)
    if status == AccountStatus.PENDING_VERIFICATION:
        return and_(m_active, u_active, not_(locked), unverified)
    return and_(m_active, u_active, not_(locked), not_(unverified))


def _role_ref(role: Role) -> RoleRef:
    return RoleRef(id=role.id, code=role.code, name=role.name, is_system=role.is_system)


def _can_manage(ctx: AuthContext, user_id: uuid.UUID, role: Role) -> bool:
    return user_id != ctx.user_id and can_delegate(ctx.permissions, role.permission_codes)


def list_users(
    db: Session,
    ctx: AuthContext,
    *,
    q: str | None = None,
    role_id: int | None = None,
    status: AccountStatus | None = None,
    department_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    sort: UserSort = UserSort.NAME,
    order: str = "asc",
    page: int = 1,
    page_size: int = 25,
) -> Page[UserListItem]:
    now = datetime.now(UTC)
    conditions: list[ColumnElement[bool]] = [TenantMembership.tenant_id == ctx.tenant_id]
    if q and (term := q.strip().lower()):
        pattern = f"%{escape_like(term)}%"
        conditions.append(
            or_(
                User.normalized_email.like(pattern, escape="\\"),
                func.lower(User.full_name).like(pattern, escape="\\"),
                Employee.search_text.like(pattern, escape="\\"),
            )
        )
    if role_id is not None:
        conditions.append(TenantMembership.role_id == role_id)
    if status is not None:
        conditions.append(status_condition(status, now))
    if department_id is not None:
        conditions.append(Employee.department_id == department_id)
    if location_id is not None:
        conditions.append(Employee.location_id == location_id)

    base = (
        select(TenantMembership, User, Role, Employee, Department, Location)
        .join(User, User.id == TenantMembership.user_id)
        .join(Role, Role.id == TenantMembership.role_id)
        .outerjoin(Employee, and_(Employee.id == TenantMembership.employee_id, Employee.tenant_id == ctx.tenant_id))
        .outerjoin(Department, Department.id == Employee.department_id)
        .outerjoin(Location, Location.id == Employee.location_id)
        .where(*conditions)
    )
    total = db.scalar(select(func.count()).select_from(base.with_only_columns(TenantMembership.id).subquery())) or 0
    sort_col = {
        UserSort.NAME: func.lower(User.full_name),
        UserSort.EMAIL: User.normalized_email,
        UserSort.LAST_LOGIN: User.last_login_at,
        UserSort.CREATED: TenantMembership.created_at,
    }[sort]
    direction = desc if order == "desc" else asc
    rows = db.execute(
        base.order_by(direction(sort_col).nulls_last(), TenantMembership.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    items = [
        UserListItem(
            id=user.id,
            email=user.email,
            full_name=user.full_name,
            role=_role_ref(role),
            status=account_status(user, membership, now),
            email_verified=user.email_verified_at is not None,
            employee=EmployeeRef(id=emp.id, employee_code=emp.employee_code, full_name=emp.full_name) if emp else None,
            department=NamedRef(id=dept.id, name=dept.name) if dept else None,
            location=NamedRef(id=loc.id, name=loc.name) if loc else None,
            last_login_at=user.last_login_at,
            created_at=membership.created_at,
            can_manage=_can_manage(ctx, user.id, role),
        )
        for membership, user, role, emp, dept, loc in rows
    ]
    return Page.build(items, total, page, page_size)


def _membership(db: Session, ctx: AuthContext, user_id: uuid.UUID, *, lock: bool = False) -> TenantMembership:
    stmt = select(TenantMembership).where(
        TenantMembership.user_id == user_id, TenantMembership.tenant_id == ctx.tenant_id
    )
    if lock:
        stmt = stmt.with_for_update(of=TenantMembership)
    membership = db.scalar(stmt)
    if membership is None:
        raise NotFoundError("User not found")
    return membership


def get_user(db: Session, ctx: AuthContext, user_id: uuid.UUID) -> UserDetail:
    membership = _membership(db, ctx, user_id)
    user = db.get_one(User, user_id)
    role = membership.role_ref
    emp = dept = loc = None
    designation = None
    teams: list[NamedRef] = []
    if membership.employee_id:
        emp = db.scalar(
            select(Employee).where(Employee.id == membership.employee_id, Employee.tenant_id == ctx.tenant_id)
        )
    if emp is not None:
        dept = db.get(Department, emp.department_id) if emp.department_id else None
        loc = db.get(Location, emp.location_id) if emp.location_id else None
        designation = db.scalar(select(Designation.title).where(Designation.id == emp.designation_id))
        teams = [
            NamedRef(id=t.id, name=t.name)
            for t in db.scalars(
                select(Team)
                .join(TeamMembership, TeamMembership.team_id == Team.id)
                .where(TeamMembership.employee_id == emp.id, TeamMembership.ended_at.is_(None))
                .order_by(Team.name)
            )
        ]
    invitation = db.scalar(
        select(UserInvitation)
        .where(UserInvitation.membership_id == membership.id)
        .order_by(UserInvitation.created_at.desc())
        .limit(1)
    )
    actor = User.__table__.alias("actor")
    activity = db.execute(
        select(AuditLog.action, actor.c.full_name, AuditLog.created_at, AuditLog.meta)
        .outerjoin(actor, actor.c.id == AuditLog.actor_user_id)
        .where(
            AuditLog.tenant_id == ctx.tenant_id,
            AuditLog.resource_type == "user",
            AuditLog.resource_id == str(user_id),
            AuditLog.action.in_(USER_AUDIT_ACTIONS),
        )
        .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
        .limit(20)
    ).all()
    return UserDetail(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=_role_ref(role),
        status=account_status(user, membership),
        email_verified=user.email_verified_at is not None,
        employee=EmployeeRef(id=emp.id, employee_code=emp.employee_code, full_name=emp.full_name) if emp else None,
        department=NamedRef(id=dept.id, name=dept.name) if dept else None,
        location=NamedRef(id=loc.id, name=loc.name) if loc else None,
        last_login_at=user.last_login_at,
        created_at=membership.created_at,
        can_manage=_can_manage(ctx, user.id, role),
        designation=designation,
        locked_until=user.locked_until if user.locked_until and user.locked_until > datetime.now(UTC) else None,
        deactivated_at=membership.deactivated_at,
        invitation=InvitationSummary(
            id=invitation.id,
            status=invitation.status,
            expires_at=invitation.expires_at,
            last_sent_at=invitation.last_sent_at,
            send_count=invitation.send_count,
        )
        if invitation
        else None,
        teams=teams,
        activity=[UserActivity(action=a, actor=n, created_at=c, metadata=m) for a, n, c, m in activity],
    )


def _manageable(db: Session, ctx: AuthContext, user_id: uuid.UUID) -> TenantMembership:
    membership = _membership(db, ctx, user_id, lock=True)
    if membership.user_id == ctx.user_id:
        raise PermissionDeniedError("You cannot change your own role or status")
    if not can_delegate(ctx.permissions, membership.role_ref.permission_codes):
        raise PermissionDeniedError(
            f"You cannot manage users with the {membership.role_ref.name} role: it has permissions you do not hold"
        )
    return membership


def _is_company_admin(role: Role) -> bool:
    return role.is_system and role.code == RoleCode.COMPANY_ADMIN.value


def _ensure_another_admin(db: Session, ctx: AuthContext, membership: TenantMembership) -> None:
    """A company always keeps at least one active Company Admin (the account owner role)."""
    if not _is_company_admin(membership.role_ref) or membership.status != MembershipStatus.ACTIVE:
        return
    others = db.scalar(
        select(func.count())
        .select_from(TenantMembership)
        .join(Role, Role.id == TenantMembership.role_id)
        .where(
            TenantMembership.tenant_id == ctx.tenant_id,
            TenantMembership.id != membership.id,
            TenantMembership.status == MembershipStatus.ACTIVE,
            Role.code == RoleCode.COMPANY_ADMIN.value,
            Role.tenant_id.is_(None),
        )
    )
    if not others:
        raise ConflictError("The company must keep at least one active Company Admin", code="last_admin")


def change_role(db: Session, ctx: AuthContext, user_id: uuid.UUID, data: RoleChange) -> UserDetail:
    membership = _manageable(db, ctx, user_id)
    if membership.status == MembershipStatus.DEACTIVATED:
        raise ConflictError("Reactivate this user before changing their role")
    old_role = membership.role_ref
    if data.role_id == old_role.id:
        return get_user(db, ctx, user_id)
    new_role = role_service.assignable_role(db, ctx.tenant_id, data.role_id)
    role_service.check_can_assign(ctx, new_role)
    _ensure_another_admin(db, ctx, membership)
    if _is_company_admin(new_role):
        usage.check_membership_limits(db, ctx.tenant_id, adding_user=False, adding_admin=True)

    membership.role_id = new_role.id
    # A pending invitation carries the role it will grant.
    db.execute(
        update(UserInvitation)
        .where(UserInvitation.membership_id == membership.id, UserInvitation.status == InvitationStatus.PENDING)
        .values(role_id=new_role.id)
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="user.role_changed",
        resource_type="user",
        resource_id=user_id,
        metadata={"role": {"from": old_role.code, "to": new_role.code}},
    )
    # Permissions are re-read per request; ending sessions makes the change visible at once.
    revoke_all_sessions(db, user_id, tenant_id=ctx.tenant_id)
    db.commit()
    db.expire(membership, ["role_ref"])
    return get_user(db, ctx, user_id)


def deactivate(db: Session, ctx: AuthContext, user_id: uuid.UUID, data: DeactivateRequest) -> UserDetail:
    membership = _manageable(db, ctx, user_id)
    if membership.status == MembershipStatus.DEACTIVATED:
        return get_user(db, ctx, user_id)
    _ensure_another_admin(db, ctx, membership)
    previous = membership.status
    membership.status = MembershipStatus.DEACTIVATED
    membership.deactivated_at = datetime.now(UTC)
    db.execute(
        update(UserInvitation)
        .where(UserInvitation.membership_id == membership.id, UserInvitation.status == InvitationStatus.PENDING)
        .values(status=InvitationStatus.REVOKED, revoked_at=datetime.now(UTC))
    )
    revoke_all_sessions(db, user_id, tenant_id=ctx.tenant_id)
    audit_service.record(
        db,
        ctx=ctx,
        action="user.deactivated",
        resource_type="user",
        resource_id=user_id,
        metadata={"status": {"from": previous, "to": "deactivated"}, "reason": data.reason},
    )
    db.commit()
    return get_user(db, ctx, user_id)


def reactivate(db: Session, ctx: AuthContext, user_id: uuid.UUID) -> UserDetail:
    membership = _manageable(db, ctx, user_id)
    if membership.status != MembershipStatus.DEACTIVATED:
        return get_user(db, ctx, user_id)
    if membership.activated_at is None:
        raise ConflictError("This user never accepted their invitation. Send a new invitation instead.")
    user = db.get_one(User, user_id)
    if user.status != UserStatus.ACTIVE:
        raise ConflictError("This account is disabled across ConnectHiveCRM")
    if membership.employee_id:
        emp = db.get(Employee, membership.employee_id)
        if emp is not None and emp.archived_at is not None:
            raise ConflictError("The employee linked to this user is archived")
    role = membership.role_ref
    if role.status != "active":
        raise ConflictError(f"The {role.name} role is inactive. Change the role first.")
    role_service.check_can_assign(ctx, role)
    usage.check_membership_limits(db, ctx.tenant_id, adding_user=True, adding_admin=_is_company_admin(role))
    membership.status = MembershipStatus.ACTIVE
    membership.deactivated_at = None
    audit_service.record(
        db,
        ctx=ctx,
        action="user.reactivated",
        resource_type="user",
        resource_id=user_id,
        metadata={"status": {"from": "deactivated", "to": "active"}},
    )
    db.commit()
    return get_user(db, ctx, user_id)


def unlock(db: Session, ctx: AuthContext, user_id: uuid.UUID) -> UserDetail:
    _manageable(db, ctx, user_id)
    user = db.scalar(select(User).where(User.id == user_id).with_for_update())
    assert user is not None
    if user.locked_until is not None or user.failed_login_count:
        user.locked_until = None
        user.failed_login_count = 0
        audit_service.record(db, ctx=ctx, action="user.unlocked", resource_type="user", resource_id=user_id)
        db.commit()
    return get_user(db, ctx, user_id)
