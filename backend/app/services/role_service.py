"""Roles: the system roles defined in code, and companies' custom roles.

Delegation rule (see ``app.core.permissions``): a caller may assign, create or edit a role
only if every permission in it is one they hold. Custom roles contain tenant permissions
only and belong to exactly one company. System roles cannot be edited or deactivated.
"""

import re
import uuid

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import (
    MODULE_LABELS,
    PERMISSION_DESCRIPTIONS,
    TENANT_PERMISSIONS,
    TENANT_ROLES,
    Perm,
    RoleCode,
    can_delegate,
    permission_module,
)
from app.models import (
    Employee,
    InvitationStatus,
    MembershipStatus,
    Permission,
    Role,
    TenantMembership,
    User,
    UserInvitation,
)
from app.schemas.common import Page
from app.schemas.role import (
    PermissionModule,
    PermissionOut,
    RoleClone,
    RoleCreate,
    RoleDetail,
    RoleMember,
    RoleStatusUpdate,
    RoleSummary,
    RoleUpdate,
)
from app.services import audit_service

_SYSTEM_ORDER = {code.value: i for i, code in enumerate(TENANT_ROLES)}


def system_role(db: Session, code: RoleCode | str) -> Role:
    role = db.scalar(select(Role).where(Role.code == str(code), Role.tenant_id.is_(None)))
    if role is None:  # the catalogue is installed by migrations; this is a deployment error
        raise RuntimeError(f"system role {code} is missing; run the migrations")
    return role


def system_role_id(db: Session, code: RoleCode | str) -> int:
    return system_role(db, code).id


def assignable_role(db: Session, tenant_id: uuid.UUID, role_id: int) -> Role:
    """An active tenant role visible to this company (system, or its own custom role)."""
    role = db.get(Role, role_id)
    if (
        role is None
        or role.scope != "tenant"
        or (role.tenant_id is not None and role.tenant_id != tenant_id)
        or role.status != "active"
    ):
        raise NotFoundError("Role not found")
    return role


def check_can_assign(ctx: AuthContext, role: Role) -> None:
    if not can_delegate(ctx.permissions, role.permission_codes):
        raise PermissionDeniedError(f"You cannot grant the {role.name} role: it has permissions you do not hold")


def _visible(db: Session, ctx: AuthContext, role_id: int) -> Role:
    role = db.get(Role, role_id)
    if role is None or role.scope != "tenant" or (role.tenant_id is not None and role.tenant_id != ctx.tenant_id):
        raise NotFoundError("Role not found")
    return role


def _member_counts(db: Session, tenant_id: uuid.UUID) -> dict[int, int]:
    rows = db.execute(
        select(TenantMembership.role_id, func.count())
        .where(
            TenantMembership.tenant_id == tenant_id,
            TenantMembership.status.in_([MembershipStatus.ACTIVE, MembershipStatus.INVITED]),
        )
        .group_by(TenantMembership.role_id)
    )
    return dict(rows.tuples().all())


def _summary(ctx: AuthContext, role: Role, members: int) -> dict:
    perms = role.permission_codes
    return {
        "id": role.id,
        "code": role.code,
        "name": role.name,
        "description": role.description,
        "is_system": role.is_system,
        "status": role.status,
        "permission_count": len(perms),
        "member_count": members,
        "can_assign": role.status == "active" and can_delegate(ctx.permissions, perms),
        "can_edit": not role.is_system and can_delegate(ctx.permissions, perms),
    }


def list_roles(db: Session, ctx: AuthContext, *, include_inactive: bool = True) -> list[RoleSummary]:
    conditions = [Role.scope == "tenant", (Role.tenant_id.is_(None)) | (Role.tenant_id == ctx.tenant_id)]
    if not include_inactive:
        conditions.append(Role.status == "active")
    roles = list(db.scalars(select(Role).where(*conditions)))
    roles.sort(key=lambda r: (not r.is_system, _SYSTEM_ORDER.get(r.code, 99), r.name.lower()))
    counts = _member_counts(db, ctx.tenant_id)
    return [RoleSummary(**_summary(ctx, r, counts.get(r.id, 0))) for r in roles]


def get_role(db: Session, ctx: AuthContext, role_id: int) -> RoleDetail:
    role = _visible(db, ctx, role_id)
    return _detail(db, ctx, role)


def _detail(db: Session, ctx: AuthContext, role: Role) -> RoleDetail:
    members = _member_counts(db, ctx.tenant_id).get(role.id, 0)
    return RoleDetail(
        **_summary(ctx, role, members),
        permissions=sorted(role.permission_codes),
        created_at=role.created_at,
        updated_at=role.updated_at,
    )


def _resolve_permissions(db: Session, ctx: AuthContext, codes: list[str]) -> list[Permission]:
    tenant = {p.value for p in TENANT_PERMISSIONS}
    unknown = [c for c in codes if c not in tenant]
    if unknown:
        raise ValidationFailedError("Unknown or non-company permissions", details={"permissions": unknown})
    missing = [c for c in codes if c not in ctx.permissions]
    if missing:
        raise PermissionDeniedError(
            "A role cannot include permissions you do not hold", details={"permissions": missing}
        )
    return list(db.scalars(select(Permission).where(Permission.code.in_(codes))))


def _code_for(db: Session, tenant_id: uuid.UUID, name: str) -> str:
    """Custom role codes are prefixed so they can never be mistaken for a system role."""
    base = "c_" + (re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")[:48] or "role")
    taken = set(db.scalars(select(Role.code).where(Role.tenant_id == tenant_id, Role.code.like(f"{base}%"))))
    code, n = base, 2
    while code in taken:
        code, n = f"{base}_{n}", n + 1
    return code


def _name_taken(db: Session, tenant_id: uuid.UUID, name: str, exclude: int | None = None) -> bool:
    conditions = [
        func.lower(Role.name) == name.lower(),
        (Role.tenant_id == tenant_id) | (Role.tenant_id.is_(None) & (Role.scope == "tenant")),
    ]
    if exclude is not None:
        conditions.append(Role.id != exclude)
    return db.scalar(select(Role.id).where(*conditions).limit(1)) is not None


def _create(
    db: Session,
    ctx: AuthContext,
    *,
    name: str,
    description: str,
    codes: list[str],
    action: str,
    extra: dict | None = None,
) -> RoleDetail:
    if _name_taken(db, ctx.tenant_id, name):
        raise ConflictError("A role with this name already exists")
    perms = _resolve_permissions(db, ctx, codes)
    role = Role(
        tenant_id=ctx.tenant_id,
        code=_code_for(db, ctx.tenant_id, name),
        name=name,
        description=description,
        scope="tenant",
        is_system=False,
        status="active",
        permissions=perms,
    )
    db.add(role)
    try:
        with db.begin_nested():
            db.flush()
    except IntegrityError:
        raise ConflictError("A role with this name already exists") from None
    audit_service.record(
        db,
        ctx=ctx,
        action=action,
        resource_type="role",
        resource_id=str(role.id),
        metadata={"name": {"from": None, "to": name}, "permissions": {"from": None, "to": codes}, **(extra or {})},
    )
    db.commit()
    db.refresh(role)
    return _detail(db, ctx, role)


def create_role(db: Session, ctx: AuthContext, data: RoleCreate) -> RoleDetail:
    return _create(db, ctx, name=data.name, description=data.description, codes=data.permissions, action="role.created")


def clone_role(db: Session, ctx: AuthContext, role_id: int, data: RoleClone) -> RoleDetail:
    source = _visible(db, ctx, role_id)
    codes = sorted(source.permission_codes)
    return _create(
        db,
        ctx,
        name=data.name,
        description=data.description if data.description is not None else source.description,
        codes=codes,
        action="role.cloned",
        extra={"cloned_from": {"from": None, "to": source.code}},
    )


def _editable(db: Session, ctx: AuthContext, role_id: int) -> Role:
    role = db.scalar(
        select(Role)
        .where(Role.id == role_id, Role.tenant_id == ctx.tenant_id, Role.scope == "tenant")
        .with_for_update(of=Role)
    )
    if role is None:
        if db.scalar(select(Role.id).where(Role.id == role_id, Role.tenant_id.is_(None), Role.scope == "tenant")):
            raise PermissionDeniedError("System roles cannot be changed. Clone the role to customise it.")
        raise NotFoundError("Role not found")
    if not can_delegate(ctx.permissions, role.permission_codes):
        raise PermissionDeniedError("You cannot change a role that has permissions you do not hold")
    held = db.scalar(select(TenantMembership.role_id).where(TenantMembership.id == ctx.membership_id))
    if held == role.id:
        raise PermissionDeniedError("You cannot change the role you hold")
    return role


def update_role(db: Session, ctx: AuthContext, role_id: int, data: RoleUpdate) -> RoleDetail:
    role = _editable(db, ctx, role_id)
    changes: dict[str, dict] = {}
    if data.name is not None and data.name != role.name:
        if _name_taken(db, ctx.tenant_id, data.name, exclude=role.id):
            raise ConflictError("A role with this name already exists")
        changes["name"] = {"from": role.name, "to": data.name}
        role.name = data.name
    if data.description is not None and data.description != role.description:
        changes["description"] = {"from": role.description, "to": data.description}
        role.description = data.description
    if data.permissions is not None:
        before = sorted(role.permission_codes)
        if data.permissions != before:
            role.permissions = _resolve_permissions(db, ctx, data.permissions)
            changes["permissions"] = {
                "added": sorted(set(data.permissions) - set(before)),
                "removed": sorted(set(before) - set(data.permissions)),
            }
    if changes:
        # Holders' permissions are re-read from the database on every request, so the
        # change applies to their next request without ending their sessions.
        audit_service.record(
            db, ctx=ctx, action="role.updated", resource_type="role", resource_id=str(role.id), metadata=changes
        )
    db.commit()
    db.refresh(role)
    return _detail(db, ctx, role)


def set_status(db: Session, ctx: AuthContext, role_id: int, data: RoleStatusUpdate) -> RoleDetail:
    role = _editable(db, ctx, role_id)
    if data.status == role.status:
        return _detail(db, ctx, role)
    if data.status == "inactive":
        in_use = db.scalar(
            select(func.count())
            .select_from(TenantMembership)
            .where(
                TenantMembership.role_id == role.id,
                TenantMembership.status.in_([MembershipStatus.ACTIVE, MembershipStatus.INVITED]),
            )
        )
        pending = db.scalar(
            select(func.count())
            .select_from(UserInvitation)
            .where(UserInvitation.role_id == role.id, UserInvitation.status == InvitationStatus.PENDING)
        )
        if in_use or pending:
            raise ConflictError(
                f"This role is assigned to {in_use} user(s) and {pending} pending invitation(s). "
                "Assign them another role first.",
                details={"members": in_use, "pending_invitations": pending},
            )
    old = role.status
    role.status = data.status
    audit_service.record(
        db,
        ctx=ctx,
        action="role.deactivated" if data.status == "inactive" else "role.reactivated",
        resource_type="role",
        resource_id=str(role.id),
        metadata={"status": {"from": old, "to": data.status}},
    )
    db.commit()
    db.refresh(role)
    return _detail(db, ctx, role)


def permission_catalogue() -> list[PermissionModule]:
    modules: dict[str, list[PermissionOut]] = {}
    for perm, description in PERMISSION_DESCRIPTIONS.items():
        if perm not in TENANT_PERMISSIONS:
            continue
        module = permission_module(perm)
        modules.setdefault(module, []).append(PermissionOut(code=perm.value, description=description, module=module))
    return [
        PermissionModule(module=m, label=MODULE_LABELS.get(m, m.title()), permissions=perms)
        for m, perms in modules.items()
    ]


def members(db: Session, ctx: AuthContext, role_id: int, *, page: int, page_size: int) -> Page[RoleMember]:
    """Who holds a role in this company (active and invited). Needs ``users:read`` as well as
    ``roles:read``, because it lists people."""
    if not ctx.has(Perm.USERS_READ):
        raise PermissionDeniedError("You cannot view the users of a role")
    role = _visible(db, ctx, role_id)
    base = (
        select(TenantMembership, User, Employee.employee_code)
        .join(User, User.id == TenantMembership.user_id)
        .outerjoin(Employee, Employee.id == TenantMembership.employee_id)
        .where(
            TenantMembership.tenant_id == ctx.tenant_id,
            TenantMembership.role_id == role.id,
            TenantMembership.status.in_([MembershipStatus.ACTIVE, MembershipStatus.INVITED]),
        )
    )
    total = db.scalar(select(func.count()).select_from(base.with_only_columns(TenantMembership.id).subquery())) or 0
    rows = db.execute(base.order_by(User.full_name, User.id).offset((page - 1) * page_size).limit(page_size)).all()
    return Page.build(
        [
            RoleMember(user_id=u.id, full_name=u.full_name, email=u.email, status=m.status, employee_code=code)
            for m, u, code in rows
        ],
        total,
        page,
        page_size,
    )
