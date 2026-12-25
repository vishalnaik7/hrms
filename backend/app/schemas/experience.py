import uuid
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.employee import EmployeeRef
from app.schemas.notification import Audience


class PollWrite(BaseModel):
    question: str = Field(min_length=3, max_length=300)
    description: str | None = Field(default=None, max_length=5000)
    options: list[str] = Field(min_length=2, max_length=10)
    anonymous: bool = False
    results_visibility: Literal["always", "after_vote", "after_close", "managers_only"] = "after_vote"
    audience: Audience = Field(default_factory=Audience)
    starts_at: datetime | None = None
    ends_at: datetime | None = None

    @field_validator("options")
    @classmethod
    def _options(cls, v: list[str]) -> list[str]:
        cleaned = [o.strip() for o in v]
        if any(not o or len(o) > 200 for o in cleaned):
            raise ValueError("Each answer needs 1–200 characters")
        if len({o.lower() for o in cleaned}) != len(cleaned):
            raise ValueError("Answers must be different")
        return cleaned

    @model_validator(mode="after")
    def _dates(self) -> Self:
        if self.starts_at and self.ends_at and self.ends_at <= self.starts_at:
            raise ValueError("The poll must end after it starts")
        return self


class PollOptionOut(BaseModel):
    id: uuid.UUID
    label: str
    votes: int | None  # None when results are not visible to the caller


class PollOut(BaseModel):
    id: uuid.UUID
    question: str
    description: str | None
    status: str
    anonymous: bool
    results_visibility: str
    audience: dict
    starts_at: datetime | None
    ends_at: datetime | None
    published_at: datetime | None
    closed_at: datetime | None
    open_for_voting: bool
    has_voted: bool
    my_option_id: uuid.UUID | None  # named polls only
    results_visible: bool
    total_votes: int | None
    options: list[PollOptionOut]
    can_manage: bool
    created_at: datetime


class VoteIn(BaseModel):
    option_id: uuid.UUID


class PollResponseRow(BaseModel):
    employee: EmployeeRef | None
    user_email: str
    option: str
    created_at: datetime


class CategoryWrite(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    description: str | None = Field(default=None, max_length=300)


class CategoryOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    status: str


class RecognitionWrite(BaseModel):
    recipient_employee_id: uuid.UUID
    category_id: uuid.UUID | None = None
    message: str = Field(min_length=5, max_length=1000)

    @field_validator("message")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()


class RecognitionOut(BaseModel):
    id: uuid.UUID
    author: EmployeeRef | None
    recipient: EmployeeRef
    category: str | None
    message: str
    status: str
    open_reports: int | None  # moderators only
    created_at: datetime
    can_report: bool
    reported_by_me: bool


class ReportIn(BaseModel):
    reason: str = Field(min_length=5, max_length=500)


class ModerationIn(BaseModel):
    action: Literal["hide", "restore", "remove", "dismiss_reports"]
    reason: str = Field(min_length=3, max_length=500)


class ModerationOut(BaseModel):
    action: str
    reason: str | None
    actor_email: str | None
    created_at: datetime
