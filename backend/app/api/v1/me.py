"""Employee self-service: the caller's own dashboard, profile, correction requests,
onboarding/offboarding tasks and notification preferences.

Every route works on the authenticated user and their linked employee record only; no route
takes an employee id. Attendance, leave, overtime, expenses, documents and payslips keep their
module endpoints (``mine=true`` / ``/mine``), which are already limited to the caller.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Header, Path, Query
from pydantic import BaseModel, Field

from app.api.deps import DB, Auth, require, require_feature
from app.billing.features import NOTIFICATION_PREFERENCES, PROFILE_CORRECTIONS
from app.core.permissions import Perm
from app.schemas.employee import EmployeeOut
from app.schemas.ess import (
    CorrectionCreate,
    CorrectionDecision,
    CorrectionOut,
    MyChecklist,
    MyDashboard,
    MyProfileUpdate,
    MyTaskUpdate,
    ProfilePolicy,
)
from app.schemas.notification import PreferenceOut, PreferencesUpdate
from app.services import digest_service, ess_service, notification_service, push_service

router = APIRouter(prefix="/me", tags=["self-service"])
corrections_write = [
    Depends(require_feature(PROFILE_CORRECTIONS, write=True)),
    Depends(require(Perm.PROFILE_CORRECTION_REQUEST)),
]


@router.get("/dashboard", response_model=MyDashboard)
def dashboard(db: DB, ctx: Auth):
    """Everything on the employee home page in one bounded request; each section reports when
    it is not in the plan, not permitted or not set up."""
    return ess_service.dashboard(db, ctx)


@router.get("/profile", response_model=EmployeeOut, dependencies=[Depends(require(Perm.EMPLOYEES_READ_SELF))])
def get_profile(db: DB, ctx: Auth):
    """The caller's own record, without compensation."""
    return ess_service.get_profile(db, ctx)


@router.get("/profile/policy", response_model=ProfilePolicy)
def profile_policy(db: DB, ctx: Auth):
    return ess_service.profile_policy(db, ctx)


@router.patch("/profile", response_model=EmployeeOut, dependencies=[Depends(require(Perm.EMPLOYEES_UPDATE_SELF))])
def update_profile(body: MyProfileUpdate, db: DB, ctx: Auth):
    return ess_service.update_profile(db, ctx, body)


@router.post(
    "/profile/correction-requests", response_model=CorrectionOut, status_code=201, dependencies=corrections_write
)
def request_correction(body: CorrectionCreate, db: DB, ctx: Auth):
    return ess_service.request_correction(db, ctx, body)


@router.get(
    "/profile/correction-requests",
    response_model=list[CorrectionOut],
    dependencies=[Depends(require_feature(PROFILE_CORRECTIONS))],
)
def my_corrections(db: DB, ctx: Auth):
    return ess_service.list_corrections(db, ctx, mine=True)


@router.post(
    "/profile/correction-requests/{correction_id}/cancel", response_model=CorrectionOut, dependencies=corrections_write
)
def cancel_correction(correction_id: uuid.UUID, db: DB, ctx: Auth):
    return ess_service.cancel_correction(db, ctx, correction_id)


@router.get("/onboarding", response_model=list[MyChecklist])
def my_checklists(db: DB, ctx: Auth):
    """The caller's own onboarding/offboarding: their tasks and tasks HR made visible to them.
    No exit reasons, internal notes or HR-only tasks."""
    return ess_service.my_checklists(db, ctx)


@router.patch("/onboarding/{kind}/tasks/{task_id}", response_model=list[MyChecklist])
def update_my_task(
    kind: Annotated[Literal["onboarding", "offboarding"], Path()],
    task_id: uuid.UUID,
    body: MyTaskUpdate,
    db: DB,
    ctx: Auth,
):
    """Mark a task assigned to the caller done or not done."""
    return ess_service.update_my_task(db, ctx, kind, task_id, body)


@router.get(
    "/notification-preferences",
    response_model=list[PreferenceOut],
    dependencies=[Depends(require_feature(NOTIFICATION_PREFERENCES))],
)
def get_preferences(db: DB, ctx: Auth):
    return notification_service.preferences(db, ctx)


@router.patch(
    "/notification-preferences",
    response_model=list[PreferenceOut],
    dependencies=[Depends(require_feature(NOTIFICATION_PREFERENCES, write=True))],
)
def update_preferences(body: PreferencesUpdate, db: DB, ctx: Auth):
    return notification_service.update_preferences(db, ctx, body.items)


class DigestSetting(BaseModel):
    frequency: Literal["off", "daily", "weekly"]


@router.get(
    "/notification-digest",
    response_model=DigestSetting,
    dependencies=[Depends(require_feature(NOTIFICATION_PREFERENCES))],
)
def get_digest(db: DB, ctx: Auth):
    """E-mail summary of unread notifications: off, daily or weekly (Mondays)."""
    return DigestSetting(frequency=digest_service.get_setting(db, ctx))


@router.put(
    "/notification-digest",
    response_model=DigestSetting,
    dependencies=[Depends(require_feature(NOTIFICATION_PREFERENCES, write=True))],
)
def put_digest(body: DigestSetting, db: DB, ctx: Auth):
    return DigestSetting(frequency=digest_service.set_setting(db, ctx, body.frequency))


class PushConfig(BaseModel):
    enabled: bool
    public_key: str | None
    devices: int


class PushKeys(BaseModel):
    p256dh: str = Field(min_length=20, max_length=200)
    auth: str = Field(min_length=8, max_length=100)


class PushSubscriptionIn(BaseModel):
    endpoint: str = Field(max_length=1000)
    keys: PushKeys


class PushUnsubscribe(BaseModel):
    endpoint: str = Field(max_length=1000)


@router.get("/push", response_model=PushConfig)
def push_config(db: DB, ctx: Auth):
    """Browser push: whether it is set up, the VAPID public key, and how many of the caller's
    devices have it on. Pushes are generic ("You have a new notification")."""
    return push_service.config(db, ctx)


@router.post("/push/subscriptions", response_model=PushConfig)
def push_subscribe(
    body: PushSubscriptionIn,
    db: DB,
    ctx: Auth,
    user_agent: Annotated[str | None, Header()] = None,
):
    return push_service.subscribe(
        db, ctx, endpoint=body.endpoint, p256dh=body.keys.p256dh, auth=body.keys.auth, user_agent=user_agent
    )


@router.post("/push/unsubscribe", response_model=PushConfig)
def push_unsubscribe(body: PushUnsubscribe, db: DB, ctx: Auth):
    return push_service.unsubscribe(db, ctx, body.endpoint)


# --- Review (HR) ------------------------------------------------------------------------

corrections = APIRouter(
    prefix="/profile-corrections",
    tags=["self-service"],
    dependencies=[Depends(require_feature(PROFILE_CORRECTIONS)), Depends(require(Perm.PROFILE_CORRECTION_REVIEW))],
)


@corrections.get("", response_model=list[CorrectionOut])
def list_corrections(
    db: DB, ctx: Auth, status: Annotated[str | None, Query(pattern=r"^(pending|approved|rejected|cancelled)$")] = None
):
    return ess_service.list_corrections(db, ctx, mine=False, status=status)


@corrections.post(
    "/{correction_id}/decision",
    response_model=CorrectionOut,
    dependencies=[Depends(require_feature(PROFILE_CORRECTIONS, write=True)), Depends(require(Perm.EMPLOYEES_UPDATE))],
)
def decide(correction_id: uuid.UUID, body: CorrectionDecision, db: DB, ctx: Auth):
    return ess_service.review_correction(db, ctx, correction_id, body)
