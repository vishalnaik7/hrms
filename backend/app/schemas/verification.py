import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.schemas.employee import EmployeeRef

Mode = Literal["off", "optional", "required"]


class PolicyWrite(BaseModel):
    selfie_mode: Mode = "off"
    location_mode: Mode = "off"
    outside_action: Literal["flag", "block"] = "flag"
    max_accuracy_m: int = Field(default=150, ge=10, le=5000)
    selfie_retention_days: int = Field(default=30, ge=1, le=365)
    location_retention_days: int = Field(default=90, ge=1, le=365)
    # Shown to employees before they consent; empty uses the built-in text.
    purpose_text: str = Field(default="", max_length=1000)


class PolicyOut(BaseModel):
    selfie_mode: str
    location_mode: str
    # After applying the plan: a mode for a feature the plan lacks is off.
    effective_selfie_mode: str
    effective_location_mode: str
    selfie_available: bool
    location_available: bool
    outside_action: str
    max_accuracy_m: int
    selfie_retention_days: int
    location_retention_days: int
    consent_version: int
    purpose_text: str
    active_geofences: int


class MyVerificationPolicy(BaseModel):
    selfie_mode: str
    location_mode: str
    purpose_text: str
    consent_version: int
    selfie_consent: bool
    location_consent: bool
    exempt: bool
    outside_action: str
    max_accuracy_m: int
    selfie_retention_days: int
    location_retention_days: int
    verified_punch_required: bool


class ConsentIn(BaseModel):
    kind: Literal["selfie", "location"]
    version: int


class GeofenceWrite(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    location_id: uuid.UUID | None = None
    latitude: Decimal = Field(ge=-90, le=90, max_digits=9, decimal_places=6)
    longitude: Decimal = Field(ge=-180, le=180, max_digits=9, decimal_places=6)
    radius_m: int = Field(ge=20, le=5000)
    status: Literal["active", "inactive"] = "active"


class GeofenceOut(BaseModel):
    id: uuid.UUID
    name: str
    location_id: uuid.UUID | None
    location: str | None
    # Coordinates are returned to administrators and reviewers only.
    latitude: Decimal | None
    longitude: Decimal | None
    radius_m: int
    status: str


class LocationCheckIn(BaseModel):
    latitude: float | None = Field(default=None, ge=-90, le=90)
    longitude: float | None = Field(default=None, ge=-180, le=180)
    accuracy_m: int | None = Field(default=None, ge=0, le=100_000)


class LocationCheckOut(BaseModel):
    result: str
    geofence: str | None
    distance_m: int | None
    max_accuracy_m: int
    accepted: bool


class ReviewIn(BaseModel):
    status: Literal["accepted", "rejected"]
    note: str | None = Field(default=None, max_length=500)


class VerificationOut(BaseModel):
    id: uuid.UUID
    employee: EmployeeRef
    punch_kind: str
    occurred_at: datetime
    work_date: date
    location_result: str
    geofence: str | None
    distance_m: int | None
    accuracy_m: int | None
    latitude: Decimal | None
    longitude: Decimal | None
    location_error: str | None
    location_erased: bool
    selfie_result: str
    has_selfie: bool
    review_status: str
    reviewed_by: str | None
    reviewed_at: datetime | None
    review_note: str | None
    exempt: bool


class ExemptionIn(BaseModel):
    employee_id: uuid.UUID
    reason: str = Field(min_length=3, max_length=500)
    valid_until: date | None = None


class ExemptionOut(BaseModel):
    id: uuid.UUID
    employee: EmployeeRef
    reason: str
    valid_until: date | None
    granted_by: str | None
    granted_at: datetime
