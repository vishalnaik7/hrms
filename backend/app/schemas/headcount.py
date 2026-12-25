import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ScenarioWrite(_Strict):
    name: str = Field(min_length=3, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    assumptions: str | None = Field(default=None, max_length=5000)
    period_start: date
    period_end: date
    department_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    location_ids: list[uuid.UUID] = Field(default_factory=list, max_length=100)


class PositionWrite(_Strict):
    title: str = Field(min_length=2, max_length=120)
    department_id: uuid.UUID | None = None
    location_id: uuid.UUID | None = None
    designation_id: uuid.UUID | None = None
    employment_type: Literal["full_time", "part_time", "contract", "intern"] = "full_time"
    planned_count: int = Field(ge=1, le=1000)
    target_start_date: date
    budget_amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    budget_currency: str | None = Field(default=None, pattern="^[A-Z]{3}$")
    status: Literal["planned", "on_hold", "cancelled"] = "planned"
    notes: str | None = Field(default=None, max_length=1000)
    manager_employee_id: uuid.UUID | None = None


class DepartureWrite(_Strict):
    month: date
    department_id: uuid.UUID | None = None
    departures: int = Field(ge=0, le=100000)


class DeparturesIn(_Strict):
    items: list[DepartureWrite] = Field(max_length=500)


class FillIn(_Strict):
    employee_id: uuid.UUID


class DecisionIn(_Strict):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)


class SubmitIn(_Strict):
    comment: str | None = Field(default=None, max_length=1000)


class FillOut(BaseModel):
    employee_id: uuid.UUID
    employee_name: str
    employee_code: str
    filled_at: datetime


class PositionOut(BaseModel):
    id: uuid.UUID
    title: str
    department_id: uuid.UUID | None
    department: str | None
    location_id: uuid.UUID | None
    location: str | None
    designation_id: uuid.UUID | None
    employment_type: str
    planned_count: int
    filled_count: int
    target_start_date: date
    # Null unless the caller has headcount:budget.
    budget_amount: Decimal | None
    budget_currency: str | None
    status: str
    notes: str | None
    manager_employee_id: uuid.UUID | None
    fills: list[FillOut]


class DepartureOut(BaseModel):
    month: date
    department_id: uuid.UUID | None
    department: str | None
    departures: int


class HistoryOut(BaseModel):
    version: int
    event: str
    actor: str | None
    comment: str | None
    created_at: datetime


class ScenarioOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    assumptions: str | None
    period_start: date
    period_end: date
    department_ids: list[uuid.UUID]
    location_ids: list[uuid.UUID]
    status: str
    version: int
    baseline_headcount: int | None
    created_by: str | None
    submitted_by: str | None
    submitted_at: datetime | None
    decided_by: str | None
    decided_at: datetime | None
    decision_comment: str | None
    planned_total: int
    budget_total: Decimal | None
    budget_visible: bool
    can_decide: bool
    created_at: datetime
    updated_at: datetime


class ScenarioDetail(ScenarioOut):
    positions: list[PositionOut]
    departures: list[DepartureOut]
    history: list[HistoryOut]


class MetricRow(BaseModel):
    key: str
    label: str
    approved_headcount: int | None
    active_employees: int
    planned_positions: int
    filled_positions: int
    open_positions: int
    remaining_capacity: int | None


class MonthPoint(BaseModel):
    month: date
    # Actual: employees in scope at month end (past and current months only).
    actual: int | None
    # Forecast: baseline + planned hires started by month end - expected departures so far.
    forecast: int | None
    planned_hires: int
    expected_departures: int


class PipelineRow(BaseModel):
    department_id: uuid.UUID | None
    department: str
    open_requisitions: int
    open_vacancies: int
    accepted_offers_not_handed_over: int


class SummaryOut(BaseModel):
    scenario_id: uuid.UUID | None
    scenario_name: str | None
    as_of: date
    totals: MetricRow
    by_department: list[MetricRow]
    by_location: list[MetricRow]
    months: list[MonthPoint]
    definitions: dict[str, str]
    # Phase 11: open hiring from Recruitment (counts only), or why it is not shown.
    recruitment_pipeline: list[PipelineRow] = []
    recruitment_pipeline_unavailable: str | None = None


class CompareRow(BaseModel):
    id: uuid.UUID
    name: str
    status: str
    period_start: date
    period_end: date
    baseline: int
    planned_hires: int
    expected_departures: int
    forecast_end: int
    budget_total: Decimal | None
    by_department: dict[str, int]
