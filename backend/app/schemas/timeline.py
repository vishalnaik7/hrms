import uuid
from datetime import datetime

from pydantic import BaseModel


class TimelineEvent(BaseModel):
    id: str
    type: str
    title: str
    detail: str | None = None
    occurred_at: datetime
    actor: str | None = None
    # In-app path; only set where the viewer may open the record.
    link: str | None = None


class TimelinePage(BaseModel):
    employee_id: uuid.UUID
    items: list[TimelineEvent]
    page: int
    page_size: int
    has_more: bool
    types: list[str]
