"""Employee personal records (Phase 9): emergency contacts, bank details, tax declarations and
policy acknowledgements. Rules and permissions: ``app.services.people_service``."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, EmailStr, Field

from app.api.deps import DB, Auth, require_feature
from app.api.v1.auth import _ip
from app.billing.features import EMPLOYEE_DIRECTORY, EMPLOYEE_DOCUMENTS, PAYROLL
from app.services import people_service as svc
from app.services import workflow_service

records = APIRouter(
    prefix="/employees/{employee_id}",
    tags=["employee records"],
    dependencies=[Depends(require_feature(EMPLOYEE_DIRECTORY))],
)
bank_admin = APIRouter(
    prefix="/payroll/bank-accounts",
    tags=["employee records"],
    dependencies=[Depends(require_feature(EMPLOYEE_DIRECTORY))],
)
tax = APIRouter(prefix="/tax-declarations", tags=["tax declarations"], dependencies=[Depends(require_feature(PAYROLL))])
policies = APIRouter(prefix="/policies", tags=["policies"], dependencies=[Depends(require_feature(EMPLOYEE_DOCUMENTS))])

FY = Annotated[str, Query(min_length=4, max_length=9, pattern=r"^[0-9A-Za-z-]+$")]


class ContactIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    relationship: str = Field(min_length=2, max_length=60)
    phone: str = Field(min_length=6, max_length=24, pattern=r"^[0-9+()\- ]+$")
    alternate_phone: str | None = Field(default=None, max_length=24, pattern=r"^[0-9+()\- ]*$")
    email: EmailStr | None = None
    is_primary: bool = False


class ContactsIn(BaseModel):
    items: list[ContactIn] = Field(max_length=5)


class ContactOut(ContactIn):
    id: uuid.UUID
    email: str | None = None


class BankIn(BaseModel):
    account_holder: str = Field(min_length=2, max_length=120)
    bank_name: str = Field(min_length=2, max_length=120)
    routing_code: str = Field(min_length=4, max_length=24)
    account_number: str = Field(min_length=4, max_length=40)


class BankOut(BaseModel):
    account_holder: str
    bank_name: str
    routing_code: str
    account_number_masked: str
    account_number: str | None = None
    status: str
    verified_at: datetime | None
    rejection_reason: str | None
    updated_at: datetime


class Decision(BaseModel):
    approve: bool
    comment: str | None = Field(default=None, max_length=500)


@records.get("/emergency-contacts", response_model=list[ContactOut])
def list_contacts(employee_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.list_contacts(db, ctx, employee_id)


@records.put("/emergency-contacts", response_model=list[ContactOut])
def save_contacts(employee_id: uuid.UUID, body: ContactsIn, db: DB, ctx: Auth):
    return svc.save_contacts(db, ctx, employee_id, [i.model_dump() for i in body.items])


@records.get("/bank-account", response_model=BankOut | None)
def get_bank(employee_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_bank(db, ctx, employee_id)


@records.put("/bank-account", response_model=BankOut)
def save_bank(employee_id: uuid.UUID, body: BankIn, db: DB, ctx: Auth):
    return svc.save_bank(db, ctx, employee_id, body.model_dump())


@records.post("/bank-account/reveal", response_model=BankOut)
def reveal_bank(employee_id: uuid.UUID, db: DB, ctx: Auth):
    """Full account number for payroll processors; every reveal is audited."""
    return svc.reveal_bank(db, ctx, employee_id)


@records.post("/bank-account/verification", response_model=BankOut)
def verify_bank(employee_id: uuid.UUID, body: Decision, db: DB, ctx: Auth):
    return svc.verify_bank(db, ctx, employee_id, body.approve, body.comment)


class BankRow(BaseModel):
    employee_id: uuid.UUID
    employee_code: str
    name: str
    account: BankOut | None


@bank_admin.get("", response_model=list[BankRow])
def bank_overview(db: DB, ctx: Auth):
    return svc.bank_overview(db, ctx)


# --- Tax declarations ----------------------------------------------------------------------


class ItemIn(BaseModel):
    code: str = Field(min_length=2, max_length=30, pattern=r"^[A-Za-z0-9_.-]+$")
    label: str = Field(min_length=2, max_length=150)
    description: str | None = Field(default=None, max_length=500)
    max_amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    active: bool = True
    position: int = Field(default=0, ge=0, le=999)
    # Phase 2: the tax-rule section this item counts towards (a key of the year's approved
    # income-tax rule, e.g. its section_limits), and whether a verified proof is needed.
    section: str | None = Field(default=None, max_length=20, pattern=r"^[A-Z0-9_]{2,20}$")
    proof_required: bool = False


class ItemOut(BaseModel):
    id: uuid.UUID
    code: str
    label: str
    description: str | None
    max_amount: Decimal | None
    active: bool
    section: str | None = None
    proof_required: bool = False


class WindowIn(BaseModel):
    financial_year: str = Field(min_length=4, max_length=9, pattern=r"^[0-9A-Za-z-]+$")
    opens_on: date
    closes_on: date


class WindowOut(WindowIn):
    pass


class LineIn(BaseModel):
    item_id: uuid.UUID
    amount: Decimal = Field(ge=0, max_digits=14, decimal_places=2)
    note: str | None = Field(default=None, max_length=300)


Month = Annotated[str, Field(pattern=r"^20[0-9]{2}-(0[1-9]|1[0-2])$")]
Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]


class RentIn(BaseModel):
    from_: Month = Field(alias="from")
    to: Month
    monthly_rent: Money
    metro: bool = False
    landlord_name: str | None = Field(default=None, max_length=150)
    landlord_pan: str | None = Field(default=None, max_length=10)
    address: str | None = Field(default=None, max_length=300)

    model_config = {"populate_by_name": True}


class HomeLoanIn(BaseModel):
    annual_interest: Money
    lender: str | None = Field(default=None, max_length=150)
    self_occupied: bool = True


class PreviousEmployerIn(BaseModel):
    employer_name: str | None = Field(default=None, max_length=150)
    salary: Money
    tds: Money
    pf: Money = Decimal("0")
    pt: Money = Decimal("0")


class DeclarationIn(BaseModel):
    financial_year: str = Field(min_length=4, max_length=9, pattern=r"^[0-9A-Za-z-]+$")
    lines: list[LineIn] = Field(max_length=100)
    submit: bool = False
    # Phase 2 (optional; omitted values keep what was saved).
    regime: Literal["old", "new"] | None = None
    rent: list[RentIn] | None = Field(default=None, max_length=24)
    home_loan: HomeLoanIn | None = None
    previous_employer: PreviousEmployerIn | None = None


class LineOut(BaseModel):
    item_id: uuid.UUID
    label: str
    amount: Decimal
    note: str | None
    section: str | None = None
    proof_required: bool = False
    approved_amount: Decimal | None = None


class DeclarationOut(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    financial_year: str
    status: str
    submitted_at: datetime | None
    reviewed_at: datetime | None
    review_comment: str | None
    lines: list[LineOut]
    total: Decimal
    approved_total: Decimal | None = None
    regime: str | None = None
    rent: list[dict] = []
    home_loan: dict | None = None
    previous_employer: dict | None = None
    employee_name: str | None = None


DeclarationStatus = Literal["draft", "submitted", "under_review", "approved", "rejected", "resubmission_required"]


class DeclarationDecision(BaseModel):
    action: Literal["start_review", "approve", "reject", "request_resubmission"]
    comment: str | None = Field(default=None, max_length=500)
    # Approved amount per item; items left out are accepted as declared (or as limited by
    # approved proofs where the item needs proof).
    approved_amounts: dict[uuid.UUID, Money] | None = None


@tax.get("/items", response_model=list[ItemOut])
def list_items(db: DB, ctx: Auth, include_inactive: bool = False):
    return svc.list_items(db, ctx, include_inactive=include_inactive)


@tax.post("/items", response_model=ItemOut, status_code=201)
def create_item(body: ItemIn, db: DB, ctx: Auth):
    return svc.save_item(db, ctx, body.model_dump())


@tax.put("/items/{item_id}", response_model=ItemOut)
def update_item(item_id: uuid.UUID, body: ItemIn, db: DB, ctx: Auth):
    return svc.save_item(db, ctx, body.model_dump(), item_id)


@tax.get("/windows", response_model=list[WindowOut])
def list_windows(db: DB, ctx: Auth):
    return svc.windows(db, ctx)


@tax.put("/windows", response_model=list[WindowOut])
def save_window(body: WindowIn, db: DB, ctx: Auth):
    return svc.save_window(db, ctx, body.financial_year, body.opens_on, body.closes_on)


@tax.get("/mine", response_model=DeclarationOut | None)
def my_declaration(db: DB, ctx: Auth, financial_year: FY):
    return svc.my_declaration(db, ctx, financial_year)


@tax.put("/mine", response_model=DeclarationOut)
def save_mine(body: DeclarationIn, db: DB, ctx: Auth):
    today = workflow_service.company_today(db, ctx.tenant_id)
    details = body.model_dump(include={"regime", "home_loan", "previous_employer"}, exclude_none=True)
    if body.rent is not None:
        details["rent"] = [r.model_dump(by_alias=True) for r in body.rent]
    return svc.save_my_declaration(
        db,
        ctx,
        body.financial_year,
        [ln.model_dump() for ln in body.lines],
        submit=body.submit,
        today=today,
        details=details or None,
    )


@tax.get("", response_model=list[DeclarationOut])
def list_declarations(
    db: DB,
    ctx: Auth,
    financial_year: FY,
    status: Annotated[DeclarationStatus | None, Query()] = None,
):
    return svc.list_declarations(db, ctx, financial_year, status)


@tax.post("/{declaration_id}/review", response_model=DeclarationOut)
def review(declaration_id: uuid.UUID, body: Decision, db: DB, ctx: Auth):
    return svc.review_declaration(db, ctx, declaration_id, body.approve, body.comment)


@tax.post("/{declaration_id}/decision", response_model=DeclarationOut)
def decide(declaration_id: uuid.UUID, body: DeclarationDecision, db: DB, ctx: Auth):
    """Phase 2 review workflow: start review, approve (optionally with per-item approved amounts),
    reject, or ask for resubmission."""
    return svc.decide_declaration(db, ctx, declaration_id, body.action, body.comment, body.approved_amounts)


# --- Policies -----------------------------------------------------------------------------


class PolicyIn(BaseModel):
    title: str = Field(min_length=3, max_length=200)
    body: str = Field(max_length=20000)


class PolicyOut(BaseModel):
    id: uuid.UUID
    title: str
    status: str
    current_version: int | None
    body: str | None
    published_at: datetime | None
    my_acknowledged_at: datetime | None
    draft_body: str | None = None
    acknowledged: int | None = None
    expected: int | None = None


class AckIn(BaseModel):
    version: int = Field(ge=1)


class AckRow(BaseModel):
    employee_code: str
    name: str
    email: str
    acknowledged_at: datetime | None


@policies.get("", response_model=list[PolicyOut])
def list_policies(db: DB, ctx: Auth):
    return svc.list_policies(db, ctx)


@policies.post("", response_model=PolicyOut, status_code=201)
def create_policy(body: PolicyIn, db: DB, ctx: Auth):
    return svc.save_policy(db, ctx, body.title, body.body)


@policies.put("/{policy_id}", response_model=PolicyOut)
def update_policy(policy_id: uuid.UUID, body: PolicyIn, db: DB, ctx: Auth):
    return svc.save_policy(db, ctx, body.title, body.body, policy_id)


@policies.post("/{policy_id}/publish", response_model=PolicyOut)
def publish_policy(policy_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.publish_policy(db, ctx, policy_id)


@policies.post("/{policy_id}/acknowledge", response_model=PolicyOut)
def acknowledge(policy_id: uuid.UUID, body: AckIn, request: Request, db: DB, ctx: Auth):
    return svc.acknowledge(db, ctx, policy_id, body.version, _ip(request))


@policies.get("/{policy_id}/acknowledgements", response_model=list[AckRow])
def acknowledgements(policy_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.acknowledgement_report(db, ctx, policy_id)
