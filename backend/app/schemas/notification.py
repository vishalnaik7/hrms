import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.common import ORMModel


class NotificationOut(ORMModel):
    id: int
    type: str
    title: str
    body: str | None
    resource_type: str | None
    resource_id: str | None
    link: str | None
    read_at: datetime | None
    created_at: datetime
    # Phase 11: where the recipient's own copies went (null = not requested). "accepted" for push
    # means a push service took it, not that it was shown.
    email_status: str | None = None
    push_status: str | None = None


class ModuleCount(BaseModel):
    module: str
    total: int
    unread: int


class PreferenceOut(BaseModel):
    category: str
    in_app: bool
    email: bool


class PreferenceWrite(BaseModel):
    category: Literal["attendance", "leave", "payroll", "expenses", "documents", "onboarding", "announcements"]
    in_app: bool
    email: bool


class PreferencesUpdate(BaseModel):
    items: list[PreferenceWrite] = Field(min_length=1, max_length=20)


class UnreadCount(BaseModel):
    unread: int


class Audience(BaseModel):
    """Who sees an announcement: everyone in the company, or members whose employee record
    is in one of the departments or locations (ids must belong to the company)."""

    all: bool = True
    department_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)
    location_ids: list[uuid.UUID] = Field(default_factory=list, max_length=50)

    @model_validator(mode="after")
    def _consistent(self) -> "Audience":
        if not self.all and not (self.department_ids or self.location_ids):
            raise ValueError("choose everyone, or at least one department or location")
        if self.all:
            self.department_ids, self.location_ids = [], []
        return self


class AnnouncementWrite(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    body: str = Field(min_length=1, max_length=10_000)
    audience: Audience = Field(default_factory=Audience)

    @field_validator("title", "body")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()


class AnnouncementUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=3, max_length=200)
    body: str | None = Field(default=None, min_length=1, max_length=10_000)
    audience: Audience | None = None


class AnnouncementOut(BaseModel):
    id: uuid.UUID
    title: str
    body: str
    audience: dict[str, Any]
    status: str
    published_at: datetime | None
    archived_at: datetime | None
    created_by: str | None
    created_at: datetime
    updated_at: datetime
    can_manage: bool
    read: bool = False
