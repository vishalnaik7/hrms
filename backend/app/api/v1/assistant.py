"""AI assistant API (Phase 10, features ``ai.policy_assistant`` and ``ai.hr_assistant``)."""

import json
import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import DB, Auth, require_feature
from app.billing.features import AI_POLICY
from app.core.errors import ValidationFailedError
from app.services import ai_governance_service, assistant_drafts, assistant_tools, knowledge_service
from app.services import assistant_service as svc
from app.services.workflow_service import company_today

router = APIRouter(prefix="/assistant", tags=["assistant"], dependencies=[Depends(require_feature(AI_POLICY))])


class SettingsIn(BaseModel):
    external_ai_enabled: bool
    daily_request_limit: int | None = Field(default=None, ge=1, le=100000)


class QuestionIn(BaseModel):
    question: str = Field(min_length=3, max_length=1000)


class FeedbackIn(BaseModel):
    value: Literal[1, -1]


class KnowledgeText(BaseModel):
    title: str = Field(min_length=2, max_length=200)
    text: str = Field(min_length=20, max_length=200000)
    effective_from: date | None = None
    audience: Literal["everyone", "roles"] = "everyone"
    role_ids: list[int] = Field(default_factory=list, max_length=50)
    replaces_id: uuid.UUID | None = None


@router.get("/status")
def status(db: DB, ctx: Auth) -> dict:
    return svc.status(db, ctx)


@router.put("/settings")
def settings(body: SettingsIn, db: DB, ctx: Auth) -> dict:
    """The company's opt-in to send questions and policy excerpts to the configured AI provider."""
    return svc.set_company_enabled(db, ctx, body.external_ai_enabled, body.daily_request_limit)


@router.post("/policy-questions")
def ask(body: QuestionIn, db: DB, ctx: Auth) -> dict:
    return svc.ask_policy(db, ctx, body.question, company_today(db, ctx.tenant_id))


@router.post("/requests/{request_id}/feedback", status_code=204)
def feedback(request_id: uuid.UUID, body: FeedbackIn, db: DB, ctx: Auth) -> Response:
    svc.feedback(db, ctx, request_id, body.value)
    return Response(status_code=204)


@router.get("/usage")
def usage(db: DB, ctx: Auth, days: int = 30) -> dict:
    return svc.usage(db, ctx, max(1, min(days, 90)))


class GovernanceIn(BaseModel):
    """Only the fields sent are changed."""

    model_config = ConfigDict(extra="forbid")

    policy_answers_enabled: bool | None = None
    assistant_actions_enabled: bool | None = None
    daily_request_limit: int | None = Field(default=None, ge=1, le=100000)
    monthly_token_quota: int | None = Field(default=None, ge=1000, le=10_000_000_000)
    input_price_per_mtok: Decimal | None = Field(default=None, ge=0, le=100000, decimal_places=4)
    output_price_per_mtok: Decimal | None = Field(default=None, ge=0, le=100000, decimal_places=4)
    price_currency: str | None = Field(default=None, pattern=r"^[A-Z]{3}$")


class JobDescriptionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2, max_length=120)
    department: str | None = Field(default=None, max_length=120)
    level: str | None = Field(default=None, max_length=60)
    responsibilities: list[str] = Field(default_factory=list, max_length=15)
    skills: list[str] = Field(default_factory=list, max_length=20)


class QuestionsIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role: str = Field(min_length=2, max_length=120)
    competencies: list[str] = Field(default_factory=list, max_length=10)
    count: int = Field(default=5, ge=1, le=10)


class SummaryIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    start: date | None = None
    end: date | None = None
    department_id: uuid.UUID | None = None


@router.post("/drafts/job-description")
def draft_job_description(body: JobDescriptionIn, db: DB, ctx: Auth) -> dict:
    """A draft only (``recruitment:manage``): nothing is saved or published."""
    return assistant_drafts.draft(db, ctx, "job_description", body.model_dump())


@router.post("/drafts/interview-questions")
def draft_interview_questions(body: QuestionsIn, db: DB, ctx: Auth) -> dict:
    return assistant_drafts.draft(db, ctx, "interview_questions", body.model_dump())


@router.post("/drafts/report-summary")
def draft_report_summary(body: SummaryIn, db: DB, ctx: Auth) -> dict:
    """Summarises only the dashboard sections the caller can already see (no names)."""
    return assistant_drafts.draft(db, ctx, "report_summary", body.model_dump())


@router.get("/governance")
def governance(db: DB, ctx: Auth, days: int = 30) -> dict:
    """Configuration, quotas, prompt versions and monitoring (``ai:usage:read``)."""
    return ai_governance_service.governance(db, ctx, days)


@router.patch("/governance")
def update_governance(body: GovernanceIn, db: DB, ctx: Auth) -> dict:
    """Change feature switches, limits, quota or prices; each change is versioned and audited."""
    return ai_governance_service.update_settings(db, ctx, body.model_dump(exclude_unset=True))


@router.get("/governance/history")
def governance_history(db: DB, ctx: Auth) -> list[dict]:
    return ai_governance_service.history(db, ctx)


@router.get("/knowledge")
def list_knowledge(db: DB, ctx: Auth, include_archived: bool = False) -> list[dict]:
    return knowledge_service.list_documents(db, ctx, include_archived)


@router.post("/knowledge", status_code=201)
def add_knowledge(body: KnowledgeText, db: DB, ctx: Auth) -> dict:
    return knowledge_service.add_text(db, ctx, body.model_dump())


@router.post("/knowledge/upload", status_code=201)
async def upload_knowledge(
    db: DB,
    ctx: Auth,
    file: UploadFile = File(...),
    title: Annotated[str, Form(min_length=2, max_length=200)] = "",
    audience: Annotated[Literal["everyone", "roles"], Form()] = "everyone",
    role_ids: Annotated[str, Form(max_length=500)] = "[]",
    effective_from: Annotated[date | None, Form()] = None,
    replaces_id: Annotated[uuid.UUID | None, Form()] = None,
) -> dict:
    try:
        roles = [int(x) for x in json.loads(role_ids)]
    except (ValueError, TypeError):
        raise ValidationFailedError("role_ids must be a JSON list of numbers") from None
    meta = {
        "title": title,
        "audience": audience,
        "role_ids": roles,
        "effective_from": effective_from,
        "replaces_id": replaces_id,
    }
    return knowledge_service.add_upload(db, ctx, await file.read(knowledge_service.MAX_UPLOAD + 1), file.filename, meta)


@router.post("/knowledge/import-policies")
def import_policies(db: DB, ctx: Auth) -> dict:
    return knowledge_service.import_policies(db, ctx)


@router.delete("/knowledge/{doc_id}", status_code=204)
def delete_knowledge(doc_id: uuid.UUID, db: DB, ctx: Auth) -> Response:
    knowledge_service.delete_document(db, ctx, doc_id)
    return Response(status_code=204)


class ToolIn(BaseModel):
    arguments: dict = Field(default_factory=dict)


class ChatIn(BaseModel):
    message: str = Field(min_length=2, max_length=1000)


@router.get("/tools")
def tools(db: DB, ctx: Auth) -> list[dict]:
    """Tools available to this user (by permission and plan), with their risk class."""
    return assistant_tools.describe(db, ctx)


@router.post("/tools/{name}")
def run_tool(name: str, body: ToolIn, db: DB, ctx: Auth) -> dict:
    return assistant_tools.invoke(db, ctx, name, body.arguments, source="user")


@router.post("/tool-calls/{call_id}/confirm")
def confirm(call_id: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return assistant_tools.decide(db, ctx, call_id, True)


@router.post("/tool-calls/{call_id}/reject")
def reject(call_id: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return assistant_tools.decide(db, ctx, call_id, False)


@router.post("/chat")
def chat(body: ChatIn, db: DB, ctx: Auth) -> dict:
    return svc.chat(db, ctx, body.message)
