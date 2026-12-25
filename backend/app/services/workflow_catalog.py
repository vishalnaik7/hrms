"""What workflows may react to and do (Phase 8). Everything here is code: a definition can only
name triggers, fields, operators and actions listed below, with values of the declared type.
There is no expression language and nothing from a definition is ever executed.
"""

from dataclasses import dataclass, field
from datetime import date
from typing import Any

# Field types and the operators each accepts.
OPERATORS: dict[str, tuple[str, ...]] = {
    "ref": ("eq", "ne", "in", "present", "absent"),
    "enum": ("eq", "ne", "in", "present", "absent"),
    "number": ("eq", "ne", "gt", "lt", "present", "absent"),
    "date": ("eq", "before", "after", "present", "absent"),
    "string": ("eq", "ne", "contains", "present", "absent"),
}
OPERATOR_LABELS = {
    "eq": "equals",
    "ne": "does not equal",
    "in": "is one of",
    "gt": "greater than",
    "lt": "less than",
    "before": "before",
    "after": "after",
    "contains": "contains",
    "present": "is present",
    "absent": "is absent",
}


@dataclass(frozen=True)
class FieldDef:
    name: str
    label: str
    type: str
    # For "ref": the referenced entity (department, location, designation, leave_type,
    # asset_category, document_category); for "enum": the allowed values.
    ref: str | None = None
    values: tuple[str, ...] = ()


@dataclass(frozen=True)
class TriggerDef:
    key: str
    label: str
    description: str
    feature: str | None
    fields: tuple[FieldDef, ...] = field(default_factory=tuple)
    # False for events not about an employee (candidates, projects, schedules): "employee" and
    # "manager" recipients/approvers and checklist tasks are then not available (Phase 11).
    about_employee: bool = True

    def field(self, name: str) -> FieldDef | None:
        return next((f for f in self.fields if f.name == name), None)


EMPLOYMENT_TYPES = ("full_time", "part_time", "contract", "intern")
_DEPT = FieldDef("department_id", "Department", "ref", "department")
_LOC = FieldDef("location_id", "Location", "ref", "location")
_TYPE = FieldDef("employment_type", "Employment type", "enum", values=EMPLOYMENT_TYPES)
_DESIG = FieldDef("designation_id", "Designation", "ref", "designation")

TRIGGERS: dict[str, TriggerDef] = {
    t.key: t
    for t in (
        TriggerDef(
            "employee.created",
            "Employee created",
            "A new employee record was created.",
            None,
            (_DEPT, _LOC, _TYPE, _DESIG, FieldDef("date_of_joining", "Date of joining", "date")),
        ),
        TriggerDef(
            "employee.department_changed",
            "Employee joins a department",
            "An employee's department changed (including joining one for the first time).",
            None,
            (_DEPT, FieldDef("previous_department_id", "Previous department", "ref", "department"), _LOC, _TYPE),
        ),
        TriggerDef(
            "employee.joined",
            "Pre-boarded employee joined",
            "HR completed the joining transition of a pre-boarding record.",
            "growth.advanced_preboarding",
            (_DEPT, _LOC, _TYPE, _DESIG, FieldDef("date_of_joining", "Date of joining", "date")),
        ),
        TriggerDef(
            "onboarding.started",
            "Onboarding begins",
            "An onboarding checklist was started.",
            "core.onboarding",
            (_DEPT, _LOC, _TYPE, FieldDef("start_date", "Start date", "date")),
        ),
        TriggerDef(
            "onboarding.task_overdue",
            "Onboarding task becomes overdue",
            "A pending onboarding task passed its due date (raised once per task).",
            "core.onboarding",
            (
                _DEPT,
                FieldDef(
                    "category",
                    "Task category",
                    "enum",
                    values=("hr", "it", "finance", "facilities", "manager", "employee", "compliance", "other"),
                ),
                FieldDef("due_date", "Due date", "date"),
            ),
        ),
        TriggerDef(
            "offboarding.started",
            "Offboarding begins",
            "An offboarding checklist was started.",
            "core.offboarding",
            (_DEPT, _LOC, _TYPE, FieldDef("exit_date", "Exit date", "date")),
        ),
        TriggerDef(
            "leave.submitted",
            "Leave request submitted",
            "An employee submitted a leave request.",
            "attendance.leave_management",
            (
                _DEPT,
                FieldDef("leave_type_id", "Leave type", "ref", "leave_type"),
                FieldDef("days", "Days", "number"),
                FieldDef("start_date", "Start date", "date"),
            ),
        ),
        TriggerDef(
            "leave.approved",
            "Leave request approved",
            "A leave request was approved.",
            "attendance.leave_management",
            (
                _DEPT,
                FieldDef("leave_type_id", "Leave type", "ref", "leave_type"),
                FieldDef("days", "Days", "number"),
                FieldDef("start_date", "Start date", "date"),
            ),
        ),
        TriggerDef(
            "expense.submitted",
            "Expense claim submitted",
            "An expense claim was submitted for approval.",
            "expenses.expense_management",
            (_DEPT, FieldDef("total_amount", "Total amount", "number"), FieldDef("currency", "Currency", "string")),
        ),
        TriggerDef(
            "expense.approved",
            "Expense claim approved",
            "An expense claim was approved.",
            "expenses.expense_management",
            (_DEPT, FieldDef("total_amount", "Total amount", "number"), FieldDef("currency", "Currency", "string")),
        ),
        TriggerDef(
            "asset.assigned",
            "Asset assigned",
            "A company asset was assigned to an employee.",
            "strength.asset_tracking",
            (_DEPT, FieldDef("category_id", "Asset category", "ref", "asset_category")),
        ),
        TriggerDef(
            "asset.return_due",
            "Asset return due",
            "An assigned asset is due back within 3 days (raised once per assignment).",
            "strength.asset_tracking",
            (
                _DEPT,
                FieldDef("category_id", "Asset category", "ref", "asset_category"),
                FieldDef("expected_return_date", "Expected return date", "date"),
            ),
        ),
        TriggerDef(
            "document.expiring",
            "Employee document expiring",
            "A document with an expiry date expires within 30 days (raised once per document and date).",
            "core.employee_documents",
            (
                _DEPT,
                FieldDef("category_id", "Document category", "ref", "document_category"),
                FieldDef("expires_on", "Expires on", "date"),
            ),
        ),
        # --- Phase 15: probation end and performance review deadlines --------------------
        TriggerDef(
            "employee.probation_ending",
            "Probation ending",
            "An employee on probation reaches the end of the company's probation period within 14 days "
            "(date of joining + the probation months set in company settings; raised once per employee and date).",
            "core.employee_directory",
            (_DEPT, _LOC, _TYPE, FieldDef("probation_end_date", "Probation ends on", "date")),
        ),
        TriggerDef(
            "performance.review_due",
            "Performance review due",
            "A self or manager review of an active cycle is due within 3 days and not yet submitted "
            "(raised once per review, stage and due date).",
            "performance.performance_reviews",
            (
                _DEPT,
                FieldDef("stage", "Review stage", "enum", values=("self_review", "manager_review")),
                FieldDef("due_on", "Due on", "date"),
            ),
        ),
        # --- Phase 11: recruitment, projects and schedules ---------------------------------
        TriggerDef(
            "recruitment.stage_changed",
            "Candidate moved to a stage",
            "An application moved to another pipeline stage (e.g. shortlisted). Carries no candidate details.",
            "recruitment.candidate_management",
            (
                FieldDef("department_id", "Requisition department", "ref", "department"),
                FieldDef("stage_key", "Stage key", "string"),
                FieldDef("stage_kind", "Stage kind", "enum", values=("active", "hired", "rejected", "withdrawn")),
            ),
            about_employee=False,
        ),
        TriggerDef(
            "recruitment.feedback_submitted",
            "Interview feedback submitted",
            "An interviewer submitted feedback. Carries the recommendation only, never ratings or notes.",
            "recruitment.candidate_management",
            (
                FieldDef("department_id", "Requisition department", "ref", "department"),
                FieldDef(
                    "recommendation",
                    "Recommendation",
                    "enum",
                    values=("strong_yes", "yes", "undecided", "no", "strong_no"),
                ),
            ),
            about_employee=False,
        ),
        TriggerDef(
            "recruitment.offer_accepted",
            "Offer accepted",
            "A recruiter recorded that the candidate accepted an offer (the application is hired).",
            "recruitment.candidate_management",
            (FieldDef("department_id", "Requisition department", "ref", "department"),),
            about_employee=False,
        ),
        TriggerDef(
            "project.member_added",
            "Employee assigned to a project",
            "A person with an employee record was added to a project.",
            "projects.project_management",
            (
                _DEPT,
                _LOC,
                FieldDef("project_role", "Project role", "enum", values=("owner", "manager", "member", "viewer")),
            ),
        ),
        TriggerDef(
            "project.completed",
            "Project completed",
            "A project's status changed to completed.",
            "projects.project_management",
            (FieldDef("department_id", "Project department", "ref", "department"),),
            about_employee=False,
        ),
        TriggerDef(
            "schedule.weekly",
            "Every week",
            "Runs once a week, on Monday (company time zone).",
            None,
            (),
            about_employee=False,
        ),
        TriggerDef(
            "schedule.monthly",
            "Every month",
            "Runs once a month, on the 1st (company time zone).",
            None,
            (),
            about_employee=False,
        ),
        TriggerDef(
            "workflow.started",
            "Started by another workflow",
            "Another workflow's “start workflow” step chose this workflow.",
            None,
            (_DEPT, _LOC, _TYPE),
        ),
    )
}

# Recipient/assignee choices for actions and approvals.
RECIPIENT_KINDS = ("employee", "manager", "role", "user")
APPROVER_KINDS = ("manager", "role", "user")

ACTIONS: dict[str, dict[str, Any]] = {
    "notify": {
        "label": "Send a notification",
        "description": "In-app notification (and an e-mail copy if the person turned e-mail on for it).",
    },
    "email": {
        "label": "Send an e-mail",
        "description": "Queued through the configured mail provider; the subject never contains details.",
    },
    "create_task": {
        "label": "Create a checklist task",
        "description": "Adds a task to the employee's open onboarding or offboarding checklist.",
    },
    "approval": {
        "label": "Ask for approval",
        "description": "Pauses the workflow until the chosen approver approves or rejects. Rejection stops it.",
    },
    "wait": {"label": "Wait", "description": "Pauses for a number of days (e.g. before a reminder)."},
    "audit": {"label": "Record an audit entry", "description": "Writes a note to the company audit trail."},
    "start_workflow": {
        "label": "Start another workflow",
        "description": "Starts an active workflow whose trigger is “Started by another workflow” (depth-limited).",
    },
    "branch": {
        "label": "If / otherwise",
        "description": "Checks conditions on the event; if they do not hold, continues at a later step.",
    },
    "goto": {"label": "Continue at a later step", "description": "Skips ahead (ends an “if” block). Forward only."},
    "webhook": {
        "label": "Call a webhook",
        "description": "POSTs a signed event (IDs only, no personal details) to an https endpoint; retries errors.",
    },
    "sms": {
        "label": "Send an SMS",
        "description": "Short text to recipients' verified mobile numbers through the installation's SMS provider.",
    },
}

MAX_CONDITIONS = 10
MAX_STEPS = 20


def coerce(field_def: FieldDef, value: Any) -> Any:
    """Type-check a condition value (raises ValueError)."""
    if field_def.type == "number":
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError("must be a number")
        return value
    if field_def.type == "date":
        return date.fromisoformat(str(value)).isoformat()
    if field_def.type == "enum":
        if value not in field_def.values:
            raise ValueError("not an allowed value")
        return value
    if not isinstance(value, str) or not value or len(value) > 200:
        raise ValueError("must be text of 1–200 characters")
    return value
