import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field


class Metric(BaseModel):
    key: str
    label: str
    value: float | int | None
    unit: str | None = None
    # A second count shown next to the value (e.g. pending items older than the aging limit).
    secondary: int | None = None
    # The existing screen that lists the underlying records.
    link: str | None = None


class Series(BaseModel):
    key: str
    label: str
    points: list[tuple[str, float | int]] = Field(default_factory=list)


class Section(BaseModel):
    key: str
    title: str
    available: bool
    # not_in_plan, no_permission, not_implemented
    reason: str | None = None
    note: str | None = None
    metrics: list[Metric] = Field(default_factory=list)
    series: list[Series] = Field(default_factory=list)


class DashboardOut(BaseModel):
    scope: Literal["company", "team"]
    start: date
    end: date
    department_id: uuid.UUID | None
    location_id: uuid.UUID | None
    generated_at: datetime
    sections: list[Section]
