"""growth plan: workflows with an event outbox, custom reports, headcount planning, pre-boarding

Phase 8. Adds the transactional event outbox (domain_events), workflows with immutable versions,
executions, step records and approval tasks; custom report definitions; headcount scenarios,
planned positions, position fills, expected departures and scenario versions; pre-boarding
records, tasks and portal invitations. Onboarding templates gain the "preboarding" kind and
approval records accept headcount scenarios.

Marks the existing workflow-automation feature implemented, registers the Growth features (granted
to every plan version that grants workflow automation, i.e. Growth and Enterprise) and adds the
Phase 8 permissions.

Revision ID: 0010
Revises: 0009
Create Date: 2026-10-28 10:00:00
"""

import runpy
import uuid
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rbac_sync import sync_catalogue

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen at this revision.
CATALOGUE = {
    "permissions": {
        "employees:read:all": "View every employee in the company",
        "employees:read:team": "View employees in the user's reporting line",
        "employees:read:self": "View the user's own employee record",
        "employees:create": "Create employees",
        "employees:update": "Update employee records, including department, location and manager",
        "employees:update:self": "Update own contact details",
        "employees:delete": "Archive employees",
        "employees:read:compensation": "View salary (CTC) of employees",
        "employees:update:compensation": "Change salary (CTC) of employees",
        "employees:export": "Export the employee directory (fields the user may see)",
        "documents:read": "View and download employee documents (non-sensitive categories)",
        "documents:read:sensitive": "View and download sensitive documents, e.g. identity papers",
        "documents:upload": "Upload documents for employees",
        "documents:upload:self": "Upload documents to one's own employee record",
        "documents:manage": "Rename, review, archive documents and manage document categories",
        "onboarding:read": "View onboarding checklists",
        "onboarding:manage": "Start, change and complete onboarding checklists",
        "offboarding:read": "View offboarding checklists (without exit reasons)",
        "offboarding:manage": "Start, change and finalise offboarding, including exit reasons",
        "announcements:manage": "Write, publish and archive company announcements",
        "reports:read": "View HR reports",
        "reports:export": "Export HR reports as CSV",
        "attendance:punch": "Clock in and out, view own attendance and request corrections",
        "attendance:read:all": "View attendance of every employee",
        "attendance:read:team": "View attendance of the user's reporting line",
        "attendance:correct": "Approve or reject attendance corrections of employees the user can see",
        "attendance:manage": "Change attendance policies and recalculate attendance",
        "shifts:manage": "Manage shifts, shift assignments, work calendars and holidays",
        "leave:request": "Request leave and view own balances",
        "leave:read:all": "View leave requests and balances of every employee",
        "leave:approve": "Approve or reject leave of employees the user can see",
        "leave:manage": "Manage leave types and policies and adjust balances",
        "overtime:request": "Claim overtime",
        "overtime:approve": "Approve or reject overtime of employees the user can see",
        "payroll:read": "View payroll runs, salary configurations and payroll reports",
        "payroll:configure": "Change payroll settings, pay components and salary configurations",
        "payroll:process": "Create, calculate and submit payroll runs and record adjustments and payments",
        "payroll:approve": "Approve payroll runs (never one the user processed)",
        "payslips:read:self": "View and download own payslips",
        "payslips:read:all": "View and download every employee's payslips",
        "expenses:submit": "Submit expense claims with receipts",
        "expenses:approve": "Approve or reject expense claims of employees the user can see",
        "expenses:read:all": "View every employee's expense claims",
        "expenses:reimburse": "Record reimbursement of approved expense claims",
        "expenses:manage": "Manage expense categories and limits",
        "profile:correction:request": "Ask HR to correct official fields of one's employee record",
        "profile:correction:review": "Approve or reject profile correction requests (applies the change)",
        "polls:vote": "Answer company polls one is in the audience of",
        "polls:manage": "Create, publish, close, archive and delete polls and see all results",
        "recognition:create": "Recognise colleagues and report inappropriate posts",
        "recognition:moderate": "Hide, restore and remove recognition posts and manage categories",
        "esignature:send": "Send employee documents for e-signature and follow their status",
        "esignature:configure": "Configure the company's e-signature provider",
        "travel:request": "Submit and withdraw own travel requests",
        "travel:approve": "Approve or reject travel requests of employees the user can see",
        "travel:read:all": "View every travel request and approved travel budgets",
        "travel:manage": "Mark approved trips completed",
        "assets:read:self": "View company assets assigned to oneself",
        "assets:read": "View all company assets, assignments and history",
        "assets:manage": "Create assets, assign, transfer, return and retire them",
        "analytics:read": "View company-wide people analytics (aggregated)",
        "timeline:read:self": "View one's own employee timeline",
        "timeline:read": "View the timeline of employees the user can see",
        "surveys:respond": "Answer surveys one is invited to",
        "surveys:manage": "Create, open, close and archive surveys and see aggregated results",
        "surveys:responses:read": "Read individual answers of identifiable (non-anonymous) surveys",
        "reminders:manage": "Configure automatic reminder rules",
        "attendance:verification:manage": "Configure selfie and location checks, work-location geofences and exemptions",
        "attendance:verification:review": "View attendance selfies and precise locations and review them",
        "security:manage": "Configure single sign-on and mobile OTP sign-in",
        "workflows:manage": "Create, publish, pause and retry workflows and see their runs",
        "reports:build": "Build custom reports from the fields one may see",
        "reports:share": "Share custom reports with company roles",
        "headcount:read": "View headcount plans and the planning dashboard",
        "headcount:manage": "Create and edit headcount scenarios and submit them for approval",
        "headcount:approve": "Approve or reject headcount scenarios (never one the user submitted)",
        "headcount:budget": "See and edit budgets of planned positions",
        "preboarding:read": "View pre-boarding records (without HR notes unless managing)",
        "preboarding:manage": "Create pre-boarding records, invite candidates and complete joining",
        "org:read": "View the company profile and organisation structure",
        "org:departments:manage": "Create, change and deactivate departments and designations",
        "org:locations:manage": "Create, change and deactivate locations",
        "org:teams:manage": "Create, change and deactivate teams and their members",
        "org:settings:manage": "Change the company profile, logo and settings",
        "users:read": "View company users and invitations",
        "users:invite": "Invite users and run bulk imports",
        "users:update": "Change users' roles",
        "users:deactivate": "Deactivate, reactivate and unlock users",
        "roles:read": "View roles and their permissions",
        "roles:manage": "Create, change and deactivate custom roles",
        "audit:read": "View the company audit trail",
        "dashboard:org": "View company-wide workforce analytics",
        "dashboard:team": "View team analytics",
        "billing:read": "View the company's subscription, usage and invoices",
        "billing:manage": "Change, pay for or cancel the company's subscription",
        "platform:tenants:read": "View registered companies and platform statistics",
        "platform:tenants:manage": "Activate or deactivate companies",
        "platform:audit:read": "View platform-level audit events",
        "platform:plans:manage": "Create, publish and archive plans and their features",
        "platform:subscriptions:manage": "Change, cancel, suspend and override company subscriptions",
        "platform:billing:read": "View subscriptions, invoices, payments and revenue",
    },
    "roles": {
        "company_admin": (
            "Company Admin",
            [
                "analytics:read",
                "announcements:manage",
                "assets:manage",
                "assets:read",
                "assets:read:self",
                "attendance:correct",
                "attendance:manage",
                "attendance:punch",
                "attendance:read:all",
                "attendance:read:team",
                "attendance:verification:manage",
                "attendance:verification:review",
                "audit:read",
                "billing:manage",
                "billing:read",
                "dashboard:org",
                "dashboard:team",
                "documents:manage",
                "documents:read",
                "documents:read:sensitive",
                "documents:upload",
                "documents:upload:self",
                "employees:create",
                "employees:delete",
                "employees:export",
                "employees:read:all",
                "employees:read:compensation",
                "employees:read:self",
                "employees:read:team",
                "employees:update",
                "employees:update:compensation",
                "employees:update:self",
                "esignature:configure",
                "esignature:send",
                "expenses:approve",
                "expenses:manage",
                "expenses:read:all",
                "expenses:reimburse",
                "expenses:submit",
                "headcount:approve",
                "headcount:budget",
                "headcount:manage",
                "headcount:read",
                "leave:approve",
                "leave:manage",
                "leave:read:all",
                "leave:request",
                "offboarding:manage",
                "offboarding:read",
                "onboarding:manage",
                "onboarding:read",
                "org:departments:manage",
                "org:locations:manage",
                "org:read",
                "org:settings:manage",
                "org:teams:manage",
                "overtime:approve",
                "overtime:request",
                "payroll:approve",
                "payroll:configure",
                "payroll:process",
                "payroll:read",
                "payslips:read:all",
                "payslips:read:self",
                "polls:manage",
                "polls:vote",
                "preboarding:manage",
                "preboarding:read",
                "profile:correction:request",
                "profile:correction:review",
                "recognition:create",
                "recognition:moderate",
                "reminders:manage",
                "reports:build",
                "reports:export",
                "reports:read",
                "reports:share",
                "roles:manage",
                "roles:read",
                "security:manage",
                "shifts:manage",
                "surveys:manage",
                "surveys:respond",
                "surveys:responses:read",
                "timeline:read",
                "timeline:read:self",
                "travel:approve",
                "travel:manage",
                "travel:read:all",
                "travel:request",
                "users:deactivate",
                "users:invite",
                "users:read",
                "users:update",
                "workflows:manage",
            ],
        ),
        "hr_admin": (
            "HR Admin",
            [
                "analytics:read",
                "announcements:manage",
                "assets:manage",
                "assets:read",
                "assets:read:self",
                "attendance:correct",
                "attendance:manage",
                "attendance:punch",
                "attendance:read:all",
                "attendance:read:team",
                "attendance:verification:manage",
                "attendance:verification:review",
                "audit:read",
                "dashboard:org",
                "dashboard:team",
                "documents:manage",
                "documents:read",
                "documents:read:sensitive",
                "documents:upload",
                "documents:upload:self",
                "employees:create",
                "employees:delete",
                "employees:export",
                "employees:read:all",
                "employees:read:compensation",
                "employees:read:self",
                "employees:read:team",
                "employees:update",
                "employees:update:compensation",
                "employees:update:self",
                "esignature:send",
                "expenses:approve",
                "expenses:submit",
                "headcount:manage",
                "headcount:read",
                "leave:approve",
                "leave:manage",
                "leave:read:all",
                "leave:request",
                "offboarding:manage",
                "offboarding:read",
                "onboarding:manage",
                "onboarding:read",
                "org:departments:manage",
                "org:locations:manage",
                "org:read",
                "org:teams:manage",
                "overtime:approve",
                "overtime:request",
                "payslips:read:self",
                "polls:manage",
                "polls:vote",
                "preboarding:manage",
                "preboarding:read",
                "profile:correction:request",
                "profile:correction:review",
                "recognition:create",
                "recognition:moderate",
                "reminders:manage",
                "reports:build",
                "reports:export",
                "reports:read",
                "reports:share",
                "roles:read",
                "shifts:manage",
                "surveys:manage",
                "surveys:respond",
                "timeline:read",
                "timeline:read:self",
                "travel:approve",
                "travel:manage",
                "travel:read:all",
                "travel:request",
                "users:deactivate",
                "users:invite",
                "users:read",
                "users:update",
                "workflows:manage",
            ],
        ),
        "hr_executive": (
            "HR Executive",
            [
                "assets:manage",
                "assets:read",
                "assets:read:self",
                "attendance:correct",
                "attendance:punch",
                "attendance:read:all",
                "attendance:read:team",
                "dashboard:org",
                "documents:read",
                "documents:upload",
                "documents:upload:self",
                "employees:create",
                "employees:export",
                "employees:read:all",
                "employees:read:self",
                "employees:update",
                "employees:update:self",
                "expenses:submit",
                "leave:approve",
                "leave:read:all",
                "leave:request",
                "offboarding:read",
                "onboarding:manage",
                "onboarding:read",
                "org:read",
                "overtime:request",
                "payslips:read:self",
                "polls:vote",
                "preboarding:read",
                "profile:correction:request",
                "profile:correction:review",
                "recognition:create",
                "reports:build",
                "reports:read",
                "surveys:respond",
                "timeline:read",
                "timeline:read:self",
                "travel:approve",
                "travel:read:all",
                "travel:request",
            ],
        ),
        "manager": (
            "Manager",
            [
                "assets:read:self",
                "attendance:correct",
                "attendance:punch",
                "attendance:read:team",
                "dashboard:team",
                "documents:upload:self",
                "employees:read:self",
                "employees:read:team",
                "employees:update:self",
                "expenses:approve",
                "expenses:submit",
                "leave:approve",
                "leave:request",
                "org:read",
                "overtime:approve",
                "overtime:request",
                "payslips:read:self",
                "polls:vote",
                "profile:correction:request",
                "recognition:create",
                "surveys:respond",
                "timeline:read",
                "timeline:read:self",
                "travel:approve",
                "travel:request",
            ],
        ),
        "payroll_admin": (
            "Payroll Admin",
            [
                "assets:read:self",
                "attendance:punch",
                "attendance:read:all",
                "dashboard:org",
                "documents:upload:self",
                "employees:read:all",
                "employees:read:compensation",
                "employees:read:self",
                "employees:update:self",
                "expenses:submit",
                "leave:read:all",
                "leave:request",
                "org:read",
                "overtime:request",
                "payroll:configure",
                "payroll:process",
                "payroll:read",
                "payslips:read:all",
                "payslips:read:self",
                "polls:vote",
                "profile:correction:request",
                "recognition:create",
                "reports:read",
                "surveys:respond",
                "timeline:read:self",
                "travel:request",
            ],
        ),
        "finance": (
            "Finance / Accounts",
            [
                "assets:read:self",
                "attendance:punch",
                "billing:read",
                "documents:upload:self",
                "employees:read:self",
                "employees:update:self",
                "expenses:approve",
                "expenses:manage",
                "expenses:read:all",
                "expenses:reimburse",
                "expenses:submit",
                "headcount:approve",
                "headcount:budget",
                "headcount:read",
                "leave:request",
                "org:read",
                "overtime:request",
                "payroll:approve",
                "payroll:read",
                "payslips:read:all",
                "payslips:read:self",
                "polls:vote",
                "profile:correction:request",
                "recognition:create",
                "surveys:respond",
                "timeline:read:self",
                "travel:read:all",
                "travel:request",
            ],
        ),
        "employee": (
            "Employee",
            [
                "assets:read:self",
                "attendance:punch",
                "documents:upload:self",
                "employees:read:self",
                "employees:update:self",
                "expenses:submit",
                "leave:request",
                "org:read",
                "overtime:request",
                "payslips:read:self",
                "polls:vote",
                "profile:correction:request",
                "recognition:create",
                "surveys:respond",
                "timeline:read:self",
                "travel:request",
            ],
        ),
        "platform_owner": (
            "Platform Owner",
            [
                "platform:audit:read",
                "platform:billing:read",
                "platform:plans:manage",
                "platform:subscriptions:manage",
                "platform:tenants:manage",
                "platform:tenants:read",
            ],
        ),
    },
    "scopes": {
        "company_admin": "tenant",
        "hr_admin": "tenant",
        "hr_executive": "tenant",
        "manager": "tenant",
        "payroll_admin": "tenant",
        "finance": "tenant",
        "employee": "tenant",
        "platform_owner": "platform",
    },
    "modules": {
        "employees:read:all": "employees",
        "employees:read:team": "employees",
        "employees:read:self": "employees",
        "employees:create": "employees",
        "employees:update": "employees",
        "employees:update:self": "employees",
        "employees:delete": "employees",
        "employees:read:compensation": "employees",
        "employees:update:compensation": "employees",
        "employees:export": "employees",
        "documents:read": "documents",
        "documents:read:sensitive": "documents",
        "documents:upload": "documents",
        "documents:upload:self": "documents",
        "documents:manage": "documents",
        "onboarding:read": "onboarding",
        "onboarding:manage": "onboarding",
        "offboarding:read": "offboarding",
        "offboarding:manage": "offboarding",
        "announcements:manage": "announcements",
        "reports:read": "reports",
        "reports:export": "reports",
        "attendance:punch": "attendance",
        "attendance:read:all": "attendance",
        "attendance:read:team": "attendance",
        "attendance:correct": "attendance",
        "attendance:manage": "attendance",
        "shifts:manage": "shifts",
        "leave:request": "leave",
        "leave:read:all": "leave",
        "leave:approve": "leave",
        "leave:manage": "leave",
        "overtime:request": "overtime",
        "overtime:approve": "overtime",
        "payroll:read": "payroll",
        "payroll:configure": "payroll",
        "payroll:process": "payroll",
        "payroll:approve": "payroll",
        "payslips:read:self": "payslips",
        "payslips:read:all": "payslips",
        "expenses:submit": "expenses",
        "expenses:approve": "expenses",
        "expenses:read:all": "expenses",
        "expenses:reimburse": "expenses",
        "expenses:manage": "expenses",
        "profile:correction:request": "profile",
        "profile:correction:review": "profile",
        "polls:vote": "polls",
        "polls:manage": "polls",
        "recognition:create": "recognition",
        "recognition:moderate": "recognition",
        "esignature:send": "esignature",
        "esignature:configure": "esignature",
        "travel:request": "travel",
        "travel:approve": "travel",
        "travel:read:all": "travel",
        "travel:manage": "travel",
        "assets:read:self": "assets",
        "assets:read": "assets",
        "assets:manage": "assets",
        "analytics:read": "analytics",
        "timeline:read:self": "timeline",
        "timeline:read": "timeline",
        "surveys:respond": "surveys",
        "surveys:manage": "surveys",
        "surveys:responses:read": "surveys",
        "reminders:manage": "reminders",
        "attendance:verification:manage": "attendance",
        "attendance:verification:review": "attendance",
        "security:manage": "security",
        "workflows:manage": "workflows",
        "reports:build": "reports",
        "reports:share": "reports",
        "headcount:read": "headcount",
        "headcount:manage": "headcount",
        "headcount:approve": "headcount",
        "headcount:budget": "headcount",
        "preboarding:read": "preboarding",
        "preboarding:manage": "preboarding",
        "org:read": "org",
        "org:departments:manage": "org",
        "org:locations:manage": "org",
        "org:teams:manage": "org",
        "org:settings:manage": "org",
        "users:read": "users",
        "users:invite": "users",
        "users:update": "users",
        "users:deactivate": "users",
        "roles:read": "roles",
        "roles:manage": "roles",
        "audit:read": "audit",
        "dashboard:org": "dashboard",
        "dashboard:team": "dashboard",
        "billing:read": "billing",
        "billing:manage": "billing",
        "platform:tenants:read": "platform",
        "platform:tenants:manage": "platform",
        "platform:audit:read": "platform",
        "platform:plans:manage": "platform",
        "platform:subscriptions:manage": "platform",
        "platform:billing:read": "platform",
    },
    "role_descriptions": {
        "company_admin": "Account owner: every company permission, including billing, roles and salaries.",
        "hr_admin": "People and organisation administration, users and invitations, salaries.",
        "hr_executive": "Day-to-day employee records without salaries.",
        "manager": "Their reporting line only, including leave, attendance, overtime and expense approvals.",
        "payroll_admin": "Payroll configuration and processing, salaries, attendance and leave (read).",
        "finance": "Payroll approval, expense reimbursement and read-only billing.",
        "employee": "Own record, attendance, leave, overtime, payslips and expenses.",
        "platform_owner": "ConnectHiveCRM platform administration. No access to company employee data.",
    },
}

PREVIOUS_CATALOGUE = runpy.run_path(str(Path(__file__).with_name("20261027_0009_strength_plan.py")))["CATALOGUE"]

NEW = [
    (
        "growth.custom_report_builder",
        "Custom report builder",
        "growth",
        "Reports built from a permission-aware field catalog, with charts, sharing and exports",
    ),
    (
        "growth.headcount_planning",
        "Headcount planning",
        "growth",
        "Planning scenarios, positions, forecasts and approvals",
    ),
    (
        "growth.advanced_preboarding",
        "Pre-boarding",
        "growth",
        "Pre-boarding checklists, candidate portal invitations and joining transition",
    ),
]

WORKFLOWS = (
    "workflows.workflow_automation",
    "Event-driven workflows with conditions, safe actions and approval steps",
    "Configurable approval workflows",
)


def _catalogue_up(conn: sa.Connection) -> None:
    sync_catalogue(conn, **CATALOGUE)
    features = sa.table(
        "features",
        sa.column("id"),
        sa.column("key"),
        sa.column("name"),
        sa.column("category"),
        sa.column("description"),
        sa.column("status"),
        sa.column("implemented"),
    )
    for key, name, category, description in NEW:
        conn.execute(
            features.insert().values(
                id=uuid.uuid4(),
                key=key,
                name=name,
                category=category,
                description=description,
                status="active",
                implemented=True,
            )
        )
    conn.execute(
        features.update().where(features.c.key == WORKFLOWS[0]).values(implemented=True, description=WORKFLOWS[1])
    )
    conn.execute(
        sa.text(
            "INSERT INTO plan_features (plan_version_id, feature_id) "
            "SELECT pf.plan_version_id, f.id FROM plan_features pf "
            "JOIN features base ON base.id = pf.feature_id AND base.key = 'workflows.workflow_automation' "
            "CROSS JOIN features f WHERE f.key = ANY(:keys) "
            "ON CONFLICT DO NOTHING"
        ),
        {"keys": [k for k, _, _, _ in NEW]},
    )
    op.drop_constraint(op.f("ck_onboarding_templates_kind"), "onboarding_templates", type_="check")
    op.create_check_constraint("kind", "onboarding_templates", "kind IN ('onboarding', 'offboarding', 'preboarding')")
    op.drop_constraint(op.f("ck_approval_records_subject_type"), "approval_records", type_="check")
    op.create_check_constraint(
        "subject_type",
        "approval_records",
        "subject_type IN ('attendance_correction', 'leave_request', 'overtime_request', "
        "'expense_claim', 'payroll_run', 'travel_request', 'headcount_scenario')",
    )


def _catalogue_down(conn: sa.Connection) -> None:
    conn.execute(sa.text("DELETE FROM approval_records WHERE subject_type = 'headcount_scenario'"))
    op.drop_constraint(op.f("ck_approval_records_subject_type"), "approval_records", type_="check")
    op.create_check_constraint(
        "subject_type",
        "approval_records",
        "subject_type IN ('attendance_correction', 'leave_request', 'overtime_request', "
        "'expense_claim', 'payroll_run', 'travel_request')",
    )
    conn.execute(sa.text("DELETE FROM onboarding_templates WHERE kind = 'preboarding'"))
    op.drop_constraint(op.f("ck_onboarding_templates_kind"), "onboarding_templates", type_="check")
    op.create_check_constraint("kind", "onboarding_templates", "kind IN ('onboarding', 'offboarding')")
    keys = [k for k, _, _, _ in NEW]
    conn.execute(
        sa.text("DELETE FROM plan_features WHERE feature_id IN (SELECT id FROM features WHERE key = ANY(:k))"),
        {"k": keys},
    )
    conn.execute(sa.text("DELETE FROM features WHERE key = ANY(:k)"), {"k": keys})
    conn.execute(
        sa.text("UPDATE features SET implemented = false, description = :d WHERE key = :k"),
        {"k": WORKFLOWS[0], "d": WORKFLOWS[2]},
    )
    sync_catalogue(conn, **PREVIOUS_CATALOGUE)
    keep = list(PREVIOUS_CATALOGUE["permissions"])
    conn.execute(
        sa.text(
            "DELETE FROM role_permissions "
            "WHERE permission_id IN (SELECT id FROM permissions WHERE NOT (code = ANY(:k)))"
        ),
        {"k": keep},
    )
    conn.execute(sa.text("DELETE FROM permissions WHERE NOT (code = ANY(:k))"), {"k": keep})


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table(
        "custom_reports",
        sa.Column("owner_user_id", sa.Uuid(), nullable=True),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("source", sa.String(length=40), nullable=False),
        sa.Column("definition", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("chart", sa.String(length=20), server_default="table", nullable=False),
        sa.Column("visibility", sa.String(length=20), server_default="private", nullable=False),
        sa.Column("shared_role_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("visibility IN ('private', 'shared')", name=op.f("ck_custom_reports_visibility")),
        sa.ForeignKeyConstraint(
            ["owner_user_id"], ["users.id"], name=op.f("fk_custom_reports_owner_user_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_custom_reports_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_custom_reports")),
    )
    op.create_index("ix_custom_reports_owner", "custom_reports", ["tenant_id", "owner_user_id"], unique=False)
    op.create_index(op.f("ix_custom_reports_tenant_id"), "custom_reports", ["tenant_id"], unique=False)
    op.create_table(
        "headcount_scenarios",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=True),
        sa.Column("assumptions", sa.Text(), nullable=True),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("department_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("location_ids", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="draft", nullable=False),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("baseline_headcount", sa.Integer(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("submitted_by", sa.Uuid(), nullable=True),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_comment", sa.String(length=1000), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'submitted', 'approved', 'rejected', 'archived')",
            name=op.f("ck_headcount_scenarios_status"),
        ),
        sa.CheckConstraint("period_end >= period_start", name=op.f("ck_headcount_scenarios_period")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_headcount_scenarios_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_headcount_scenarios_decided_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by"], ["users.id"], name=op.f("fk_headcount_scenarios_submitted_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_headcount_scenarios_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_headcount_scenarios")),
    )
    op.create_index(
        "ix_headcount_scenarios_tenant", "headcount_scenarios", ["tenant_id", "status", "period_start"], unique=False
    )
    op.create_index(op.f("ix_headcount_scenarios_tenant_id"), "headcount_scenarios", ["tenant_id"], unique=False)
    op.create_table(
        "workflows",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=1000), nullable=True),
        sa.Column("trigger", sa.String(length=60), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="draft", nullable=False),
        sa.Column("draft", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("draft_changed", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("current_version_id", sa.Uuid(), nullable=True),
        sa.Column("last_validated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_validation", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('draft', 'active', 'paused', 'archived')", name=op.f("ck_workflows_status")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_workflows_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_workflows_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_workflows_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflows")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_workflows_tenant_id_name")),
    )
    op.create_index(op.f("ix_workflows_tenant_id"), "workflows", ["tenant_id"], unique=False)
    op.create_index("ix_workflows_trigger", "workflows", ["tenant_id", "trigger", "status"], unique=False)
    op.create_table(
        "headcount_expected_departures",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("scenario_id", sa.Uuid(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("department_id", sa.Uuid(), nullable=True),
        sa.Column("departures", sa.Integer(), nullable=False),
        sa.CheckConstraint("departures BETWEEN 0 AND 100000", name=op.f("ck_headcount_expected_departures_count")),
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["departments.id"],
            name=op.f("fk_headcount_expected_departures_department_id_departments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["headcount_scenarios.id"],
            name=op.f("fk_headcount_expected_departures_scenario_id_headcount_scenarios"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_headcount_expected_departures_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_headcount_expected_departures")),
        sa.UniqueConstraint(
            "scenario_id",
            "month",
            "department_id",
            name=op.f("uq_headcount_expected_departures_scenario_id_month_department_id"),
        ),
    )
    op.create_table(
        "headcount_scenario_versions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("scenario_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("event", sa.String(length=20), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("comment", sa.String(length=1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_headcount_scenario_versions_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["headcount_scenarios.id"],
            name=op.f("fk_headcount_scenario_versions_scenario_id_headcount_scenarios"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_headcount_scenario_versions_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_headcount_scenario_versions")),
    )
    op.create_index(
        "ix_headcount_scenario_versions", "headcount_scenario_versions", ["scenario_id", "id"], unique=False
    )
    op.create_table(
        "workflow_versions",
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(length=60), nullable=False),
        sa.Column("definition", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("published_by", sa.Uuid(), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["published_by"], ["users.id"], name=op.f("fk_workflow_versions_published_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_workflow_versions_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflows.id"],
            name=op.f("fk_workflow_versions_workflow_id_workflows"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_versions")),
        sa.UniqueConstraint("workflow_id", "version", name=op.f("uq_workflow_versions_workflow_id_version")),
    )
    op.create_foreign_key(
        op.f("fk_workflows_current_version_id_workflow_versions"),
        "workflows",
        "workflow_versions",
        ["current_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(op.f("ix_workflow_versions_tenant_id"), "workflow_versions", ["tenant_id"], unique=False)
    op.create_table(
        "domain_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("event_type", sa.String(length=60), nullable=False),
        sa.Column("subject_type", sa.String(length=40), nullable=False),
        sa.Column("subject_id", sa.String(length=64), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("dedupe_key", sa.String(length=160), nullable=True),
        sa.Column("target_workflow_id", sa.Uuid(), nullable=True),
        sa.Column("depth", sa.Integer(), server_default="0", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("status IN ('pending', 'processed')", name=op.f("ck_domain_events_status")),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], name=op.f("fk_domain_events_actor_user_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"], ["employees.id"], name=op.f("fk_domain_events_employee_id_employees"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_domain_events_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_domain_events")),
    )
    op.create_index(
        "ix_domain_events_pending",
        "domain_events",
        ["id"],
        unique=False,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_index(
        "ix_domain_events_tenant", "domain_events", ["tenant_id", "event_type", "occurred_at"], unique=False
    )
    op.create_index(
        "uq_domain_events_dedupe",
        "domain_events",
        ["tenant_id", "dedupe_key"],
        unique=True,
        postgresql_where=sa.text("dedupe_key IS NOT NULL"),
    )
    op.create_table(
        "planned_positions",
        sa.Column("scenario_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=120), nullable=False),
        sa.Column("department_id", sa.Uuid(), nullable=True),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("designation_id", sa.Uuid(), nullable=True),
        sa.Column("employment_type", sa.String(length=20), nullable=False),
        sa.Column("planned_count", sa.Integer(), nullable=False),
        sa.Column("target_start_date", sa.Date(), nullable=False),
        sa.Column("budget_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("budget_currency", sa.String(length=3), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="planned", nullable=False),
        sa.Column("notes", sa.String(length=1000), nullable=True),
        sa.Column("manager_employee_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('planned', 'on_hold', 'cancelled')", name=op.f("ck_planned_positions_status")),
        sa.CheckConstraint("budget_amount IS NULL OR budget_amount >= 0", name=op.f("ck_planned_positions_budget")),
        sa.CheckConstraint("planned_count BETWEEN 1 AND 1000", name=op.f("ck_planned_positions_count")),
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["departments.id"],
            name=op.f("fk_planned_positions_department_id_departments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["designation_id"],
            ["designations.id"],
            name=op.f("fk_planned_positions_designation_id_designations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["location_id"],
            ["locations.id"],
            name=op.f("fk_planned_positions_location_id_locations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["manager_employee_id"],
            ["employees.id"],
            name=op.f("fk_planned_positions_manager_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["headcount_scenarios.id"],
            name=op.f("fk_planned_positions_scenario_id_headcount_scenarios"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_planned_positions_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_planned_positions")),
    )
    op.create_index(
        "ix_planned_positions_scenario", "planned_positions", ["scenario_id", "target_start_date"], unique=False
    )
    op.create_index(op.f("ix_planned_positions_tenant_id"), "planned_positions", ["tenant_id"], unique=False)
    op.create_table(
        "position_fills",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("scenario_id", sa.Uuid(), nullable=False),
        sa.Column("position_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("filled_by", sa.Uuid(), nullable=True),
        sa.Column("filled_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["employee_id"], ["employees.id"], name=op.f("fk_position_fills_employee_id_employees"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["filled_by"], ["users.id"], name=op.f("fk_position_fills_filled_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["position_id"],
            ["planned_positions.id"],
            name=op.f("fk_position_fills_position_id_planned_positions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["scenario_id"],
            ["headcount_scenarios.id"],
            name=op.f("fk_position_fills_scenario_id_headcount_scenarios"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_position_fills_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_position_fills")),
        sa.UniqueConstraint("scenario_id", "employee_id", name=op.f("uq_position_fills_scenario_id_employee_id")),
    )
    op.create_table(
        "preboarding_records",
        sa.Column("first_name", sa.String(length=100), nullable=False),
        sa.Column("last_name", sa.String(length=100), nullable=False),
        sa.Column("personal_email", sa.String(length=255), nullable=False),
        sa.Column("phone", sa.String(length=30), nullable=True),
        sa.Column("department_id", sa.Uuid(), nullable=True),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("designation_id", sa.Uuid(), nullable=True),
        sa.Column("employment_type", sa.String(length=20), nullable=False),
        sa.Column("planned_joining_date", sa.Date(), nullable=False),
        sa.Column("hr_owner_user_id", sa.Uuid(), nullable=True),
        sa.Column("manager_employee_id", sa.Uuid(), nullable=True),
        sa.Column("position_id", sa.Uuid(), nullable=True),
        sa.Column("template_version_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="draft", nullable=False),
        sa.Column("joining_instructions", sa.Text(), nullable=True),
        sa.Column("internal_notes", sa.Text(), nullable=True),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("joined_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'invited', 'in_progress', 'ready', 'joined', 'withdrawn')",
            name=op.f("ck_preboarding_records_status"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_preboarding_records_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["departments.id"],
            name=op.f("fk_preboarding_records_department_id_departments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["designation_id"],
            ["designations.id"],
            name=op.f("fk_preboarding_records_designation_id_designations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_preboarding_records_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["hr_owner_user_id"],
            ["users.id"],
            name=op.f("fk_preboarding_records_hr_owner_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["location_id"],
            ["locations.id"],
            name=op.f("fk_preboarding_records_location_id_locations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["manager_employee_id"],
            ["employees.id"],
            name=op.f("fk_preboarding_records_manager_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["position_id"],
            ["planned_positions.id"],
            name=op.f("fk_preboarding_records_position_id_planned_positions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["template_version_id"],
            ["onboarding_template_versions.id"],
            name=op.f("fk_preboarding_records_template_version_id_onboarding_template_versions"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_preboarding_records_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_preboarding_records")),
        sa.UniqueConstraint("employee_id", name=op.f("uq_preboarding_records_employee_id")),
    )
    op.create_index(
        "ix_preboarding_records_tenant",
        "preboarding_records",
        ["tenant_id", "status", "planned_joining_date"],
        unique=False,
    )
    op.create_index(op.f("ix_preboarding_records_tenant_id"), "preboarding_records", ["tenant_id"], unique=False)
    op.create_index(
        "uq_preboarding_records_open_email",
        "preboarding_records",
        ["tenant_id", sa.literal_column("lower(personal_email)")],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('joined', 'withdrawn')"),
    )
    op.create_table(
        "workflow_executions",
        sa.Column("workflow_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("event_id", sa.BigInteger(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="queued", nullable=False),
        sa.Column("current_step", sa.Integer(), server_default="0", nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("error_summary", sa.String(length=500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'waiting_approval', 'waiting_until', 'succeeded', 'stopped', 'failed')",
            name=op.f("ck_workflow_executions_status"),
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_workflow_executions_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["event_id"],
            ["domain_events.id"],
            name=op.f("fk_workflow_executions_event_id_domain_events"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_workflow_executions_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["workflow_versions.id"],
            name=op.f("fk_workflow_executions_version_id_workflow_versions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workflow_id"],
            ["workflows.id"],
            name=op.f("fk_workflow_executions_workflow_id_workflows"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_executions")),
        sa.UniqueConstraint("workflow_id", "event_id", name=op.f("uq_workflow_executions_workflow_id_event_id")),
    )
    op.create_index(
        "ix_workflow_executions_due",
        "workflow_executions",
        ["status", "next_attempt_at"],
        unique=False,
        postgresql_where=sa.text("status IN ('queued', 'waiting_until')"),
    )
    op.create_index(op.f("ix_workflow_executions_tenant_id"), "workflow_executions", ["tenant_id"], unique=False)
    op.create_index(
        "ix_workflow_executions_tenant_running",
        "workflow_executions",
        ["tenant_id"],
        unique=False,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_index(
        "ix_workflow_executions_workflow", "workflow_executions", ["workflow_id", "created_at"], unique=False
    )
    op.create_table(
        "preboarding_invitations",
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_preboarding_invitations_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["preboarding_records.id"],
            name=op.f("fk_preboarding_invitations_record_id_preboarding_records"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_preboarding_invitations_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_preboarding_invitations")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_preboarding_invitations_token_hash")),
    )
    op.create_index(
        op.f("ix_preboarding_invitations_tenant_id"), "preboarding_invitations", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_preboarding_invitations_active",
        "preboarding_invitations",
        ["record_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_table(
        "preboarding_tasks",
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("owner", sa.String(length=10), nullable=False),
        sa.Column("kind", sa.String(length=15), nullable=False),
        sa.Column("assignee_user_id", sa.Uuid(), nullable=True),
        sa.Column("document_category_id", sa.Uuid(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("response_text", sa.String(length=2000), nullable=True),
        sa.Column("file_id", sa.Uuid(), nullable=True),
        sa.Column("exception_note", sa.String(length=1000), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_by_user_id", sa.Uuid(), nullable=True),
        sa.Column("completed_by_candidate", sa.Boolean(), nullable=False),
        sa.Column("reminder_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_key", sa.String(length=80), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('task', 'document', 'information')", name=op.f("ck_preboarding_tasks_kind")),
        sa.CheckConstraint("owner IN ('candidate', 'hr')", name=op.f("ck_preboarding_tasks_owner")),
        sa.CheckConstraint(
            "status IN ('pending', 'completed', 'exception', 'cancelled')", name=op.f("ck_preboarding_tasks_status")
        ),
        sa.ForeignKeyConstraint(
            ["assignee_user_id"],
            ["users.id"],
            name=op.f("fk_preboarding_tasks_assignee_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["completed_by_user_id"],
            ["users.id"],
            name=op.f("fk_preboarding_tasks_completed_by_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["document_category_id"],
            ["document_categories.id"],
            name=op.f("fk_preboarding_tasks_document_category_id_document_categories"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["stored_files.id"],
            name=op.f("fk_preboarding_tasks_file_id_stored_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["preboarding_records.id"],
            name=op.f("fk_preboarding_tasks_record_id_preboarding_records"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_preboarding_tasks_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_preboarding_tasks")),
    )
    op.create_index("ix_preboarding_tasks_due", "preboarding_tasks", ["tenant_id", "status", "due_date"], unique=False)
    op.create_index("ix_preboarding_tasks_record", "preboarding_tasks", ["record_id", "position"], unique=False)
    op.create_index(op.f("ix_preboarding_tasks_tenant_id"), "preboarding_tasks", ["tenant_id"], unique=False)
    op.create_index(
        "uq_preboarding_tasks_source",
        "preboarding_tasks",
        ["record_id", "source_key"],
        unique=True,
        postgresql_where=sa.text("source_key IS NOT NULL"),
    )
    op.create_table(
        "workflow_approvals",
        sa.Column("execution_id", sa.Uuid(), nullable=False),
        sa.Column("step_index", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("instructions", sa.String(length=1000), nullable=True),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("approver_kind", sa.String(length=10), nullable=False),
        sa.Column("approver_user_id", sa.Uuid(), nullable=True),
        sa.Column("approver_role_id", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("comment", sa.String(length=1000), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "approver_kind IN ('manager', 'role', 'user')", name=op.f("ck_workflow_approvals_approver_kind")
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'expired')", name=op.f("ck_workflow_approvals_status")
        ),
        sa.ForeignKeyConstraint(
            ["approver_role_id"],
            ["roles.id"],
            name=op.f("fk_workflow_approvals_approver_role_id_roles"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["approver_user_id"],
            ["users.id"],
            name=op.f("fk_workflow_approvals_approver_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_workflow_approvals_decided_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_workflow_approvals_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["workflow_executions.id"],
            name=op.f("fk_workflow_approvals_execution_id_workflow_executions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_workflow_approvals_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_approvals")),
        sa.UniqueConstraint("execution_id", "step_index", name=op.f("uq_workflow_approvals_execution_id_step_index")),
    )
    op.create_index(
        "ix_workflow_approvals_pending", "workflow_approvals", ["tenant_id", "status", "due_at"], unique=False
    )
    op.create_index(op.f("ix_workflow_approvals_tenant_id"), "workflow_approvals", ["tenant_id"], unique=False)
    op.create_table(
        "workflow_execution_steps",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("execution_id", sa.Uuid(), nullable=False),
        sa.Column("step_index", sa.Integer(), nullable=False),
        sa.Column("step_type", sa.String(length=30), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("summary", sa.String(length=300), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('succeeded', 'skipped', 'waiting', 'failed')", name=op.f("ck_workflow_execution_steps_status")
        ),
        sa.ForeignKeyConstraint(
            ["execution_id"],
            ["workflow_executions.id"],
            name=op.f("fk_workflow_execution_steps_execution_id_workflow_executions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_workflow_execution_steps_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_execution_steps")),
        sa.UniqueConstraint(
            "execution_id", "step_index", name=op.f("uq_workflow_execution_steps_execution_id_step_index")
        ),
    )
    # ### end Alembic commands ###
    _catalogue_up(op.get_bind())


def downgrade() -> None:
    _catalogue_down(op.get_bind())
    op.drop_constraint(op.f("fk_workflows_current_version_id_workflow_versions"), "workflows", type_="foreignkey")
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_table("workflow_execution_steps")
    op.drop_index(op.f("ix_workflow_approvals_tenant_id"), table_name="workflow_approvals")
    op.drop_index("ix_workflow_approvals_pending", table_name="workflow_approvals")
    op.drop_table("workflow_approvals")
    op.drop_index(
        "uq_preboarding_tasks_source",
        table_name="preboarding_tasks",
        postgresql_where=sa.text("source_key IS NOT NULL"),
    )
    op.drop_index(op.f("ix_preboarding_tasks_tenant_id"), table_name="preboarding_tasks")
    op.drop_index("ix_preboarding_tasks_record", table_name="preboarding_tasks")
    op.drop_index("ix_preboarding_tasks_due", table_name="preboarding_tasks")
    op.drop_table("preboarding_tasks")
    op.drop_index(
        "uq_preboarding_invitations_active",
        table_name="preboarding_invitations",
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.drop_index(op.f("ix_preboarding_invitations_tenant_id"), table_name="preboarding_invitations")
    op.drop_table("preboarding_invitations")
    op.drop_index("ix_workflow_executions_workflow", table_name="workflow_executions")
    op.drop_index(
        "ix_workflow_executions_tenant_running",
        table_name="workflow_executions",
        postgresql_where=sa.text("status = 'running'"),
    )
    op.drop_index(op.f("ix_workflow_executions_tenant_id"), table_name="workflow_executions")
    op.drop_index(
        "ix_workflow_executions_due",
        table_name="workflow_executions",
        postgresql_where=sa.text("status IN ('queued', 'waiting_until')"),
    )
    op.drop_table("workflow_executions")
    op.drop_index(
        "uq_preboarding_records_open_email",
        table_name="preboarding_records",
        postgresql_where=sa.text("status NOT IN ('joined', 'withdrawn')"),
    )
    op.drop_index(op.f("ix_preboarding_records_tenant_id"), table_name="preboarding_records")
    op.drop_index("ix_preboarding_records_tenant", table_name="preboarding_records")
    op.drop_table("preboarding_records")
    op.drop_table("position_fills")
    op.drop_index(op.f("ix_planned_positions_tenant_id"), table_name="planned_positions")
    op.drop_index("ix_planned_positions_scenario", table_name="planned_positions")
    op.drop_table("planned_positions")
    op.drop_index(
        "uq_domain_events_dedupe", table_name="domain_events", postgresql_where=sa.text("dedupe_key IS NOT NULL")
    )
    op.drop_index("ix_domain_events_tenant", table_name="domain_events")
    op.drop_index(
        "ix_domain_events_pending", table_name="domain_events", postgresql_where=sa.text("status = 'pending'")
    )
    op.drop_table("domain_events")
    op.drop_index(op.f("ix_workflow_versions_tenant_id"), table_name="workflow_versions")
    op.drop_table("workflow_versions")
    op.drop_index("ix_headcount_scenario_versions", table_name="headcount_scenario_versions")
    op.drop_table("headcount_scenario_versions")
    op.drop_table("headcount_expected_departures")
    op.drop_index("ix_workflows_trigger", table_name="workflows")
    op.drop_index(op.f("ix_workflows_tenant_id"), table_name="workflows")
    op.drop_table("workflows")
    op.drop_index(op.f("ix_headcount_scenarios_tenant_id"), table_name="headcount_scenarios")
    op.drop_index("ix_headcount_scenarios_tenant", table_name="headcount_scenarios")
    op.drop_table("headcount_scenarios")
    op.drop_index(op.f("ix_custom_reports_tenant_id"), table_name="custom_reports")
    op.drop_index("ix_custom_reports_owner", table_name="custom_reports")
    op.drop_table("custom_reports")
    # ### end Alembic commands ###
