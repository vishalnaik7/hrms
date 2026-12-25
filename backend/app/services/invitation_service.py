"""User invitations: invite, resend, revoke, accept and expire.

Security properties:
- The invitation token is 256 bits from ``secrets``; only its SHA-256 is stored, and the
  plain token exists only in the e-mailed link (never logged or returned by the API).
- Tokens are single-use, expire after ``INVITATION_TTL_HOURS``, and only work on the
  inviting company's own host.
- An invited membership cannot sign in until the invitation is accepted. A new account
  chooses its password on acceptance (which also verifies the e-mail address); an
  existing ConnectHiveCRM account must confirm with its current password.
- A pending invitation holds a user seat (and an admin seat for Company Admin), so
  acceptance never exceeds the plan; revoking or expiring it frees the seat.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.orm import Session

from app.billing import usage
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import (
    AccountLockedError,
    AuthenticationError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
    ValidationFailedError,
)
from app.core.permissions import Perm, RoleCode, can_delegate
from app.core.redis import incr_window, read_window
from app.core.security import hash_password, hash_token, new_one_time_token, password_needs_rehash, verify_password
from app.integrations.email import EmailMessage
from app.integrations.email import templates as email_templates
from app.models import (
    Employee,
    InvitationStatus,
    MembershipStatus,
    Role,
    Tenant,
    TenantDomain,
    TenantMembership,
    User,
    UserInvitation,
    UserStatus,
)
from app.repositories.employee_repository import escape_like
from app.schemas.auth import normalize_email
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.schemas.user import (
    AcceptInvitation,
    InvitationCreate,
    InvitationInfo,
    InvitationOut,
    RoleRef,
    validate_new_password,
)
from app.services import audit_service, auth_service, employee_service, notification_service, role_service
from app.tenancy.resolver import ResolvedHost

INVALID_LINK = "This invitation link is invalid or has expired. Ask your administrator for a new one."


@dataclass
class Invited:
    invitation: UserInvitation
    message: EmailMessage


def _is_admin_role(role: Role) -> bool:
    return role.is_system and role.code == RoleCode.COMPANY_ADMIN.value


def _hostname(db: Session, tenant: Tenant) -> str:
    return (
        db.scalar(
            select(TenantDomain.hostname).where(TenantDomain.tenant_id == tenant.id, TenantDomain.is_primary.is_(True))
        )
        or tenant.slug
    )


def _message(db: Session, invitation: UserInvitation, raw: str, *, inviter: str | None) -> EmailMessage:
    settings = get_settings()
    tenant = db.get_one(Tenant, invitation.tenant_id)
    role = db.get_one(Role, invitation.role_id)
    user = db.scalar(
        select(User)
        .join(TenantMembership, TenantMembership.user_id == User.id)
        .where(TenantMembership.id == invitation.membership_id)
    )
    return email_templates.invitation(
        to=invitation.email,
        name=user.full_name if user and user.full_name else None,
        company=tenant.name,
        inviter=inviter,
        role=role.name,
        link=settings.public_url(_hostname(db, tenant), f"/accept-invitation?token={raw}"),
        ttl_hours=settings.invitation_ttl_hours,
    )


def _check_tenant_rate(tenant_id: uuid.UUID) -> None:
    limit = get_settings().invitations_per_tenant_per_hour
    key = f"rl:invite:tenant:{tenant_id}"
    count, retry_after = read_window(key)
    if count >= limit:
        raise RateLimitedError("Too many invitations sent in the last hour. Try again later.", retry_after=retry_after)
    incr_window(key, 3600)


def create_invitation(
    db: Session,
    *,
    tenant_id: uuid.UUID,
    actor: AuthContext | None,
    actor_user_id: uuid.UUID | None,
    email: str,
    role: Role,
    employee: Employee | None,
    full_name: str | None,
    import_id: uuid.UUID | None = None,
) -> tuple[UserInvitation, str]:
    """Create the invited membership (and the user identity if the address is new) and the
    invitation, in the caller's transaction. Returns the invitation and the plain token."""
    normalized = normalize_email(email)
    user = db.scalar(select(User).where(User.normalized_email == normalized))
    membership = None
    if user is not None:
        membership = db.scalar(
            select(TenantMembership)
            .where(TenantMembership.tenant_id == tenant_id, TenantMembership.user_id == user.id)
            .with_for_update(of=TenantMembership)
        )
        if membership is not None:
            if membership.status == MembershipStatus.INVITED:
                raise ConflictError(
                    "This address already has a pending invitation. Resend it instead.", code="already_invited"
                )
            if membership.status == MembershipStatus.ACTIVE:
                raise ConflictError("This person is already a user of this company", code="already_member")
            if membership.activated_at is not None:
                raise ConflictError(
                    "This user was deactivated. Reactivate them instead of inviting again.", code="user_deactivated"
                )
    if employee is not None:
        linked = db.scalar(
            select(TenantMembership.id).where(
                TenantMembership.tenant_id == tenant_id,
                TenantMembership.employee_id == employee.id,
                TenantMembership.id != (membership.id if membership else None),
            )
        )
        if linked:
            raise ConflictError("This employee already has a user account", code="employee_has_user")

    usage.check_membership_limits(db, tenant_id, adding_user=True, adding_admin=_is_admin_role(role))

    if user is None:
        user = User(
            email=email.strip(),
            normalized_email=normalized,
            # Unusable until the invitation is accepted; never matches any password.
            password_hash="!" + new_one_time_token(),
            full_name=(full_name or (employee.full_name if employee else "") or normalized.split("@")[0])[:200],
        )
        db.add(user)
        db.flush()
    if membership is None:
        membership = TenantMembership(
            tenant_id=tenant_id,
            user_id=user.id,
            role_id=role.id,
            employee_id=employee.id if employee else None,
            status=MembershipStatus.INVITED,
        )
        db.add(membership)
    else:  # a never-accepted membership is invited again
        membership.status = MembershipStatus.INVITED
        membership.role_id = role.id
        membership.deactivated_at = None
        if employee is not None:
            membership.employee_id = employee.id
    db.flush()

    raw = new_one_time_token()
    now = datetime.now(UTC)
    invitation = UserInvitation(
        tenant_id=tenant_id,
        email=email.strip(),
        normalized_email=normalized,
        token_hash=hash_token(raw),
        status=InvitationStatus.PENDING,
        membership_id=membership.id,
        role_id=role.id,
        employee_id=membership.employee_id,
        invited_by=actor_user_id,
        import_id=import_id,
        expires_at=now + timedelta(hours=get_settings().invitation_ttl_hours),
        last_sent_at=now,
        send_count=1,
    )
    db.add(invitation)
    db.flush()
    audit_service.record(
        db,
        ctx=actor,
        tenant_id=tenant_id,
        actor_user_id=actor_user_id,
        action="user.invited",
        resource_type="user",
        resource_id=user.id,
        metadata={
            "email": invitation.email,
            "role": {"from": None, "to": role.code},
            "employee_id": str(membership.employee_id) if membership.employee_id else None,
            "invitation_id": str(invitation.id),
            **({"import_id": str(import_id)} if import_id else {}),
        },
    )
    return invitation, raw


def invite(db: Session, ctx: AuthContext, data: InvitationCreate) -> Invited:
    role = role_service.assignable_role(db, ctx.tenant_id, data.role_id)
    role_service.check_can_assign(ctx, role)
    _check_tenant_rate(ctx.tenant_id)

    employee: Employee | None = None
    if data.employee_id:
        employee = db.scalar(
            select(Employee).where(Employee.id == data.employee_id, Employee.tenant_id == ctx.tenant_id)
        )
        if employee is None or employee.archived_at is not None:
            raise NotFoundError("Employee not found")
    elif data.new_employee:
        if not ctx.has(Perm.EMPLOYEES_CREATE):
            raise PermissionDeniedError("You are not allowed to create employee records")
        values = data.new_employee.model_dump(exclude_none=True)
        values["work_email"] = str(data.email)
        employee = employee_service.create_basic_employee(
            db, tenant_id=ctx.tenant_id, actor_user_id=ctx.user_id, values=values
        )

    invitation, raw = create_invitation(
        db,
        tenant_id=ctx.tenant_id,
        actor=ctx,
        actor_user_id=ctx.user_id,
        email=str(data.email),
        role=role,
        employee=employee,
        full_name=data.full_name,
    )
    inviter = db.scalar(select(User.full_name).where(User.id == ctx.user_id))
    message = _message(db, invitation, raw, inviter=inviter)
    db.commit()
    return Invited(invitation, message)


# --- Listing ----------------------------------------------------------------------------


def _effective_status(inv: UserInvitation, now: datetime) -> str:
    if inv.status == InvitationStatus.PENDING and inv.expires_at <= now:
        return InvitationStatus.EXPIRED
    return inv.status


def _out(
    ctx: AuthContext, inv: UserInvitation, role: Role, emp: Employee | None, inviter: str | None, now: datetime
) -> InvitationOut:
    return InvitationOut(
        id=inv.id,
        email=inv.email,
        status=_effective_status(inv, now),
        role=RoleRef(id=role.id, code=role.code, name=role.name, is_system=role.is_system),
        employee=EmployeeRef(id=emp.id, employee_code=emp.employee_code, full_name=emp.full_name) if emp else None,
        invited_by=inviter,
        expires_at=inv.expires_at,
        last_sent_at=inv.last_sent_at,
        send_count=inv.send_count,
        accepted_at=inv.accepted_at,
        revoked_at=inv.revoked_at,
        created_at=inv.created_at,
        can_manage=can_delegate(ctx.permissions, role.permission_codes),
    )


def list_invitations(
    db: Session, ctx: AuthContext, *, status: str | None, q: str | None, page: int, page_size: int
) -> Page[InvitationOut]:
    now = datetime.now(UTC)
    inviter = User.__table__.alias("inviter")
    conditions = [UserInvitation.tenant_id == ctx.tenant_id]
    if status == InvitationStatus.PENDING:
        conditions += [UserInvitation.status == InvitationStatus.PENDING, UserInvitation.expires_at > now]
    elif status == InvitationStatus.EXPIRED:
        conditions.append(
            or_(
                UserInvitation.status == InvitationStatus.EXPIRED,
                (UserInvitation.status == InvitationStatus.PENDING) & (UserInvitation.expires_at <= now),
            )
        )
    elif status:
        conditions.append(UserInvitation.status == status)
    if q and (term := q.strip().lower()):
        conditions.append(UserInvitation.normalized_email.like(f"%{escape_like(term)}%", escape="\\"))
    base = (
        select(UserInvitation, Role, Employee, inviter.c.full_name)
        .join(Role, Role.id == UserInvitation.role_id)
        .outerjoin(Employee, Employee.id == UserInvitation.employee_id)
        .outerjoin(inviter, inviter.c.id == UserInvitation.invited_by)
        .where(*conditions)
    )
    total = db.scalar(select(func.count()).select_from(UserInvitation).where(*conditions)) or 0
    rows = db.execute(
        base.order_by(UserInvitation.created_at.desc(), UserInvitation.id)
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return Page.build([_out(ctx, inv, role, emp, name, now) for inv, role, emp, name in rows], total, page, page_size)


# --- Resend / revoke --------------------------------------------------------------------


def _managed_invitation(
    db: Session, ctx: AuthContext, invitation_id: uuid.UUID
) -> tuple[UserInvitation, TenantMembership]:
    inv = db.scalar(
        select(UserInvitation)
        .where(UserInvitation.id == invitation_id, UserInvitation.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if inv is None:
        raise NotFoundError("Invitation not found")
    role = db.get_one(Role, inv.role_id)
    role_service.check_can_assign(ctx, role)
    membership = db.scalar(
        select(TenantMembership).where(TenantMembership.id == inv.membership_id).with_for_update(of=TenantMembership)
    )
    assert membership is not None
    return inv, membership


def resend(db: Session, ctx: AuthContext, invitation_id: uuid.UUID) -> Invited:
    inv, membership = _managed_invitation(db, ctx, invitation_id)
    now = datetime.now(UTC)
    status = _effective_status(inv, now)
    if status not in (InvitationStatus.PENDING, InvitationStatus.EXPIRED):
        raise ConflictError(f"This invitation was {status} and cannot be resent")
    # Only the newest invitation of a membership can be resent.
    newer = db.scalar(
        select(UserInvitation.id).where(
            UserInvitation.membership_id == membership.id, UserInvitation.created_at > inv.created_at
        )
    )
    if newer or membership.status == MembershipStatus.ACTIVE:
        raise ConflictError("This invitation has been replaced or accepted")
    cooldown = get_settings().invitation_resend_cooldown_seconds
    wait = int((inv.last_sent_at + timedelta(seconds=cooldown) - now).total_seconds())
    if wait > 0:
        raise RateLimitedError(f"Wait {wait} seconds before resending this invitation.", retry_after=wait)
    _check_tenant_rate(ctx.tenant_id)
    role = db.get_one(Role, inv.role_id)
    if role.status != "active":
        raise ConflictError(f"The {role.name} role is inactive. Change the user's role first.")
    if membership.status == MembershipStatus.DEACTIVATED:
        # The invitation expired and freed its seat; it needs one again.
        if membership.activated_at is not None:
            raise ConflictError("This user was deactivated. Reactivate them instead.")
        usage.check_membership_limits(db, ctx.tenant_id, adding_user=True, adding_admin=_is_admin_role(role))
        membership.status = MembershipStatus.INVITED
        membership.deactivated_at = None

    raw = new_one_time_token()
    inv.token_hash = hash_token(raw)  # the previous link stops working
    inv.status = InvitationStatus.PENDING
    inv.expires_at = now + timedelta(hours=get_settings().invitation_ttl_hours)
    inv.last_sent_at = now
    inv.send_count += 1
    audit_service.record(
        db,
        ctx=ctx,
        action="user.invitation_resent",
        resource_type="user",
        resource_id=membership.user_id,
        metadata={"invitation_id": str(inv.id), "send_count": inv.send_count},
    )
    inviter = db.scalar(select(User.full_name).where(User.id == ctx.user_id))
    message = _message(db, inv, raw, inviter=inviter)
    db.commit()
    return Invited(inv, message)


def revoke(db: Session, ctx: AuthContext, invitation_id: uuid.UUID) -> None:
    inv, membership = _managed_invitation(db, ctx, invitation_id)
    if inv.status != InvitationStatus.PENDING:
        raise ConflictError(f"This invitation is already {inv.status}")
    now = datetime.now(UTC)
    inv.status = InvitationStatus.REVOKED
    inv.revoked_at = now
    if membership.status == MembershipStatus.INVITED:
        membership.status = MembershipStatus.DEACTIVATED
        membership.deactivated_at = now
    audit_service.record(
        db,
        ctx=ctx,
        action="user.invitation_revoked",
        resource_type="user",
        resource_id=membership.user_id,
        metadata={"invitation_id": str(inv.id)},
    )
    db.commit()


def get_invitation_out(db: Session, ctx: AuthContext, invitation_id: uuid.UUID) -> InvitationOut:
    inviter = User.__table__.alias("inviter")
    row = db.execute(
        select(UserInvitation, Role, Employee, inviter.c.full_name)
        .join(Role, Role.id == UserInvitation.role_id)
        .outerjoin(Employee, Employee.id == UserInvitation.employee_id)
        .outerjoin(inviter, inviter.c.id == UserInvitation.invited_by)
        .where(UserInvitation.id == invitation_id, UserInvitation.tenant_id == ctx.tenant_id)
    ).first()
    if row is None:
        raise NotFoundError("Invitation not found")
    inv, role, emp, name = row
    return _out(ctx, inv, role, emp, name, datetime.now(UTC))


# --- Acceptance (public, on the company host) -------------------------------------------


def _pending_by_token(db: Session, host: ResolvedHost, token: str, *, lock: bool = False) -> UserInvitation:
    stmt = select(UserInvitation).where(UserInvitation.token_hash == hash_token(token))
    if lock:
        stmt = stmt.with_for_update()
    inv = db.scalar(stmt)
    if (
        inv is None
        or host.tenant_id is None
        or inv.tenant_id != host.tenant_id
        or inv.status != InvitationStatus.PENDING
        or inv.expires_at <= datetime.now(UTC)
    ):
        raise NotFoundError(INVALID_LINK, code="invalid_invitation")
    return inv


def lookup(db: Session, host: ResolvedHost, token: str) -> InvitationInfo:
    inv = _pending_by_token(db, host, token)
    tenant = db.get_one(Tenant, inv.tenant_id)
    role = db.get_one(Role, inv.role_id)
    membership = db.get_one(TenantMembership, inv.membership_id)
    user = db.get_one(User, membership.user_id)
    inviter = db.scalar(select(User.full_name).where(User.id == inv.invited_by)) if inv.invited_by else None
    return InvitationInfo(
        company=tenant.name,
        email=inv.email,
        role=role.name,
        invited_by=inviter,
        expires_at=inv.expires_at,
        existing_account=user.has_password,
    )


def accept(db: Session, host: ResolvedHost, data: AcceptInvitation, *, ip: str | None) -> auth_service.IssuedTokens:
    inv = _pending_by_token(db, host, data.token, lock=True)
    membership = db.scalar(
        select(TenantMembership).where(TenantMembership.id == inv.membership_id).with_for_update(of=TenantMembership)
    )
    if membership is None or membership.status != MembershipStatus.INVITED:
        raise NotFoundError(INVALID_LINK, code="invalid_invitation")
    user = db.scalar(select(User).where(User.id == membership.user_id).with_for_update())
    assert user is not None
    if user.status != UserStatus.ACTIVE:
        raise NotFoundError(INVALID_LINK, code="invalid_invitation")
    now = datetime.now(UTC)
    existing_account = user.has_password

    if existing_account:
        # An existing account proves it is theirs with its current password.
        auth_service.check_login_rate_limit(user.normalized_email, ip)
        if user.locked_until is not None and user.locked_until > now:
            raise AccountLockedError("Too many failed sign-in attempts. Try again later.")
        if not verify_password(data.password, user.password_hash):
            auth_service.record_login_failure(user.normalized_email, ip)
            raise AuthenticationError("The password is incorrect for this account")
        if password_needs_rehash(user.password_hash):
            user.password_hash = hash_password(data.password)
    else:
        try:
            password = validate_new_password(data.password)
        except ValueError as exc:
            raise ValidationFailedError(str(exc), details=[{"field": "password", "message": str(exc)}]) from None
        user.password_hash = hash_password(password)
        if data.full_name:
            user.full_name = data.full_name.strip()
    # Following the e-mailed link proves the address.
    user.email_verified_at = user.email_verified_at or now

    role = db.get_one(Role, inv.role_id)
    if role.status != "active" or (role.tenant_id is not None and role.tenant_id != inv.tenant_id):
        raise ConflictError("The role in this invitation is no longer available. Ask your administrator.")
    membership.role_id = role.id
    membership.status = MembershipStatus.ACTIVE
    membership.activated_at = membership.activated_at or now
    membership.deactivated_at = None
    inv.status = InvitationStatus.ACCEPTED
    inv.accepted_at = now
    user.last_login_at = now
    audit_service.record(
        db,
        action="user.invitation_accepted",
        resource_type="user",
        resource_id=user.id,
        tenant_id=inv.tenant_id,
        actor_user_id=user.id,
        ip_address=ip,
        metadata={"invitation_id": str(inv.id), "existing_account": existing_account},
    )
    notification_service.notify(
        db,
        tenant_id=inv.tenant_id,
        user_ids=[inv.invited_by],
        type="user.invitation_accepted",
        title=f"{user.full_name} accepted your invitation",
        resource_type="user",
        resource_id=user.id,
        link=f"/admin/users/{user.id}",
    )
    db.flush()
    db.expire(membership, ["role_ref"])
    tokens = auth_service.issue_session(db, user, membership)
    db.commit()
    return tokens


# --- Background -------------------------------------------------------------------------


def expire_invitations(db: Session, *, now: datetime | None = None) -> int:
    """Mark overdue pending invitations expired and free their seats. Idempotent."""
    now = now or datetime.now(UTC)
    expired = (
        db.execute(
            update(UserInvitation)
            .where(UserInvitation.status == InvitationStatus.PENDING, UserInvitation.expires_at <= now)
            .values(status=InvitationStatus.EXPIRED)
            .returning(UserInvitation.membership_id)
        )
        .scalars()
        .all()
    )
    if expired:
        db.execute(
            update(TenantMembership)
            .where(TenantMembership.id.in_(expired), TenantMembership.status == MembershipStatus.INVITED)
            .values(status=MembershipStatus.DEACTIVATED, deactivated_at=now)
        )
    db.commit()
    return len(expired)
