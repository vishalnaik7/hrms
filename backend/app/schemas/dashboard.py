import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel

from app.schemas.employee import EmployeeListItem, EmployeeRef


class CountBucket(BaseModel):
    label: str
    count: int


class CompanyDashboard(BaseModel):
    headcount: int
    active: int
    probation: int
    on_notice: int
    new_joiners_30d: int
    by_department: list[CountBucket]
    by_location: list[CountBucket]
    by_employment_type: list[CountBucket]
    joiners_by_month: list[CountBucket]
    generated_at: datetime


class TeamDashboard(BaseModel):
    team_size: int
    direct_reports: int
    by_status: list[CountBucket]
    by_designation: list[CountBucket]
    direct_report_list: list[EmployeeListItem]


class SelfDashboard(BaseModel):
    employee_id: uuid.UUID | None
    full_name: str | None
    employee_code: str | None
    department: str | None
    designation: str | None
    location: str | None
    date_of_joining: date | None
    tenure_days: int | None
    manager: EmployeeRef | None
    status: str | None


class AuditLogOut(BaseModel):
    id: int
    actor_user_id: uuid.UUID | None
    actor_email: str | None
    action: str
    resource_type: str
    resource_id: str | None
    metadata: dict[str, Any] | None
    ip_address: str | None
    created_at: datetime


class UsageItem(BaseModel):
    key: str
    description: str
    used: int
    limit: int | None


class AdminActivity(BaseModel):
    action: str
    actor: str | None
    resource_type: str
    created_at: datetime


class AdminOverview(BaseModel):
    """Company administration overview. Sections the caller may not see are None."""

    users_by_status: dict[str, int] | None
    pending_invitations: int | None
    departments: dict[str, int]
    locations: dict[str, int]
    teams: dict[str, int]
    employees: int
    employees_without_manager: int
    employees_without_department: int
    employees_without_location: int
    usage: list[UsageItem] | None
    recent_activity: list[AdminActivity] | None
    recent_imports: int | None
