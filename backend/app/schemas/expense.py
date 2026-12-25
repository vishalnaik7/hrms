import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, Field, model_validator

from app.schemas.common import ORMModel
from app.schemas.employee import EmployeeRef


class CategoryWrite(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=20, pattern=r"^[A-Za-z0-9_-]+$")
    description: str | None = Field(default=None, max_length=500)
    max_amount: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    receipt_required_above: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)


class CategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=500)
    max_amount: Decimal | None = Field(default=None, gt=0, max_digits=14, decimal_places=2)
    receipt_required_above: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    status: Literal["active", "inactive"] | None = None


class CategoryOut(ORMModel):
    id: uuid.UUID
    name: str
    code: str
    description: str | None
    max_amount: Decimal | None
    receipt_required_above: Decimal | None
    status: str


class ClaimCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class ClaimUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=200)


class ItemWrite(BaseModel):
    category_id: uuid.UUID
    expense_date: date
    description: str = Field(min_length=1, max_length=300)
    merchant: str | None = Field(default=None, max_length=120)
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)


class ItemOut(ORMModel):
    id: uuid.UUID
    category_id: uuid.UUID
    category_name: str = ""
    expense_date: date
    description: str
    merchant: str | None
    amount: Decimal
    has_receipt: bool = False
    receipt_name: str | None = None


class ClaimOut(ORMModel):
    id: uuid.UUID
    number: str
    employee: EmployeeRef | None = None
    title: str
    currency: str
    total_amount: Decimal
    status: str
    submitted_at: datetime | None
    reviewed_at: datetime | None
    review_comment: str | None
    reimburse_via_payroll: bool
    reimbursement_reference: str | None
    reimbursed_at: datetime | None
    created_at: datetime
    version: int
    items: list[ItemOut] = []
    problems: list[str] = []


class ClaimDecision(BaseModel):
    action: Literal["start_review", "approve", "reject"]
    comment: str | None = Field(default=None, max_length=1000)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.action == "reject" and not (self.comment and self.comment.strip()):
            raise ValueError("Give a reason for rejecting the claim")
        return self


class Reimbursement(BaseModel):
    """Either schedule through payroll (``period_id``) or record a payment made outside
    ConnectHiveCRM (``status``)."""

    method: Literal["payroll", "manual"]
    period_id: uuid.UUID | None = None
    status: Literal["processing", "reimbursed"] | None = None
    reference: str | None = Field(default=None, max_length=120)

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.method == "payroll" and self.period_id is None:
            raise ValueError("Choose the pay period")
        if self.method == "manual" and self.status is None:
            raise ValueError("Choose the reimbursement status")
        if self.method == "manual" and self.status == "reimbursed" and not (self.reference and self.reference.strip()):
            raise ValueError("Give the payment reference reported by your bank or payment provider")
        return self
