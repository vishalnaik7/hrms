import uuid
from datetime import date, datetime

from pydantic import BaseModel, Field, field_validator


class CategoryOut(BaseModel):
    id: uuid.UUID
    name: str
    code: str
    description: str | None
    is_sensitive: bool
    is_required: bool
    status: str


class CategoryWrite(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    code: str = Field(min_length=2, max_length=40, pattern=r"^[a-z0-9_]+$")
    description: str | None = Field(default=None, max_length=300)
    is_sensitive: bool = False
    is_required: bool = False


class CategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=100)
    description: str | None = Field(default=None, max_length=300)
    is_sensitive: bool | None = None
    is_required: bool | None = None
    status: str | None = Field(default=None, pattern=r"^(active|inactive)$")


class DocumentOut(BaseModel):
    id: uuid.UUID
    employee_id: uuid.UUID
    title: str
    category: CategoryOut
    original_name: str | None
    content_type: str
    size_bytes: int
    status: str
    review_status: str
    scan_status: str
    notes: str | None
    expires_on: date | None
    uploaded_by: str | None
    uploaded_at: datetime
    reviewed_at: datetime | None
    archived_at: datetime | None
    can_manage: bool


class DocumentUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    category_id: uuid.UUID | None = None
    notes: str | None = Field(default=None, max_length=1000)
    expires_on: date | None = None
    review_status: str | None = Field(default=None, pattern=r"^(submitted|verified|rejected)$")

    @field_validator("title")
    @classmethod
    def _strip(cls, v: str | None) -> str | None:
        return v.strip() if v is not None else None


class DownloadLink(BaseModel):
    url: str
    expires_at: datetime
