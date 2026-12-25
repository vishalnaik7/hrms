import uuid
from datetime import datetime
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Condition(_Strict):
    field: str = Field(max_length=60)
    op: str = Field(max_length=20)
    value: Any = None


class Party(_Strict):
    """Who receives or approves: the employee the event is about, their manager, everyone
    holding a company role, or one named user."""

    kind: Literal["employee", "manager", "role", "user"]
    role_id: int | None = None
    user_id: uuid.UUID | None = None


class NotifyStep(_Strict):
    type: Literal["notify", "email"]
    recipient: Party
    title: str = Field(min_length=3, max_length=150)
    body: str | None = Field(default=None, max_length=1000)


class TaskStep(_Strict):
    type: Literal["create_task"]
    title: str = Field(min_length=2, max_length=200)
    description: str | None = Field(default=None, max_length=1000)
    assignee: Party
    due_in_days: int = Field(default=3, ge=0, le=365)
    employee_visible: bool = False


class ApprovalStep(_Strict):
    """Pause until the approver decides. Phase 11: ``additional_approvers`` decide the same step in
    parallel — ``mode="all"`` needs every approval (one rejection stops the run), ``mode="any"``
    lets the first decision settle it. ``escalate_to`` receives a pending approval once when it
    times out (with ``escalation_days`` more to decide) instead of the run stopping."""

    type: Literal["approval"]
    approver: Party
    title: str = Field(min_length=3, max_length=200)
    instructions: str | None = Field(default=None, max_length=1000)
    timeout_days: int = Field(default=7, ge=1, le=60)
    additional_approvers: list[Party] = Field(default_factory=list, max_length=4)
    mode: Literal["all", "any"] = "all"
    escalate_to: Party | None = None
    escalation_days: int = Field(default=3, ge=1, le=30)


class WaitStep(_Strict):
    type: Literal["wait"]
    days: int = Field(ge=1, le=90)


class AuditStep(_Strict):
    type: Literal["audit"]
    note: str = Field(min_length=3, max_length=300)


class StartWorkflowStep(_Strict):
    type: Literal["start_workflow"]
    workflow_id: uuid.UUID


class BranchStep(_Strict):
    """If/else (Phase 9): when the conditions do not hold, continue at step ``else_step`` (0-based,
    always later than this step; the number of steps means "finish"). Jumps only go forward, so a
    workflow always ends."""

    type: Literal["branch"]
    conditions: list[Condition] = Field(min_length=1, max_length=10)
    match: Literal["all", "any"] = "all"
    else_step: int = Field(ge=1, le=20)


class GotoStep(_Strict):
    """Continue at a later step (ends a "then" block). Forward only."""

    type: Literal["goto"]
    step: int = Field(ge=1, le=20)


class WebhookStep(_Strict):
    """POST a signed, minimal JSON event to an https URL (Phase 9)."""

    type: Literal["webhook"]
    url: str = Field(min_length=12, max_length=500)


class SmsStep(_Strict):
    """Text message to recipients' verified mobile numbers through the configured SMS provider."""

    type: Literal["sms"]
    recipient: Party
    text: str = Field(min_length=3, max_length=160)


Step = Annotated[
    NotifyStep
    | TaskStep
    | ApprovalStep
    | WaitStep
    | AuditStep
    | StartWorkflowStep
    | BranchStep
    | GotoStep
    | WebhookStep
    | SmsStep,
    Field(discriminator="type"),
]


class Definition(_Strict):
    conditions: list[Condition] = Field(default_factory=list, max_length=10)
    steps: list[Step] = Field(default_factory=list, max_length=20)


class WorkflowCreate(_Strict):
    name: str = Field(min_length=3, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    trigger: str = Field(max_length=60)
    definition: Definition = Field(default_factory=Definition)


class WorkflowUpdate(_Strict):
    name: str | None = Field(default=None, min_length=3, max_length=120)
    description: str | None = Field(default=None, max_length=1000)
    trigger: str | None = Field(default=None, max_length=60)
    definition: Definition | None = None


class Issue(BaseModel):
    path: str
    message: str
    severity: Literal["error", "warning"]


class ValidationResult(BaseModel):
    valid: bool
    issues: list[Issue]
    preview: list[str]


class VersionOut(BaseModel):
    id: uuid.UUID
    version: int
    trigger: str
    definition: dict
    published_at: datetime
    published_by: str | None


class WorkflowOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    trigger: str
    trigger_label: str
    status: str
    draft: dict
    draft_changed: bool
    current_version: int | None
    last_validated_at: datetime | None
    created_at: datetime
    updated_at: datetime
    runs_last_30_days: int = 0
    failed_last_30_days: int = 0
    webhook_secret_set: bool = False


class WorkflowDetail(WorkflowOut):
    versions: list[VersionOut]


class StepOut(BaseModel):
    step_index: int
    step_type: str
    status: str
    summary: str | None
    finished_at: datetime


class ExecutionOut(BaseModel):
    id: uuid.UUID
    workflow_id: uuid.UUID
    workflow_name: str
    version: int
    event_type: str
    employee: str | None
    status: str
    current_step: int
    attempts: int
    error_summary: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    next_attempt_at: datetime | None
    paused_from: str | None = None


class ExecutionDetail(ExecutionOut):
    steps: list[StepOut]
    definition: dict


class ApprovalOut(BaseModel):
    id: uuid.UUID
    execution_id: uuid.UUID
    workflow_name: str
    title: str
    instructions: str | None
    employee: str | None
    status: str
    due_at: datetime | None
    created_at: datetime
    decided_by: str | None
    decided_at: datetime | None
    comment: str | None
    can_decide: bool
    # Phase 11: this approval was handed on after the original approver did not decide in time.
    escalated: bool = False
    # Phase 14: the approver this item is decided on behalf of (delegation), if not the caller.
    on_behalf_of: str | None = None


class DecisionIn(_Strict):
    approve: bool
    comment: str | None = Field(default=None, max_length=1000)
