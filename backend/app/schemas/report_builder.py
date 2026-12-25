import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

AGGREGATIONS = ("count", "count_distinct", "sum", "avg", "min", "max")
CHARTS = ("table", "bar", "line", "pie", "kpi")
PERIODS = (
    "this_month",
    "last_month",
    "this_quarter",
    "last_quarter",
    "this_year",
    "last_year",
    "last_30_days",
    "last_90_days",
    "last_12_months",
    "custom",
)


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class FilterIn(_Strict):
    field: str = Field(max_length=60)
    op: str = Field(max_length=20)
    value: Any = None


class GroupIn(_Strict):
    field: str = Field(max_length=60)
    bucket: Literal["none", "month", "year"] = "none"


class AggregationIn(_Strict):
    fn: Literal["count", "count_distinct", "sum", "avg", "min", "max"]
    # Omitted for "count": counts records.
    field: str | None = Field(default=None, max_length=60)


class SortIn(_Strict):
    # An output column key: a field id, "group:<n>" or "agg:<n>".
    key: str = Field(max_length=70)
    direction: Literal["asc", "desc"] = "asc"


class DateRangeIn(_Strict):
    period: Literal[
        "this_month",
        "last_month",
        "this_quarter",
        "last_quarter",
        "this_year",
        "last_year",
        "last_30_days",
        "last_90_days",
        "last_12_months",
        "custom",
    ] = "last_90_days"
    start: date | None = None
    end: date | None = None


class ReportDefinition(_Strict):
    source: str = Field(max_length=40)
    fields: list[str] = Field(default_factory=list, max_length=20)
    filters: list[FilterIn] = Field(default_factory=list, max_length=10)
    group_by: list[GroupIn] = Field(default_factory=list, max_length=2)
    aggregations: list[AggregationIn] = Field(default_factory=list, max_length=5)
    sort: list[SortIn] = Field(default_factory=list, max_length=3)
    date_range: DateRangeIn | None = None
    chart: Literal["table", "bar", "line", "pie", "kpi"] = "table"


class ReportWrite(_Strict):
    name: str = Field(min_length=3, max_length=120)
    description: str | None = Field(default=None, max_length=500)
    definition: ReportDefinition


class ShareIn(_Strict):
    visibility: Literal["private", "shared"]
    role_ids: list[int] = Field(default_factory=list, max_length=20)


class FieldOut(BaseModel):
    id: str
    label: str
    type: str
    ref: str | None
    values: list[str]
    operators: list[str]
    aggregations: list[str]
    groupable: bool
    sensitivity: str
    available: bool


class SourceOut(BaseModel):
    key: str
    label: str
    description: str
    date_field: str | None
    max_days: int | None
    available: bool
    reason: str | None
    fields: list[FieldOut]


class ColumnOut(BaseModel):
    key: str
    label: str
    type: str


class ResultOut(BaseModel):
    columns: list[ColumnOut]
    rows: list[list[Any]]
    truncated: bool
    chart: str
    range_start: date | None
    range_end: date | None


class ReportOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    source: str
    source_label: str
    definition: dict
    chart: str
    visibility: str
    shared_role_ids: list[int]
    owner: str | None
    is_owner: bool
    can_edit: bool
    created_at: datetime
    updated_at: datetime
