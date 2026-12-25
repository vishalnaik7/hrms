import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.employee import EmployeeRef

MAX_TRIP_DAYS = 180


class TravelWrite(BaseModel):
    purpose: str = Field(min_length=3, max_length=300)
    origin: str | None = Field(default=None, max_length=120)
    destination: str = Field(min_length=2, max_length=120)
    start_date: date
    end_date: date
    estimated_amount: Decimal = Field(default=Decimal("0"), ge=0, le=Decimal("9999999999.99"), decimal_places=2)
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    notes: str | None = Field(default=None, max_length=5000)

    @field_validator("purpose", "destination")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def _dates(self) -> Self:
        if self.end_date < self.start_date:
            raise ValueError("The trip must end on or after its start date")
        if (self.end_date - self.start_date).days + 1 > MAX_TRIP_DAYS:
            raise ValueError(f"A trip can last at most {MAX_TRIP_DAYS} days")
        return self


class TravelCreate(TravelWrite):
    submit: bool = False


class TravelUpdate(TravelWrite):
    version: int


class DecisionIn(BaseModel):
    comment: str | None = Field(default=None, max_length=1000)


class HistoryItem(BaseModel):
    action: str
    actor: str | None
    comment: str | None
    at: datetime


class AttachmentOut(BaseModel):
    id: uuid.UUID
    name: str | None
    content_type: str
    size_bytes: int
    uploaded_at: datetime


class TravelOut(BaseModel):
    id: uuid.UUID
    employee: EmployeeRef
    department: str | None
    purpose: str
    origin: str | None
    destination: str
    start_date: date
    end_date: date
    days: int
    estimated_amount: Decimal
    currency: str
    notes: str | None
    status: str
    submitted_at: datetime | None
    decided_at: datetime | None
    decided_by: str | None
    decision_comment: str | None
    completed_at: datetime | None
    created_at: datetime
    version: int
    attachment_count: int
    can_edit: bool
    can_submit: bool
    can_withdraw: bool
    can_review: bool
    can_complete: bool


class TravelDetail(TravelOut):
    attachments: list[AttachmentOut]
    history: list[HistoryItem]


class BudgetRow(BaseModel):
    key: str
    currency: str
    trips: int
    estimated_amount: Decimal


class TravelSummary(BaseModel):
    year: int
    by_month: list[BudgetRow]
    by_department: list[BudgetRow]
    totals: list[BudgetRow]
    pending: int


TravelStatus = Literal["draft", "submitted", "under_review", "approved", "rejected", "cancelled", "completed"]
