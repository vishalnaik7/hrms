import uuid
from datetime import date, datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Period = Literal[
    "custom",
    "this_month",
    "last_month",
    "this_quarter",
    "last_quarter",
    "this_year",
    "last_year",
    "last_30_days",
    "last_90_days",
]
Schedule = Literal["none", "daily", "weekly", "monthly"]


class ReportFilters(BaseModel):
    """Validated filters; each report accepts only the fields it lists. Relative periods are
    resolved when the report runs (company time zone), so scheduled reports move with time."""

    model_config = ConfigDict(extra="forbid")

    period: Period | None = None
    start: date | None = None
    end: date | None = None
    department_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    employment_type: Literal["full_time", "part_time", "contract", "intern"] | None = None
    status: str | None = Field(default=None, max_length=30)
    leave_type_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _custom(self) -> Self:
        if self.period == "custom" and not (self.start and self.end):
            raise ValueError("A custom period needs a start and an end date")
        if self.start and self.end and self.end < self.start:
            raise ValueError("The end date is before the start date")
        return self


class FilterSpec(BaseModel):
    name: str
    label: str
    kind: str  # period, department, location, employment_type, status, leave_type, asset_category
    options: list[str] | None = None


class ReportDefinitionOut(BaseModel):
    key: str
    title: str
    description: str
    columns: list[str]
    filters: list[FilterSpec]
    available: bool
    reason: str | None = None


class PreviewIn(BaseModel):
    report_key: str = Field(max_length=60)
    filters: ReportFilters = Field(default_factory=ReportFilters)


class PreviewOut(BaseModel):
    report_key: str
    columns: list[str]
    rows: list[list[str]]
    truncated: bool
    start: date | None
    end: date | None


class SavedReportWrite(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    report_key: str = Field(max_length=60)
    filters: ReportFilters = Field(default_factory=ReportFilters)
    schedule: Schedule = "none"


class SavedReportOut(BaseModel):
    id: uuid.UUID
    name: str
    report_key: str
    report_title: str
    filters: dict
    schedule: str
    next_run_at: datetime | None
    last_run_at: datetime | None
    created_at: datetime


class RunIn(BaseModel):
    report_key: str = Field(max_length=60)
    filters: ReportFilters = Field(default_factory=ReportFilters)
    format: Literal["csv", "xlsx", "pdf"] = "csv"


class SavedRunIn(BaseModel):
    format: Literal["csv", "xlsx", "pdf"] = "csv"


class ReportRunOut(BaseModel):
    id: uuid.UUID
    report_key: str
    report_title: str
    saved_report_id: uuid.UUID | None
    saved_report_name: str | None
    trigger: str
    status: str
    row_count: int | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    downloadable: bool
    format: str = "csv"
