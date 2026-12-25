from datetime import date
from typing import Self

from pydantic import BaseModel, Field, model_validator


class ReminderRuleWrite(BaseModel):
    enabled: bool
    days_before: int = Field(ge=0, le=60)
    repeat_every_days: int | None = Field(default=None, ge=1, le=30)
    max_reminders: int = Field(ge=1, le=10)

    @model_validator(mode="after")
    def _repeat(self) -> Self:
        if self.max_reminders > 1 and self.repeat_every_days is None:
            raise ValueError("Set how often to repeat, or send one reminder only")
        return self


class ReminderRuleOut(BaseModel):
    kind: str
    description: str
    enabled: bool
    days_before: int
    repeat_every_days: int | None
    max_reminders: int
    configured: bool
    last_run_on: date | None
