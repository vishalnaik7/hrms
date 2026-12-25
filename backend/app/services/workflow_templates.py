"""Ready-made workflow templates (Phase 11). Creating one makes an ordinary *draft* workflow that
the administrator reviews, validates and publishes; nothing runs until then. Templates only use
catalog steps, so they cannot do more than a hand-built workflow. Role approvers are resolved to
the company's system roles when the draft is created.
"""

from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.billing import entitlements
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError
from app.core.permissions import RoleCode
from app.schemas.workflows import WorkflowCreate, WorkflowDetail
from app.services import workflow_service
from app.services.role_service import system_role_id
from app.services.workflow_catalog import TRIGGERS


@dataclass(frozen=True)
class Template:
    key: str
    name: str
    description: str
    trigger: str
    definition: dict[str, Any]
    note: str | None = None
    # Set when the template cannot be offered at all (missing module).
    blocked: str | None = None


def _role(code: RoleCode) -> dict[str, Any]:
    return {"kind": "role", "role_code": code.value}


TEMPLATES: tuple[Template, ...] = (
    Template(
        "onboarding_documents_it",
        "Onboarding: documents → manager approval → IT assets",
        "When onboarding starts, ask the new joiner for documents, have the manager confirm them, then "
        "give HR a task to assign IT assets.",
        "onboarding.started",
        {
            "conditions": [],
            "steps": [
                {
                    "type": "create_task",
                    "title": "Upload your joining documents",
                    "assignee": {"kind": "employee"},
                    "due_in_days": 3,
                    "employee_visible": True,
                },
                {
                    "type": "approval",
                    "approver": {"kind": "manager"},
                    "title": "Confirm joining documents for {employee}",
                    "timeout_days": 5,
                    "escalate_to": _role(RoleCode.HR_ADMIN),
                },
                {
                    "type": "create_task",
                    "title": "Assign laptop and accounts to {employee}",
                    "assignee": _role(RoleCode.HR_ADMIN),
                    "due_in_days": 2,
                },
            ],
        },
    ),
    Template(
        "long_leave_hr_review",
        "Leave: HR review of long leave",
        "After a manager approves leave of more than 3 days, HR reviews it and the employee is told. "
        "The manager's decision and the attendance update stay in the leave module.",
        "leave.approved",
        {
            "conditions": [{"field": "days", "op": "gt", "value": 3}],
            "steps": [
                {
                    "type": "approval",
                    "approver": _role(RoleCode.HR_ADMIN),
                    "title": "HR review: long leave for {employee}",
                },
                {"type": "notify", "recipient": {"kind": "employee"}, "title": "HR reviewed your leave"},
            ],
        },
        note="Attendance is updated by the leave approval itself; the workflow adds the HR review.",
    ),
    Template(
        "positive_feedback_hiring_approval",
        "Recruitment: positive feedback → hiring approval",
        "When an interviewer recommends a candidate, HR and the company admin approve going to an offer "
        "(both must approve).",
        "recruitment.feedback_submitted",
        {
            "conditions": [{"field": "recommendation", "op": "in", "value": ["strong_yes", "yes"]}],
            "steps": [
                {
                    "type": "approval",
                    "approver": _role(RoleCode.HR_ADMIN),
                    "additional_approvers": [_role(RoleCode.COMPANY_ADMIN)],
                    "mode": "all",
                    "title": "Hiring approval: positive interview feedback",
                },
                {
                    "type": "notify",
                    "recipient": _role(RoleCode.HR_EXECUTIVE),
                    "title": "Hiring approved: prepare the offer",
                },
            ],
        },
        note="An approval here never hires anyone: the offer still needs its own approval in Recruitment.",
    ),
    Template(
        "project_assignment",
        "Projects: tell the manager about a new assignment",
        "When an employee is added to a project, their manager is told so availability can be planned.",
        "project.member_added",
        {
            "conditions": [],
            "steps": [
                {"type": "notify", "recipient": {"kind": "manager"}, "title": "{employee} was added to a project"}
            ],
        },
    ),
    Template(
        "project_completion_review",
        "Projects: completion review",
        "When a project is marked completed, the company admin reviews it and the outcome is recorded.",
        "project.completed",
        {
            "conditions": [],
            "steps": [
                {"type": "approval", "approver": _role(RoleCode.COMPANY_ADMIN), "title": "Completion review"},
                {"type": "audit", "note": "Project completion review approved"},
            ],
        },
    ),
    Template(
        "performance_review",
        "Performance review: manager → HR → final approval",
        "Not offered: review decisions are made in the Performance module (Phase 14), which has its own "
        "stages. Use the review reminder templates to chase deadlines.",
        "workflow.started",
        {"conditions": [], "steps": []},
        blocked="covered_by_module",
    ),
    # --- Phase 15 examples ---------------------------------------------------------------------
    Template(
        "offboarding_handover",
        "Offboarding: hand-over, asset recovery and access",
        "When offboarding starts, HR gets a task to recover assets and revoke access, the manager confirms the "
        "hand-over, and the employee is told the process has started.",
        "offboarding.started",
        {
            "conditions": [],
            "steps": [
                {"type": "notify", "recipient": {"kind": "employee"}, "title": "Your exit process has started"},
                {
                    "type": "create_task",
                    "title": "Recover assets and revoke access for {employee}",
                    "assignee": _role(RoleCode.HR_ADMIN),
                    "due_in_days": 3,
                },
                {
                    "type": "approval",
                    "approver": {"kind": "manager"},
                    "title": "Confirm work hand-over for {employee}",
                    "timeout_days": 5,
                    "escalate_to": _role(RoleCode.HR_ADMIN),
                },
            ],
        },
        note="Clearances and the Full & Final settlement stay in Exits and Full & Final.",
    ),
    Template(
        "expense_finance_review",
        "Expenses: finance review of large claims",
        "After a claim above 25,000 is submitted, Finance reviews it as well as the manager.",
        "expense.submitted",
        {
            "conditions": [{"field": "total_amount", "op": "gt", "value": 25000}],
            "steps": [
                {
                    "type": "approval",
                    "approver": _role(RoleCode.FINANCE),
                    "title": "Finance review: large expense claim from {employee}",
                    "timeout_days": 3,
                    "escalate_to": _role(RoleCode.COMPANY_ADMIN),
                },
                {"type": "notify", "recipient": {"kind": "employee"}, "title": "Finance reviewed your expense claim"},
            ],
        },
        note="The amount is an example; change it before publishing. The claim's own approval stays in Expenses.",
    ),
    Template(
        "asset_allocation_ack",
        "Assets: confirm receipt of an assigned asset",
        "When an asset is assigned, the employee is told and gets a task to confirm they received it.",
        "asset.assigned",
        {
            "conditions": [],
            "steps": [
                {"type": "notify", "recipient": {"kind": "employee"}, "title": "A company asset was assigned to you"},
                {
                    "type": "create_task",
                    "title": "Confirm you received the asset assigned to you",
                    "assignee": {"kind": "employee"},
                    "due_in_days": 2,
                    "employee_visible": True,
                },
            ],
        },
    ),
    Template(
        "document_expiry_reminder",
        "Documents: expiry reminder",
        "When an employee document expires within 30 days, the employee is asked to upload a renewed copy and HR "
        "is told.",
        "document.expiring",
        {
            "conditions": [],
            "steps": [
                {
                    "type": "notify",
                    "recipient": {"kind": "employee"},
                    "title": "A document of yours expires soon: please upload a renewed copy",
                },
                {
                    "type": "notify",
                    "recipient": _role(RoleCode.HR_EXECUTIVE),
                    "title": "A document of {employee} expires soon",
                },
            ],
        },
    ),
    Template(
        "performance_self_review_reminder",
        "Performance: self-review reminder",
        "Three days before the self-review deadline, employees who have not submitted are reminded.",
        "performance.review_due",
        {
            "conditions": [{"field": "stage", "op": "eq", "value": "self_review"}],
            "steps": [
                {
                    "type": "notify",
                    "recipient": {"kind": "employee"},
                    "title": "Your self-review is due soon",
                }
            ],
        },
    ),
    Template(
        "performance_manager_review_reminder",
        "Performance: manager review reminder",
        "Three days before the manager-review deadline, the manager is reminded of each pending review.",
        "performance.review_due",
        {
            "conditions": [{"field": "stage", "op": "eq", "value": "manager_review"}],
            "steps": [
                {
                    "type": "notify",
                    "recipient": {"kind": "manager"},
                    "title": "The review of {employee} is due soon",
                }
            ],
        },
    ),
    Template(
        "probation_confirmation",
        "Employee confirmation after probation",
        "Two weeks before probation ends, the manager recommends confirmation, HR approves, and HR gets a task to "
        "issue the confirmation letter and update the employee's status.",
        "employee.probation_ending",
        {
            "conditions": [],
            "steps": [
                {
                    "type": "approval",
                    "approver": {"kind": "manager"},
                    "title": "Recommend confirming {employee} after probation",
                    "timeout_days": 7,
                    "escalate_to": _role(RoleCode.HR_ADMIN),
                },
                {
                    "type": "approval",
                    "approver": _role(RoleCode.HR_ADMIN),
                    "title": "Approve confirmation of {employee}",
                    "timeout_days": 5,
                },
                {
                    "type": "create_task",
                    "title": "Issue the confirmation letter to {employee} and set their status to active",
                    "assignee": _role(RoleCode.HR_ADMIN),
                    "due_in_days": 3,
                },
            ],
        },
        note="Needs the probation length in Company settings. Approvals never change the employee's status "
        "themselves: HR does that, so a person stays responsible for the decision.",
    ),
)


def _resolve(db: Session, value: Any) -> Any:
    if isinstance(value, dict):
        if "role_code" in value:
            return {"kind": "role", "role_id": system_role_id(db, RoleCode(value["role_code"]))}
        return {k: _resolve(db, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_resolve(db, v) for v in value]
    return value


def _status(db: Session, ctx: AuthContext, t: Template) -> str | None:
    if t.blocked:
        return t.blocked
    feature = TRIGGERS[t.trigger].feature
    if feature and not entitlements.allowed(db, ctx.tenant_id, feature):
        return "not_in_plan"
    return None


def list_templates(db: Session, ctx: AuthContext) -> list[dict]:
    workflow_service._require(ctx)
    return [
        {
            "key": t.key,
            "name": t.name,
            "description": t.description,
            "trigger": t.trigger,
            "trigger_label": TRIGGERS[t.trigger].label,
            "note": t.note,
            "available": _status(db, ctx, t) is None,
            "reason": _status(db, ctx, t),
        }
        for t in TEMPLATES
    ]


def create_from_template(db: Session, ctx: AuthContext, key: str) -> WorkflowDetail:
    t = next((x for x in TEMPLATES if x.key == key), None)
    if t is None:
        raise NotFoundError("Unknown template")
    workflow_service._require(ctx)
    reason = _status(db, ctx, t)
    if reason:
        raise ConflictError("This template is not available for your company", code=reason)
    data = WorkflowCreate(
        name=t.name[:120], description=t.description, trigger=t.trigger, definition=_resolve(db, t.definition)
    )
    return workflow_service.create_workflow(db, ctx, data)
