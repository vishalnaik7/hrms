"""Workflow automation (Growth plan: ``workflows.workflow_automation``): definitions, versions,
validation and publishing, run history and retries, and approval tasks raised by workflows."""

import uuid
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import DB, Auth, require, require_feature
from app.billing.features import WORKFLOWS
from app.core.permissions import Perm
from app.schemas.common import Page
from app.schemas.workflows import (
    ApprovalOut,
    DecisionIn,
    ExecutionDetail,
    ExecutionOut,
    ValidationResult,
    WorkflowCreate,
    WorkflowDetail,
    WorkflowOut,
    WorkflowUpdate,
)
from app.services import workflow_insights_service, workflow_templates
from app.services import workflow_service as svc

router = APIRouter(
    prefix="/workflows",
    tags=["workflows"],
    dependencies=[Depends(require_feature(WORKFLOWS)), Depends(require(Perm.WORKFLOWS_MANAGE))],
)
write = [Depends(require_feature(WORKFLOWS, write=True))]

# Approval tasks are answered by whoever a workflow names (managers, role holders), so this
# router needs the feature but not the management permission; the service checks eligibility.
approvals = APIRouter(
    prefix="/workflow-approvals", tags=["workflows"], dependencies=[Depends(require_feature(WORKFLOWS))]
)


@router.get("/catalog")
def catalog():
    """Triggers, condition fields and operators, and actions the editor may use."""
    return svc.catalog()


@router.get("/sla")
def sla(db: DB, ctx: Auth, days: Annotated[int, Query(ge=1, le=366)] = 90) -> list[dict]:
    """Approval turnaround per workflow: decided, average hours, % within the due time, overdue."""
    return svc.sla_report(db, ctx, days)


# Phase 17: workflow intelligence (read-only; registered before "/{workflow_id}").
@router.get("/insights")
def insights(db: DB, ctx: Auth, days: Annotated[int, Query(ge=1, le=366)] = 30) -> dict:
    """Per workflow: runs by status, success rate, duration p50/p95, retries, failing steps, error groups."""
    return workflow_insights_service.insights(db, ctx, days=days)


@router.get("/bottlenecks")
def bottlenecks(db: DB, ctx: Auth, days: Annotated[int, Query(ge=1, le=366)] = 90) -> dict:
    """Approval steps ranked by overdue count and p95 decision time."""
    return workflow_insights_service.bottlenecks(db, ctx, days=days)


@router.get("/{workflow_id}/versions")
def versions(workflow_id: uuid.UUID, db: DB, ctx: Auth) -> list[dict]:
    return workflow_insights_service.versions(db, ctx, workflow_id)


@router.get("/{workflow_id}/compare")
def compare(
    workflow_id: uuid.UUID,
    db: DB,
    ctx: Auth,
    from_version: Annotated[int, Query(alias="from", ge=1)],
    to_version: Annotated[int, Query(alias="to", ge=1)],
) -> dict:
    """Structural comparison of two published versions (trigger, conditions, steps)."""
    return workflow_insights_service.compare(db, ctx, workflow_id, from_version, to_version)


@router.get("/templates", response_model=list[dict])
def list_templates(db: DB, ctx: Auth):
    """Ready-made workflows (Phase 11); each says whether it is available for the company."""
    return workflow_templates.list_templates(db, ctx)


@router.post("/templates/{key}", response_model=WorkflowDetail, status_code=status.HTTP_201_CREATED, dependencies=write)
def create_from_template(key: str, db: DB, ctx: Auth):
    """Create a *draft* from a template; review, validate and publish it like any workflow."""
    return workflow_templates.create_from_template(db, ctx, key)


@router.get("", response_model=Page[WorkflowOut])
def list_workflows(
    db: DB,
    ctx: Auth,
    status_: Annotated[str | None, Query(alias="status", pattern="^(draft|active|paused|archived)$")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return svc.list_workflows(db, ctx, status=status_, page=page, page_size=page_size)


@router.post("", response_model=WorkflowDetail, status_code=status.HTTP_201_CREATED, dependencies=write)
def create_workflow(body: WorkflowCreate, db: DB, ctx: Auth):
    return svc.create_workflow(db, ctx, body)


@router.get("/runs", response_model=Page[ExecutionOut])
def list_runs(
    db: DB,
    ctx: Auth,
    workflow_id: uuid.UUID | None = None,
    status_: Annotated[str | None, Query(alias="status", max_length=20)] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    page_size: Annotated[int, Query(ge=1, le=100)] = 25,
):
    return svc.list_executions(db, ctx, workflow_id=workflow_id, status=status_, page=page, page_size=page_size)


@router.get("/runs/{execution_id}", response_model=ExecutionDetail)
def get_run(execution_id: uuid.UUID, db: DB, ctx: Auth):
    """A run with its step records and the exact version it ran (read-only)."""
    return svc.get_execution(db, ctx, execution_id)


@router.post("/runs/{execution_id}/retry", response_model=ExecutionDetail, dependencies=write)
def retry_run(execution_id: uuid.UUID, db: DB, ctx: Auth):
    """Retry a failed run from the step that failed; completed steps are not repeated."""
    return svc.retry(db, ctx, execution_id)


@router.post("/runs/{execution_id}/{action}", response_model=ExecutionDetail, dependencies=write)
def control_run(execution_id: uuid.UUID, action: Literal["pause", "resume", "cancel"], db: DB, ctx: Auth):
    """Pause, resume or cancel one run. Completed steps are not undone."""
    return svc.control_run(db, ctx, execution_id, action)


@router.get("/{workflow_id}", response_model=WorkflowDetail)
def get_workflow(workflow_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.get_workflow(db, ctx, workflow_id)


@router.patch("/{workflow_id}", response_model=WorkflowDetail, dependencies=write)
def update_workflow(workflow_id: uuid.UUID, body: WorkflowUpdate, db: DB, ctx: Auth):
    """Edits the draft; the published version keeps running until the draft is published."""
    return svc.update_workflow(db, ctx, workflow_id, body)


@router.post("/{workflow_id}/validate", response_model=ValidationResult)
def validate(workflow_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.validate(db, ctx, workflow_id)


@router.post("/{workflow_id}/publish", response_model=WorkflowDetail, dependencies=write)
def publish(workflow_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.publish(db, ctx, workflow_id)


@router.post("/{workflow_id}/clone", response_model=WorkflowDetail, status_code=201, dependencies=write)
def clone(workflow_id: uuid.UUID, db: DB, ctx: Auth):
    return svc.clone(db, ctx, workflow_id)


@router.post("/{workflow_id}/webhook-secret", response_model=dict, dependencies=write)
def rotate_webhook_secret(workflow_id: uuid.UUID, db: DB, ctx: Auth):
    """New signing secret for this workflow's webhook steps, shown once."""
    return svc.rotate_webhook_secret(db, ctx, workflow_id)


@router.post("/{workflow_id}/{action}", response_model=WorkflowDetail, dependencies=write)
def set_status(workflow_id: uuid.UUID, action: Literal["pause", "resume", "archive"], db: DB, ctx: Auth):
    return svc.set_status(db, ctx, workflow_id, action)


@approvals.get("", response_model=list[ApprovalOut])
def my_approvals(db: DB, ctx: Auth, include_decided: bool = False):
    return svc.my_approvals(db, ctx, include_decided=include_decided)


class DelegationIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    delegate_user_id: uuid.UUID
    starts_on: date
    ends_on: date
    reason: str | None = Field(default=None, max_length=300)


@approvals.get("/delegations")
def list_delegations(db: DB, ctx: Auth) -> list[dict]:
    """Delegations the caller gave or received (Phase 14)."""
    return svc.list_delegations(db, ctx)


@approvals.get("/delegations/candidates")
def delegate_candidates(db: DB, ctx: Auth, q: Annotated[str, Query(max_length=60)] = "") -> list[dict]:
    """Active colleagues to delegate to (name only, 2+ characters, at most 20)."""
    return svc.delegate_candidates(db, ctx, q)


@approvals.post("/delegations", status_code=status.HTTP_201_CREATED)
def create_delegation(body: DelegationIn, db: DB, ctx: Auth) -> dict:
    """Let a colleague decide the caller's personal workflow approvals for a period (≤ 92 days)."""
    return svc.create_delegation(db, ctx, body.model_dump())


@approvals.post("/delegations/{delegation_id}/revoke")
def revoke_delegation(delegation_id: uuid.UUID, db: DB, ctx: Auth) -> dict:
    return svc.revoke_delegation(db, ctx, delegation_id)


@approvals.post("/{approval_id}/decision", response_model=ApprovalOut)
def decide(approval_id: uuid.UUID, body: DecisionIn, db: DB, ctx: Auth):
    return svc.decide(db, ctx, approval_id, body)
