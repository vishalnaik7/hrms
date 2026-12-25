import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field

from app.schemas.employee import EmployeeRef


class ProviderOut(BaseModel):
    code: str
    name: str
    simulated: bool


class ESignConfigOut(BaseModel):
    feature_available: bool
    available_providers: list[ProviderOut]
    configured: bool
    provider: str | None = None
    provider_name: str | None = None
    simulated: bool = False
    status: str = "unconfigured"
    account_id: str | None = None
    api_key_hint: str | None = None
    webhook_secret_set: bool = False
    webhook_url: str
    last_test_at: datetime | None = None
    last_test_ok: bool | None = None
    last_test_message: str | None = None


class ESignConfigWrite(BaseModel):
    provider: str = Field(max_length=40)
    account_id: str | None = Field(default=None, max_length=200)
    # Omit to keep the stored values; never returned.
    api_key: str | None = Field(default=None, min_length=1, max_length=2000)
    webhook_secret: str | None = Field(default=None, min_length=16, max_length=500)


class RecipientIn(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    email: EmailStr


class SignatureRequestIn(BaseModel):
    document_id: uuid.UUID
    subject: str = Field(min_length=3, max_length=200)
    message: str | None = Field(default=None, max_length=1000)
    # Additional signers (e.g. a company signatory). The employee is always the first signer.
    extra_recipients: list[RecipientIn] = Field(default_factory=list, max_length=5)
    expires_in_days: int = Field(default=14, ge=1, le=90)


class RecipientOut(BaseModel):
    position: int
    name: str
    email: str
    status: str
    signed_at: datetime | None


class EventOut(BaseModel):
    status: str
    source: str
    actor: str | None
    occurred_at: datetime


class SignatureRequestOut(BaseModel):
    id: uuid.UUID
    employee: EmployeeRef
    document_id: uuid.UUID
    document_title: str
    signed_document_id: uuid.UUID | None
    provider: str
    simulated: bool
    subject: str
    status: str
    expires_at: datetime | None
    completed_at: datetime | None
    created_at: datetime
    created_by: str | None
    recipients: list[RecipientOut]


class SignatureRequestDetail(SignatureRequestOut):
    events: list[EventOut]
