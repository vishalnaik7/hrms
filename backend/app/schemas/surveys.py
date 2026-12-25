import uuid
from datetime import date, datetime
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from app.schemas.notification import Audience

SurveyKind = Literal["exit", "pulse", "engagement"]
QuestionType = Literal["rating", "scale_10", "single_choice", "multi_choice", "yes_no", "text"]
CHOICE_TYPES = ("single_choice", "multi_choice")


class QuestionWrite(BaseModel):
    text: str = Field(min_length=3, max_length=500)
    type: QuestionType
    options: list[str] | None = None
    required: bool = True

    @model_validator(mode="after")
    def _options(self) -> Self:
        if self.type in CHOICE_TYPES:
            opts = [o.strip() for o in self.options or []]
            if not 2 <= len(opts) <= 10 or any(not o or len(o) > 200 for o in opts):
                raise ValueError("Choice questions need 2–10 answers of 1–200 characters")
            if len({o.lower() for o in opts}) != len(opts):
                raise ValueError("Answers must be different")
            self.options = opts
        else:
            self.options = None
        self.text = self.text.strip()
        return self


class SurveyWrite(BaseModel):
    kind: SurveyKind
    title: str = Field(min_length=3, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    # Fixed at creation: the privacy model cannot change once answers may exist.
    anonymous: bool
    questions: list[QuestionWrite] = Field(min_length=1, max_length=50)
    audience: Audience = Field(default_factory=Audience)
    opens_at: datetime | None = None
    closes_at: datetime | None = None
    response_days: int | None = Field(default=None, ge=1, le=90)
    min_group_size: int = Field(default=5, ge=3, le=100)
    retention_days: int | None = Field(default=None, ge=30, le=3650)

    @field_validator("title")
    @classmethod
    def _strip(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.opens_at and self.closes_at and self.closes_at <= self.opens_at:
            raise ValueError("The survey must close after it opens")
        if self.kind == "exit":
            self.audience = Audience()
            self.response_days = self.response_days or 14
        return self


class QuestionOut(BaseModel):
    id: uuid.UUID
    position: int
    text: str
    type: str
    options: list[str] | None
    required: bool


class SurveyOut(BaseModel):
    id: uuid.UUID
    kind: str
    title: str
    description: str | None
    anonymous: bool
    status: str
    audience: dict | None
    opens_at: datetime | None
    closes_at: datetime | None
    response_days: int | None
    min_group_size: int
    retention_days: int | None
    opened_at: datetime | None
    closed_at: datetime | None
    created_at: datetime
    question_count: int
    invited: int
    completed: int
    privacy_note: str


class SurveyDetail(SurveyOut):
    questions: list[QuestionOut]


class AnswerIn(BaseModel):
    question_id: uuid.UUID
    number: int | None = None
    text: str | None = Field(default=None, max_length=2000)
    choices: list[int] | None = Field(default=None, max_length=10)


class ResponseIn(BaseModel):
    answers: list[AnswerIn] = Field(max_length=50)


class MySurvey(BaseModel):
    survey_id: uuid.UUID
    kind: str
    title: str
    description: str | None
    anonymous: bool
    privacy_note: str
    status: str  # pending, completed
    due_on: date | None
    closes_at: datetime | None
    question_count: int


class SurveyForm(BaseModel):
    survey_id: uuid.UUID
    title: str
    description: str | None
    anonymous: bool
    privacy_note: str
    questions: list[QuestionOut]


class AssignIn(BaseModel):
    offboarding_record_id: uuid.UUID


class InviteResult(BaseModel):
    invited: int


class QuestionResult(BaseModel):
    question_id: uuid.UUID
    text: str
    type: str
    answered: int
    average: float | None = None
    distribution: list[dict] | None = None
    texts: list[str] | None = None


class SurveyResults(BaseModel):
    survey_id: uuid.UUID
    anonymous: bool
    invited: int
    completed: int
    responses: int
    completion_rate: float | None
    min_group_size: int
    # True when there are fewer responses than the minimum group size (anonymous surveys).
    hidden: bool
    questions: list[QuestionResult]


class IndividualResponse(BaseModel):
    response_id: uuid.UUID
    employee_code: str | None
    full_name: str | None
    submitted_on: date
    answers: dict[str, str]
