"""Users & access: company users, invitations, roles and permissions."""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, Query, Response, status

from app.api.deps import DB, AuthContext, require
from app.core.permissions import Perm
from app.integrations.email import deliver
from app.schemas.common import Page
from app.schemas.role import (
    PermissionModule,
    RoleClone,
    RoleCreate,
    RoleDetail,
    RoleMember,
    RoleStatusUpdate,
    RoleSummary,
    RoleUpdate,
)
from app.schemas.user import (
    AccountStatus,
    DeactivateRequest,
    InvitationCreate,
    InvitationOut,
    RoleChange,
    UserDetail,
    UserListItem,
    UserSort,
)
from app.services import invitation_service, role_service, user_service

router = APIRouter(prefix="/company", tags=["users & access"])

UserReader = Annotated[AuthContext, Depends(require(Perm.USERS_READ))]
Inviter = Annotated[AuthContext, Depends(require(Perm.USERS_INVITE))]
RoleUpdater = Annotated[AuthContext, Depends(require(Perm.USERS_UPDATE))]
Deactivator = Annotated[AuthContext, Depends(require(Perm.USERS_DEACTIVATE))]
RoleReader = Annotated[AuthContext, Depends(require(Perm.ROLES_READ))]
RoleManager = Annotated[AuthContext, Depends(require(Perm.ROLES_MANAGE))]
AssignableReader = Annotated[AuthContext, Depends(require(Perm.USERS_READ))]


# --- Users ------------------------------------------------------------------------------


@router.get("/users", response_model=Page[UserListItem])
def list_users(
    db: DB,
    ctx: UserReader,
    q: Annotated[str | None, Query(max_length=100)] = None,
    role_id: int | None = None,
    status: AccountStatus | None = None,
    department_id: uuid.UUID | None = None,
    location_id: uuid.UUID | None = None,
    sort: UserSort = UserSort.NAME,
    order: Annotated[str, Query(pattern="^(asc|desc)$")] = "asc",
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return user_service.list_users(
        db,
        ctx,
        q=q,
        role_id=role_id,
        status=status,
        department_id=department_id,
        location_id=location_id,
        sort=sort,
        order=order,
        page=page,
        page_size=page_size,
    )


@router.get("/users/assignable-roles", response_model=list[RoleSummary])
def assignable_roles(db: DB, ctx: AssignableReader):
    """Active roles the caller may grant (every permission in them is one the caller holds)."""
    return [r for r in role_service.list_roles(db, ctx, include_inactive=False) if r.can_assign]


@router.get("/users/{user_id}", response_model=UserDetail)
def get_user(user_id: uuid.UUID, db: DB, ctx: UserReader):
    return user_service.get_user(db, ctx, user_id)


@router.put("/users/{user_id}/role", response_model=UserDetail)
def change_role(user_id: uuid.UUID, body: RoleChange, db: DB, ctx: RoleUpdater):
    """Assign another role. Ends the user's sessions in this company."""
    return user_service.change_role(db, ctx, user_id, body)


@router.post("/users/{user_id}/deactivate", response_model=UserDetail)
def deactivate_user(user_id: uuid.UUID, body: DeactivateRequest, db: DB, ctx: Deactivator):
    """Remove access to this company immediately. Records and history are kept."""
    return user_service.deactivate(db, ctx, user_id, body)


@router.post("/users/{user_id}/reactivate", response_model=UserDetail)
def reactivate_user(user_id: uuid.UUID, db: DB, ctx: Deactivator):
    return user_service.reactivate(db, ctx, user_id)


@router.post("/users/{user_id}/unlock", response_model=UserDetail)
def unlock_user(user_id: uuid.UUID, db: DB, ctx: Deactivator):
    """Clear a lock caused by repeated failed sign-ins."""
    return user_service.unlock(db, ctx, user_id)


# --- Invitations ------------------------------------------------------------------------


@router.get("/invitations", response_model=Page[InvitationOut])
def list_invitations(
    db: DB,
    ctx: UserReader,
    status: Annotated[str | None, Query(pattern="^(pending|accepted|revoked|expired)$")] = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return invitation_service.list_invitations(db, ctx, status=status, q=q, page=page, page_size=page_size)


@router.post("/invitations", response_model=InvitationOut, status_code=status.HTTP_201_CREATED)
def invite_user(body: InvitationCreate, db: DB, ctx: Inviter, background: BackgroundTasks) -> InvitationOut:
    """Invite someone by e-mail, optionally linking or creating their employee record."""
    result = invitation_service.invite(db, ctx, body)
    background.add_task(deliver, result.message)
    return invitation_service.get_invitation_out(db, ctx, result.invitation.id)


@router.post("/invitations/{invitation_id}/resend", response_model=InvitationOut)
def resend_invitation(invitation_id: uuid.UUID, db: DB, ctx: Inviter, background: BackgroundTasks) -> InvitationOut:
    """Send a new link (the previous one stops working) and restart the expiry period."""
    result = invitation_service.resend(db, ctx, invitation_id)
    background.add_task(deliver, result.message)
    return invitation_service.get_invitation_out(db, ctx, invitation_id)


@router.post("/invitations/{invitation_id}/revoke", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invitation(invitation_id: uuid.UUID, db: DB, ctx: Inviter) -> Response:
    invitation_service.revoke(db, ctx, invitation_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- Roles ------------------------------------------------------------------------------


@router.get("/roles", response_model=list[RoleSummary], tags=["roles"])
def list_roles(db: DB, ctx: RoleReader, include_inactive: bool = True):
    return role_service.list_roles(db, ctx, include_inactive=include_inactive)


@router.get("/roles/{role_id}", response_model=RoleDetail, tags=["roles"])
def get_role(role_id: int, db: DB, ctx: RoleReader):
    return role_service.get_role(db, ctx, role_id)


@router.get("/roles/{role_id}/members", response_model=Page[RoleMember], tags=["roles"])
def role_members(
    role_id: int,
    db: DB,
    ctx: RoleReader,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 50,
):
    """Users holding the role (needs users:read too)."""
    return role_service.members(db, ctx, role_id, page=page, page_size=page_size)


@router.post("/roles", response_model=RoleDetail, status_code=status.HTTP_201_CREATED, tags=["roles"])
def create_role(body: RoleCreate, db: DB, ctx: RoleManager):
    """Create a custom role from company permissions you hold yourself."""
    return role_service.create_role(db, ctx, body)


@router.post("/roles/{role_id}/clone", response_model=RoleDetail, status_code=status.HTTP_201_CREATED, tags=["roles"])
def clone_role(role_id: int, body: RoleClone, db: DB, ctx: RoleManager):
    return role_service.clone_role(db, ctx, role_id, body)


@router.patch("/roles/{role_id}", response_model=RoleDetail, tags=["roles"])
def update_role(role_id: int, body: RoleUpdate, db: DB, ctx: RoleManager):
    """Change a custom role. System roles cannot be changed."""
    return role_service.update_role(db, ctx, role_id, body)


@router.put("/roles/{role_id}/status", response_model=RoleDetail, tags=["roles"])
def set_role_status(role_id: int, body: RoleStatusUpdate, db: DB, ctx: RoleManager):
    """Deactivate (only when unassigned) or reactivate a custom role."""
    return role_service.set_status(db, ctx, role_id, body)


@router.get("/permissions", response_model=list[PermissionModule], tags=["roles"])
def list_permissions(_: RoleReader):
    """Company permissions grouped by module, for the role editor."""
    return role_service.permission_catalogue()
