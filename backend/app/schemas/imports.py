import uuid
from datetime import datetime

from pydantic import BaseModel


class ImportOut(BaseModel):
    id: uuid.UUID
    status: str
    original_name: str | None
    send_invitations: bool
    total_rows: int
    valid_rows: int
    invalid_rows: int
    processed_rows: int
    succeeded_rows: int
    failed_rows: int
    # Rows that would create a new employee record / take a user seat, and what the plan
    # still allows (None = unlimited), so the preview can warn before confirming.
    new_employees: int
    employee_slots_left: int | None
    user_seats_left: int | None
    ignored_columns: list[str]
    last_error: str | None
    created_by: str | None
    created_at: datetime
    confirmed_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None


class ImportRowOut(BaseModel):
    row_number: int
    status: str
    email: str | None
    full_name: str | None
    role: str | None
    department: str | None
    location: str | None
    manager_email: str | None
    action: str | None  # "create employee + invite", "link employee EMP001 + invite"
    errors: list[dict[str, str]]


class ImportConfirm(BaseModel):
    send_invitations: bool = True
