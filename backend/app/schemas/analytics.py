import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel


class Section(BaseModel):
    key: str
    title: str
    definition: str
    available: bool
    # not_in_plan, no_permission
    reason: str | None = None
    data: dict[str, Any]


class AnalyticsOut(BaseModel):
    start: date
    end: date
    timezone: str
    department_id: uuid.UUID | None
    location_id: uuid.UUID | None
    min_group_size: int
    # Hidden when a department/location filter leaves fewer employees than min_group_size.
    headcount: int
    headcount_hidden: bool
    data_quality: dict[str, int]
    generated_at: datetime
    sections: list[Section]
