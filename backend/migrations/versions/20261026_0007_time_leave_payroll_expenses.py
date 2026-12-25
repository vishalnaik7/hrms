"""time, leave, shifts, overtime, payroll and expenses

Phase 5. Adds attendance policies (effective-dated), append-only raw punches, calculated
daily attendance summaries and correction requests; shift templates and assignments, work
calendars, holidays and calendar assignments; leave types, effective-dated leave policies,
leave requests and the leave balance ledger; overtime requests; payroll settings, pay
components, effective-dated salary configurations, pay periods (with the explicit external
statutory declaration), payroll runs (one live run per period), run items with input
snapshots, adjustments, manually recorded payments and payslips; expense categories, claims
and items; and a shared immutable approval history.

Registers the Phase 5 features: attendance, overtime (new) and leave, shifts, payroll and
expenses (catalogue placeholders until now). Tax management stays unimplemented. The new
keys are granted to every plan version that already grants the related module (no-cost
catalogue update). Adds the Phase 5 permissions and role mappings.

Revision ID: 0007
Revises: 0006
Create Date: 2026-10-26 12:00:00
"""

import runpy
import uuid
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rbac_sync import sync_catalogue

revision: str = "0007"
down_revision: str | None = "0006"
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
                "announcements:manage",
                "attendance:correct",
                "attendance:manage",
                "attendance:punch",
                "attendance:read:all",
                "attendance:read:team",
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
                "expenses:approve",
                "expenses:manage",
                "expenses:read:all",
                "expenses:reimburse",
                "expenses:submit",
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
                "reports:export",
                "reports:read",
                "roles:manage",
                "roles:read",
                "shifts:manage",
                "users:deactivate",
                "users:invite",
                "users:read",
                "users:update",
            ],
        ),
        "hr_admin": (
            "HR Admin",
            [
                "announcements:manage",
                "attendance:correct",
                "attendance:manage",
                "attendance:punch",
                "attendance:read:all",
                "attendance:read:team",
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
                "expenses:approve",
                "expenses:submit",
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
                "reports:export",
                "reports:read",
                "roles:read",
                "shifts:manage",
                "users:deactivate",
                "users:invite",
                "users:read",
                "users:update",
            ],
        ),
        "hr_executive": (
            "HR Executive",
            [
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
                "reports:read",
            ],
        ),
        "manager": (
            "Manager",
            [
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
            ],
        ),
        "payroll_admin": (
            "Payroll Admin",
            [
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
                "reports:read",
            ],
        ),
        "finance": (
            "Finance / Accounts",
            [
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
                "leave:request",
                "org:read",
                "overtime:request",
                "payroll:approve",
                "payroll:read",
                "payslips:read:all",
                "payslips:read:self",
            ],
        ),
        "employee": (
            "Employee",
            [
                "attendance:punch",
                "documents:upload:self",
                "employees:read:self",
                "employees:update:self",
                "expenses:submit",
                "leave:request",
                "org:read",
                "overtime:request",
                "payslips:read:self",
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

PREVIOUS_CATALOGUE = runpy.run_path(str(Path(__file__).with_name("20261025_0006_foundation_hr_modules.py")))[
    "CATALOGUE"
]

IMPLEMENTED = [
    ("attendance.leave_management", "Leave management", "Leave types, policies, balances, requests and approvals"),
    (
        "attendance.shift_management",
        "Shifts and calendars",
        "Shift templates, assignments, work calendars and holidays",
    ),
    (
        "payroll.payroll_processing",
        "Payroll processing",
        "Pay components, salaries, payroll runs, approvals and payslips",
    ),
    (
        "expenses.expense_management",
        "Expense management",
        "Expense claims, receipts, approvals and reimbursement records",
    ),
]
# (key, name, description, granted with)
NEW = [
    (
        "attendance.time_tracking",
        "Attendance",
        "Clock in/out, daily attendance, policies and corrections",
        "core.onboarding",
    ),
    ("attendance.overtime", "Overtime", "Overtime eligibility, claims and approvals", "attendance.shift_management"),
]
PREVIOUS_DESCRIPTIONS = {
    "attendance.leave_management": ("Leave management", "Leave policies, balances, approvals"),
    "attendance.shift_management": ("Shift management", "Shifts, rosters and overtime"),
    "payroll.payroll_processing": ("Payroll processing", "Payroll runs and payslips"),
    "expenses.expense_management": ("Expense management", "Claims, approvals, reimbursement"),
}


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
    for key, name, description in IMPLEMENTED:
        conn.execute(
            features.update().where(features.c.key == key).values(name=name, description=description, implemented=True)
        )
    for key, name, description, granted_with in NEW:
        conn.execute(
            features.insert().values(
                id=uuid.uuid4(),
                key=key,
                name=name,
                category="attendance",
                description=description,
                status="active",
                implemented=True,
            )
        )
        conn.execute(
            sa.text(
                "INSERT INTO plan_features (plan_version_id, feature_id) "
                "SELECT pf.plan_version_id, f.id FROM plan_features pf "
                "JOIN features base ON base.id = pf.feature_id AND base.key = :base "
                "CROSS JOIN features f WHERE f.key = :key "
                "ON CONFLICT DO NOTHING"
            ),
            {"base": granted_with, "key": key},
        )


def _catalogue_down(conn: sa.Connection) -> None:
    new_keys = [k for k, _, _, _ in NEW]
    conn.execute(
        sa.text("DELETE FROM plan_features WHERE feature_id IN (SELECT id FROM features WHERE key = ANY(:k))"),
        {"k": new_keys},
    )
    conn.execute(sa.text("DELETE FROM features WHERE key = ANY(:k)"), {"k": new_keys})
    for key, (name, description) in PREVIOUS_DESCRIPTIONS.items():
        conn.execute(
            sa.text("UPDATE features SET implemented = false, name = :n, description = :d WHERE key = :k"),
            {"k": key, "n": name, "d": description},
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
        "approval_records",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("subject_type", sa.String(length=40), nullable=False),
        sa.Column("subject_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=40), nullable=False),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("comment", sa.Text(), nullable=True),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "subject_type IN ('attendance_correction', 'leave_request', 'overtime_request', 'expense_claim', 'payroll_run')",  # noqa: E501
            name=op.f("ck_approval_records_subject_type"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], name=op.f("fk_approval_records_actor_user_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_approval_records_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_approval_records")),
    )
    op.create_index(
        "ix_approval_records_subject",
        "approval_records",
        ["tenant_id", "subject_type", "subject_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "attendance_policies",
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("default_shift_start", sa.Time(), nullable=False),
        sa.Column("default_shift_end", sa.Time(), nullable=False),
        sa.Column("default_break_minutes", sa.Integer(), nullable=False),
        sa.Column("grace_minutes", sa.Integer(), nullable=False),
        sa.Column("early_departure_grace_minutes", sa.Integer(), nullable=False),
        sa.Column("half_day_minutes", sa.Integer(), nullable=False),
        sa.Column("full_day_minutes", sa.Integer(), nullable=False),
        sa.Column("auto_break_minutes", sa.Integer(), nullable=False),
        sa.Column("overtime_enabled", sa.Boolean(), nullable=False),
        sa.Column("overtime_threshold_minutes", sa.Integer(), nullable=False),
        sa.Column("overtime_daily_cap_minutes", sa.Integer(), nullable=False),
        sa.Column("overtime_on_days_off", sa.Boolean(), nullable=False),
        sa.Column("overtime_rate_multiplier", sa.Numeric(precision=4, scale=2), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("grace_minutes BETWEEN 0 AND 240", name=op.f("ck_attendance_policies_grace")),
        sa.CheckConstraint(
            "half_day_minutes > 0 AND full_day_minutes >= half_day_minutes",
            name=op.f("ck_attendance_policies_day_thresholds"),
        ),
        sa.CheckConstraint("overtime_rate_multiplier >= 1", name=op.f("ck_attendance_policies_overtime_rate")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_attendance_policies_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_attendance_policies_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attendance_policies")),
        sa.UniqueConstraint(
            "tenant_id", "effective_from", name=op.f("uq_attendance_policies_tenant_id_effective_from")
        ),
    )
    op.create_index(op.f("ix_attendance_policies_tenant_id"), "attendance_policies", ["tenant_id"], unique=False)
    op.create_table(
        "expense_categories",
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("max_amount", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("receipt_required_above", sa.Numeric(precision=14, scale=2), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_expense_categories_status")),
        sa.CheckConstraint("max_amount IS NULL OR max_amount > 0", name=op.f("ck_expense_categories_max_amount")),
        sa.CheckConstraint(
            "receipt_required_above IS NULL OR receipt_required_above >= 0",
            name=op.f("ck_expense_categories_receipt_threshold"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_expense_categories_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_expense_categories")),
        sa.UniqueConstraint("tenant_id", "code", name=op.f("uq_expense_categories_tenant_id_code")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_expense_categories_tenant_id_name")),
    )
    op.create_index(op.f("ix_expense_categories_tenant_id"), "expense_categories", ["tenant_id"], unique=False)
    op.create_table(
        "leave_types",
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("is_paid", sa.Boolean(), nullable=False),
        sa.Column("allow_half_day", sa.Boolean(), nullable=False),
        sa.Column("color", sa.String(length=7), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_leave_types_status")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_leave_types_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_leave_types")),
        sa.UniqueConstraint("tenant_id", "code", name=op.f("uq_leave_types_tenant_id_code")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_leave_types_tenant_id_name")),
    )
    op.create_index(op.f("ix_leave_types_tenant_id"), "leave_types", ["tenant_id"], unique=False)
    op.create_table(
        "pay_components",
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("calculation", sa.String(length=20), nullable=False),
        sa.Column("default_percent", sa.Numeric(precision=7, scale=4), nullable=True),
        sa.Column("prorated", sa.Boolean(), nullable=False),
        sa.Column("is_basic", sa.Boolean(), nullable=False),
        sa.Column("is_statutory", sa.Boolean(), nullable=False),
        sa.Column("taxable", sa.Boolean(), nullable=False),
        sa.Column("display_order", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "calculation IN ('fixed', 'percent_of_basic', 'percent_of_gross')",
            name=op.f("ck_pay_components_calculation"),
        ),
        sa.CheckConstraint("kind IN ('earning', 'deduction')", name=op.f("ck_pay_components_kind")),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_pay_components_status")),
        sa.CheckConstraint(
            "default_percent IS NULL OR (default_percent >= 0 AND default_percent <= 100)",
            name=op.f("ck_pay_components_percent"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_pay_components_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pay_components")),
        sa.UniqueConstraint("tenant_id", "code", name=op.f("uq_pay_components_tenant_id_code")),
    )
    op.create_index(op.f("ix_pay_components_tenant_id"), "pay_components", ["tenant_id"], unique=False)
    op.create_table(
        "payroll_periods",
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("pay_date", sa.Date(), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("statutory_external", sa.Boolean(), nullable=False),
        sa.Column("statutory_declared_by", sa.Uuid(), nullable=True),
        sa.Column("statutory_declared_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("statutory_note", sa.String(length=1000), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('open', 'closed')", name=op.f("ck_payroll_periods_status")),
        sa.CheckConstraint("end_date >= start_date", name=op.f("ck_payroll_periods_dates")),
        sa.ForeignKeyConstraint(
            ["statutory_declared_by"],
            ["users.id"],
            name=op.f("fk_payroll_periods_statutory_declared_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_payroll_periods_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payroll_periods")),
        sa.UniqueConstraint("tenant_id", "start_date", name=op.f("uq_payroll_periods_tenant_id_start_date")),
    )
    op.create_index(op.f("ix_payroll_periods_tenant_id"), "payroll_periods", ["tenant_id"], unique=False)
    op.create_table(
        "payroll_settings",
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("pay_frequency", sa.String(length=10), nullable=False),
        sa.Column("pay_day", sa.Integer(), nullable=False),
        sa.Column("proration_basis", sa.String(length=20), nullable=False),
        sa.Column("fixed_days", sa.Integer(), nullable=True),
        sa.Column("rounding", sa.String(length=10), nullable=False),
        sa.Column("deduct_unpaid_absence", sa.Boolean(), nullable=False),
        sa.Column("pay_overtime", sa.Boolean(), nullable=False),
        sa.Column("standard_monthly_hours", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("pay_frequency IN ('monthly')", name=op.f("ck_payroll_settings_frequency")),
        sa.CheckConstraint(
            "proration_basis IN ('calendar_days', 'working_days', 'fixed_days')",
            name=op.f("ck_payroll_settings_proration"),
        ),
        sa.CheckConstraint("rounding IN ('half_up', 'half_even')", name=op.f("ck_payroll_settings_rounding")),
        sa.CheckConstraint(
            "fixed_days IS NULL OR fixed_days BETWEEN 1 AND 31", name=op.f("ck_payroll_settings_fixed_days")
        ),
        sa.CheckConstraint("pay_day BETWEEN 1 AND 31", name=op.f("ck_payroll_settings_pay_day")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_payroll_settings_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_payroll_settings_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payroll_settings")),
        sa.UniqueConstraint("tenant_id", name=op.f("uq_payroll_settings_tenant_id")),
    )
    op.create_index(op.f("ix_payroll_settings_tenant_id"), "payroll_settings", ["tenant_id"], unique=False)
    op.create_table(
        "shift_templates",
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("start_time", sa.Time(), nullable=False),
        sa.Column("end_time", sa.Time(), nullable=False),
        sa.Column("break_minutes", sa.Integer(), nullable=False),
        sa.Column("days_of_week", postgresql.ARRAY(sa.SmallInteger()), server_default="{}", nullable=False),
        sa.Column("grace_minutes", sa.Integer(), nullable=True),
        sa.Column("color", sa.String(length=7), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_shift_templates_status")),
        sa.CheckConstraint("break_minutes >= 0", name=op.f("ck_shift_templates_break")),
        sa.CheckConstraint("start_time <> end_time", name=op.f("ck_shift_templates_non_zero")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_shift_templates_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shift_templates")),
        sa.UniqueConstraint("tenant_id", "code", name=op.f("uq_shift_templates_tenant_id_code")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_shift_templates_tenant_id_name")),
    )
    op.create_index(op.f("ix_shift_templates_tenant_id"), "shift_templates", ["tenant_id"], unique=False)
    op.create_table(
        "work_calendars",
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("work_week", postgresql.ARRAY(sa.SmallInteger()), nullable=False),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_work_calendars_status")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_work_calendars_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_work_calendars")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_work_calendars_tenant_id_name")),
    )
    op.create_index(op.f("ix_work_calendars_tenant_id"), "work_calendars", ["tenant_id"], unique=False)
    op.create_index(
        "uq_work_calendars_default",
        "work_calendars",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("is_default"),
    )
    op.create_table(
        "company_holidays",
        sa.Column("calendar_id", sa.Uuid(), nullable=False),
        sa.Column("holiday_date", sa.Date(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["calendar_id"],
            ["work_calendars.id"],
            name=op.f("fk_company_holidays_calendar_id_work_calendars"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_company_holidays_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_company_holidays")),
        sa.UniqueConstraint("calendar_id", "holiday_date", name=op.f("uq_company_holidays_calendar_id_holiday_date")),
    )
    op.create_index("ix_company_holidays_date", "company_holidays", ["tenant_id", "holiday_date"], unique=False)
    op.create_index(op.f("ix_company_holidays_tenant_id"), "company_holidays", ["tenant_id"], unique=False)
    op.create_table(
        "leave_policies",
        sa.Column("leave_type_id", sa.Uuid(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("annual_entitlement", sa.Numeric(precision=5, scale=1), nullable=False),
        sa.Column("accrual_frequency", sa.String(length=10), nullable=False),
        sa.Column("carry_forward_max", sa.Numeric(precision=5, scale=1), nullable=False),
        sa.Column("carry_forward_expiry_months", sa.Integer(), nullable=True),
        sa.Column("max_consecutive_days", sa.Numeric(precision=5, scale=1), nullable=True),
        sa.Column("min_notice_days", sa.Integer(), nullable=False),
        sa.Column("allow_negative_balance", sa.Boolean(), nullable=False),
        sa.Column("employment_types", postgresql.ARRAY(sa.String(length=20)), server_default="{}", nullable=False),
        sa.Column("available_during_probation", sa.Boolean(), nullable=False),
        sa.Column("count_non_working_days", sa.Boolean(), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "accrual_frequency IN ('annual', 'monthly', 'none')", name=op.f("ck_leave_policies_accrual")
        ),
        sa.CheckConstraint("annual_entitlement >= 0", name=op.f("ck_leave_policies_entitlement")),
        sa.CheckConstraint("carry_forward_max >= 0", name=op.f("ck_leave_policies_carry_forward")),
        sa.CheckConstraint(
            "max_consecutive_days IS NULL OR max_consecutive_days > 0", name=op.f("ck_leave_policies_consecutive")
        ),
        sa.CheckConstraint("min_notice_days >= 0", name=op.f("ck_leave_policies_notice")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_leave_policies_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["leave_type_id"],
            ["leave_types.id"],
            name=op.f("fk_leave_policies_leave_type_id_leave_types"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_leave_policies_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_leave_policies")),
        sa.UniqueConstraint(
            "leave_type_id", "effective_from", name=op.f("uq_leave_policies_leave_type_id_effective_from")
        ),
    )
    op.create_index(op.f("ix_leave_policies_tenant_id"), "leave_policies", ["tenant_id"], unique=False)
    op.create_table(
        "payroll_runs",
        sa.Column("period_id", sa.Uuid(), nullable=False),
        sa.Column("inputs_fingerprint", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("calc_version", sa.String(length=20), nullable=False),
        sa.Column("employee_count", sa.Integer(), nullable=False),
        sa.Column("processed_count", sa.Integer(), nullable=False),
        sa.Column("error_count", sa.Integer(), nullable=False),
        sa.Column("warning_count", sa.Integer(), nullable=False),
        sa.Column("total_gross", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column("total_deductions", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column("total_net", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column("statutory_mode", sa.String(length=20), nullable=True),
        sa.Column("failure_reason", sa.String(length=1000), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("processed_by", sa.Uuid(), nullable=True),
        sa.Column("processing_started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("submitted_by", sa.Uuid(), nullable=True),
        sa.Column("approved_by", sa.Uuid(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'processing', 'needs_review', 'pending_approval', 'approved', 'payment_processing', 'paid', 'failed', 'cancelled')",  # noqa: E501
            name=op.f("ck_payroll_runs_status"),
        ),
        sa.ForeignKeyConstraint(
            ["approved_by"], ["users.id"], name=op.f("fk_payroll_runs_approved_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_payroll_runs_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["period_id"],
            ["payroll_periods.id"],
            name=op.f("fk_payroll_runs_period_id_payroll_periods"),
        ),
        sa.ForeignKeyConstraint(
            ["processed_by"], ["users.id"], name=op.f("fk_payroll_runs_processed_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["submitted_by"], ["users.id"], name=op.f("fk_payroll_runs_submitted_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_payroll_runs_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payroll_runs")),
    )
    op.create_index(op.f("ix_payroll_runs_tenant_id"), "payroll_runs", ["tenant_id"], unique=False)
    op.create_index("ix_payroll_runs_tenant_status", "payroll_runs", ["tenant_id", "status"], unique=False)
    op.create_index(
        "uq_payroll_runs_live",
        "payroll_runs",
        ["period_id"],
        unique=True,
        postgresql_where=sa.text("status NOT IN ('cancelled', 'failed')"),
    )
    op.create_table(
        "attendance_corrections",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("requested_in", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requested_out", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reason", sa.String(length=1000), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("original", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_comment", sa.String(length=1000), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'cancelled')", name=op.f("ck_attendance_corrections_status")
        ),
        sa.CheckConstraint(
            "requested_in IS NOT NULL OR requested_out IS NOT NULL",
            name=op.f("ck_attendance_corrections_something_requested"),
        ),
        sa.CheckConstraint(
            "requested_out IS NULL OR requested_in IS NULL OR requested_out > requested_in",
            name=op.f("ck_attendance_corrections_order"),
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_attendance_corrections_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["users.id"],
            name=op.f("fk_attendance_corrections_requested_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["users.id"], name=op.f("fk_attendance_corrections_reviewed_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_attendance_corrections_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attendance_corrections")),
    )
    op.create_index(
        "ix_attendance_corrections_status",
        "attendance_corrections",
        ["tenant_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(op.f("ix_attendance_corrections_tenant_id"), "attendance_corrections", ["tenant_id"], unique=False)
    op.create_index(
        "uq_attendance_corrections_pending",
        "attendance_corrections",
        ["employee_id", "work_date"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_table(
        "calendar_assignments",
        sa.Column("calendar_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(employee_id IS NULL) <> (location_id IS NULL)", name=op.f("ck_calendar_assignments_one_target")
        ),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from", name=op.f("ck_calendar_assignments_dates")
        ),
        sa.ForeignKeyConstraint(
            ["calendar_id"],
            ["work_calendars.id"],
            name=op.f("fk_calendar_assignments_calendar_id_work_calendars"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_calendar_assignments_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_calendar_assignments_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["location_id"],
            ["locations.id"],
            name=op.f("fk_calendar_assignments_location_id_locations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_calendar_assignments_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_calendar_assignments")),
    )
    op.create_index(
        "ix_calendar_assignments_target",
        "calendar_assignments",
        ["tenant_id", "employee_id", "location_id"],
        unique=False,
    )
    op.create_index(op.f("ix_calendar_assignments_tenant_id"), "calendar_assignments", ["tenant_id"], unique=False)
    op.create_table(
        "expense_claims",
        sa.Column("number", sa.String(length=30), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("total_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_comment", sa.String(length=1000), nullable=True),
        sa.Column("reimburse_via_payroll", sa.Boolean(), nullable=False),
        sa.Column("reimbursement_reference", sa.String(length=120), nullable=True),
        sa.Column("reimbursed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reimbursed_by", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'submitted', 'under_review', 'approved', 'rejected', 'reimbursement_processing', 'reimbursed', 'cancelled')",  # noqa: E501
            name=op.f("ck_expense_claims_status"),
        ),
        sa.CheckConstraint("total_amount >= 0", name=op.f("ck_expense_claims_total")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_expense_claims_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"], ["employees.id"], name=op.f("fk_expense_claims_employee_id_employees"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["reimbursed_by"], ["users.id"], name=op.f("fk_expense_claims_reimbursed_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["users.id"], name=op.f("fk_expense_claims_reviewed_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_expense_claims_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_expense_claims")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_expense_claims_tenant_id_number")),
    )
    op.create_index(
        "ix_expense_claims_employee", "expense_claims", ["tenant_id", "employee_id", "created_at"], unique=False
    )
    op.create_index("ix_expense_claims_status", "expense_claims", ["tenant_id", "status", "submitted_at"], unique=False)
    op.create_index(op.f("ix_expense_claims_tenant_id"), "expense_claims", ["tenant_id"], unique=False)
    op.create_table(
        "leave_requests",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("leave_type_id", sa.Uuid(), nullable=False),
        sa.Column("policy_id", sa.Uuid(), nullable=True),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("start_session", sa.String(length=12), nullable=False),
        sa.Column("end_session", sa.String(length=12), nullable=False),
        sa.Column("days", sa.Numeric(precision=5, scale=1), nullable=False),
        sa.Column("reason", sa.String(length=1000), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_comment", sa.String(length=1000), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "end_session IN ('full', 'first_half', 'second_half')", name=op.f("ck_leave_requests_end_session")
        ),
        sa.CheckConstraint(
            "start_session IN ('full', 'first_half', 'second_half')", name=op.f("ck_leave_requests_start_session")
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'cancelled')", name=op.f("ck_leave_requests_status")
        ),
        sa.CheckConstraint("days > 0", name=op.f("ck_leave_requests_days")),
        sa.CheckConstraint("end_date >= start_date", name=op.f("ck_leave_requests_dates")),
        sa.ForeignKeyConstraint(
            ["employee_id"], ["employees.id"], name=op.f("fk_leave_requests_employee_id_employees"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["leave_type_id"],
            ["leave_types.id"],
            name=op.f("fk_leave_requests_leave_type_id_leave_types"),
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["leave_policies.id"],
            name=op.f("fk_leave_requests_policy_id_leave_policies"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"], ["users.id"], name=op.f("fk_leave_requests_requested_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["users.id"], name=op.f("fk_leave_requests_reviewed_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_leave_requests_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_leave_requests")),
    )
    op.create_index(
        "ix_leave_requests_employee", "leave_requests", ["tenant_id", "employee_id", "start_date"], unique=False
    )
    op.create_index("ix_leave_requests_range", "leave_requests", ["tenant_id", "start_date", "end_date"], unique=False)
    op.create_index("ix_leave_requests_status", "leave_requests", ["tenant_id", "status", "start_date"], unique=False)
    op.create_index(op.f("ix_leave_requests_tenant_id"), "leave_requests", ["tenant_id"], unique=False)
    op.create_table(
        "salary_configurations",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_salary_configurations_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_salary_configurations_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_salary_configurations_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_salary_configurations")),
        sa.UniqueConstraint(
            "employee_id", "effective_from", name=op.f("uq_salary_configurations_employee_id_effective_from")
        ),
    )
    op.create_index(
        "ix_salary_configurations_employee",
        "salary_configurations",
        ["tenant_id", "employee_id", "effective_from"],
        unique=False,
    )
    op.create_index(op.f("ix_salary_configurations_tenant_id"), "salary_configurations", ["tenant_id"], unique=False)
    op.create_table(
        "attendance_punches",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=3), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("correction_request_id", sa.Uuid(), nullable=True),
        sa.Column("voided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("voided_by_correction_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('in', 'out')", name=op.f("ck_attendance_punches_kind")),
        sa.CheckConstraint(
            "source IN ('web', 'mobile', 'api', 'correction', 'admin')", name=op.f("ck_attendance_punches_source")
        ),
        sa.ForeignKeyConstraint(
            ["correction_request_id"],
            ["attendance_corrections.id"],
            name=op.f("fk_attendance_punches_correction_request_id_attendance_corrections"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_attendance_punches_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_attendance_punches_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_attendance_punches_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["voided_by_correction_id"],
            ["attendance_corrections.id"],
            name=op.f("fk_attendance_punches_voided_by_correction_id_attendance_corrections"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attendance_punches")),
    )
    op.create_index("ix_attendance_punches_date", "attendance_punches", ["tenant_id", "work_date"], unique=False)
    op.create_index(
        "ix_attendance_punches_employee_date",
        "attendance_punches",
        ["tenant_id", "employee_id", "work_date"],
        unique=False,
    )
    op.create_table(
        "daily_attendance_summaries",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("shift_template_id", sa.Uuid(), nullable=True),
        sa.Column("policy_id", sa.Uuid(), nullable=True),
        sa.Column("is_working_day", sa.Boolean(), nullable=False),
        sa.Column("scheduled_start", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scheduled_end", sa.DateTime(timezone=True), nullable=True),
        sa.Column("scheduled_minutes", sa.Integer(), nullable=False),
        sa.Column("first_in", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_out", sa.DateTime(timezone=True), nullable=True),
        sa.Column("is_open", sa.Boolean(), nullable=False),
        sa.Column("worked_minutes", sa.Integer(), nullable=False),
        sa.Column("break_minutes", sa.Integer(), nullable=False),
        sa.Column("late_minutes", sa.Integer(), nullable=False),
        sa.Column("early_departure_minutes", sa.Integer(), nullable=False),
        sa.Column("overtime_eligible_minutes", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("leave_request_id", sa.Uuid(), nullable=True),
        sa.Column("leave_days", sa.Numeric(precision=3, scale=1), nullable=False),
        sa.Column("has_correction", sa.Boolean(), nullable=False),
        sa.Column("calculated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('present', 'absent', 'late', 'half_day', 'on_leave', 'holiday', 'weekly_off', 'missing_punch', 'pending_correction')",  # noqa: E501
            name=op.f("ck_daily_attendance_summaries_status"),
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_daily_attendance_summaries_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["leave_request_id"],
            ["leave_requests.id"],
            name=op.f("fk_daily_attendance_summaries_leave_request_id_leave_requests"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["attendance_policies.id"],
            name=op.f("fk_daily_attendance_summaries_policy_id_attendance_policies"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["shift_template_id"],
            ["shift_templates.id"],
            name=op.f("fk_daily_attendance_summaries_shift_template_id_shift_templates"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_daily_attendance_summaries_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_daily_attendance_summaries")),
        sa.UniqueConstraint(
            "employee_id", "work_date", name=op.f("uq_daily_attendance_summaries_employee_id_work_date")
        ),
    )
    op.create_index(
        "ix_daily_attendance_date_status",
        "daily_attendance_summaries",
        ["tenant_id", "work_date", "status"],
        unique=False,
    )
    op.create_index(
        "ix_daily_attendance_employee",
        "daily_attendance_summaries",
        ["tenant_id", "employee_id", "work_date"],
        unique=False,
    )
    op.create_index(
        op.f("ix_daily_attendance_summaries_tenant_id"), "daily_attendance_summaries", ["tenant_id"], unique=False
    )
    op.create_table(
        "expense_items",
        sa.Column("claim_id", sa.Uuid(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("expense_date", sa.Date(), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=False),
        sa.Column("merchant", sa.String(length=120), nullable=True),
        sa.Column("amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("receipt_file_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("amount > 0", name=op.f("ck_expense_items_amount")),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["expense_categories.id"],
            name=op.f("fk_expense_items_category_id_expense_categories"),
        ),
        sa.ForeignKeyConstraint(
            ["claim_id"],
            ["expense_claims.id"],
            name=op.f("fk_expense_items_claim_id_expense_claims"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["receipt_file_id"],
            ["stored_files.id"],
            name=op.f("fk_expense_items_receipt_file_id_stored_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_expense_items_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_expense_items")),
    )
    op.create_index(op.f("ix_expense_items_claim_id"), "expense_items", ["claim_id"], unique=False)
    op.create_index(op.f("ix_expense_items_tenant_id"), "expense_items", ["tenant_id"], unique=False)
    op.create_table(
        "leave_balance_transactions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("leave_type_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("days", sa.Numeric(precision=6, scale=1), nullable=False),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("period_key", sa.String(length=20), nullable=True),
        sa.Column("leave_request_id", sa.Uuid(), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "kind IN ('opening', 'accrual', 'consumption', 'adjustment', 'carry_forward', 'expiry', 'reversal')",
            name=op.f("ck_leave_balance_transactions_kind"),
        ),
        sa.CheckConstraint("days <> 0", name=op.f("ck_leave_balance_transactions_non_zero")),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_leave_balance_transactions_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_leave_balance_transactions_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["leave_request_id"],
            ["leave_requests.id"],
            name=op.f("fk_leave_balance_transactions_leave_request_id_leave_requests"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["leave_type_id"],
            ["leave_types.id"],
            name=op.f("fk_leave_balance_transactions_leave_type_id_leave_types"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_leave_balance_transactions_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_leave_balance_transactions")),
    )
    op.create_index(
        "ix_leave_balance_transactions_employee",
        "leave_balance_transactions",
        ["tenant_id", "employee_id", "leave_type_id", "effective_date"],
        unique=False,
    )
    op.create_index(
        "uq_leave_balance_transactions_period",
        "leave_balance_transactions",
        ["employee_id", "leave_type_id", "kind", "period_key"],
        unique=True,
        postgresql_where=sa.text("period_key IS NOT NULL"),
    )
    op.create_table(
        "payroll_run_items",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("salary_configuration_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("period_days", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("payable_days", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("unpaid_days", sa.Numeric(precision=5, scale=2), nullable=False),
        sa.Column("overtime_minutes", sa.Integer(), nullable=False),
        sa.Column("gross", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column("deductions", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column("net", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column("lines", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("messages", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("input_snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("payment_status", sa.String(length=10), nullable=False),
        sa.Column("payment_reference", sa.String(length=120), nullable=True),
        sa.Column("paid_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("calculated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "payment_status IN ('unpaid', 'paid', 'failed')", name=op.f("ck_payroll_run_items_payment_status")
        ),
        sa.CheckConstraint("status IN ('ok', 'warning', 'error')", name=op.f("ck_payroll_run_items_status")),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_payroll_run_items_employee_id_employees"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["payroll_runs.id"], name=op.f("fk_payroll_run_items_run_id_payroll_runs"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["salary_configuration_id"],
            ["salary_configurations.id"],
            name=op.f("fk_payroll_run_items_salary_configuration_id_salary_configurations"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_payroll_run_items_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payroll_run_items")),
        sa.UniqueConstraint("run_id", "employee_id", name=op.f("uq_payroll_run_items_run_id_employee_id")),
    )
    op.create_index("ix_payroll_run_items_employee", "payroll_run_items", ["tenant_id", "employee_id"], unique=False)
    op.create_index(op.f("ix_payroll_run_items_run_id"), "payroll_run_items", ["run_id"], unique=False)
    op.create_index(op.f("ix_payroll_run_items_tenant_id"), "payroll_run_items", ["tenant_id"], unique=False)
    op.create_table(
        "salary_component_lines",
        sa.Column("salary_configuration_id", sa.Uuid(), nullable=False),
        sa.Column("component_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=16, scale=2), nullable=True),
        sa.Column("percent", sa.Numeric(precision=7, scale=4), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("amount IS NOT NULL OR percent IS NOT NULL", name=op.f("ck_salary_component_lines_value")),
        sa.CheckConstraint("amount IS NULL OR amount >= 0", name=op.f("ck_salary_component_lines_amount")),
        sa.CheckConstraint(
            "percent IS NULL OR (percent >= 0 AND percent <= 100)", name=op.f("ck_salary_component_lines_percent")
        ),
        sa.ForeignKeyConstraint(
            ["component_id"],
            ["pay_components.id"],
            name=op.f("fk_salary_component_lines_component_id_pay_components"),
        ),
        sa.ForeignKeyConstraint(
            ["salary_configuration_id"],
            ["salary_configurations.id"],
            name=op.f("fk_salary_component_lines_salary_configuration_id_salary_configurations"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_salary_component_lines_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_salary_component_lines")),
        sa.UniqueConstraint(
            "salary_configuration_id",
            "component_id",
            name=op.f("uq_salary_component_lines_salary_configuration_id_component_id"),
        ),
    )
    op.create_index(
        op.f("ix_salary_component_lines_salary_configuration_id"),
        "salary_component_lines",
        ["salary_configuration_id"],
        unique=False,
    )
    op.create_index(op.f("ix_salary_component_lines_tenant_id"), "salary_component_lines", ["tenant_id"], unique=False)
    op.create_table(
        "shift_assignments",
        sa.Column("shift_template_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("team_id", sa.Uuid(), nullable=True),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("(employee_id IS NULL) <> (team_id IS NULL)", name=op.f("ck_shift_assignments_one_target")),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from", name=op.f("ck_shift_assignments_dates")
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_shift_assignments_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_shift_assignments_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["shift_template_id"],
            ["shift_templates.id"],
            name=op.f("fk_shift_assignments_shift_template_id_shift_templates"),
        ),
        sa.ForeignKeyConstraint(
            ["team_id"], ["teams.id"], name=op.f("fk_shift_assignments_team_id_teams"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_shift_assignments_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_shift_assignments")),
    )
    op.create_index(
        "ix_shift_assignments_employee",
        "shift_assignments",
        ["tenant_id", "employee_id", "effective_from"],
        unique=False,
    )
    op.create_index(
        "ix_shift_assignments_team", "shift_assignments", ["tenant_id", "team_id", "effective_from"], unique=False
    )
    op.create_index(op.f("ix_shift_assignments_tenant_id"), "shift_assignments", ["tenant_id"], unique=False)
    op.create_table(
        "overtime_requests",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("work_date", sa.Date(), nullable=False),
        sa.Column("attendance_id", sa.Uuid(), nullable=True),
        sa.Column("claimed_minutes", sa.Integer(), nullable=False),
        sa.Column("eligible_minutes", sa.Integer(), nullable=False),
        sa.Column("approved_minutes", sa.Integer(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.String(length=1000), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_comment", sa.String(length=1000), nullable=True),
        sa.Column("supersedes_id", sa.Uuid(), nullable=True),
        sa.Column("payroll_run_id", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'cancelled', 'superseded')",
            name=op.f("ck_overtime_requests_status"),
        ),
        sa.CheckConstraint(
            "approved_minutes IS NULL OR approved_minutes BETWEEN 0 AND claimed_minutes",
            name=op.f("ck_overtime_requests_approved"),
        ),
        sa.CheckConstraint("claimed_minutes > 0", name=op.f("ck_overtime_requests_claimed")),
        sa.ForeignKeyConstraint(
            ["attendance_id"],
            ["daily_attendance_summaries.id"],
            name=op.f("fk_overtime_requests_attendance_id_daily_attendance_summaries"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_overtime_requests_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["payroll_run_id"],
            ["payroll_runs.id"],
            name=op.f("fk_overtime_requests_payroll_run_id_payroll_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"], ["users.id"], name=op.f("fk_overtime_requests_requested_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["users.id"], name=op.f("fk_overtime_requests_reviewed_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["supersedes_id"],
            ["overtime_requests.id"],
            name=op.f("fk_overtime_requests_supersedes_id_overtime_requests"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_overtime_requests_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_overtime_requests")),
    )
    op.create_index(
        "ix_overtime_requests_status", "overtime_requests", ["tenant_id", "status", "work_date"], unique=False
    )
    op.create_index(op.f("ix_overtime_requests_tenant_id"), "overtime_requests", ["tenant_id"], unique=False)
    op.create_index(
        "uq_overtime_requests_active",
        "overtime_requests",
        ["employee_id", "work_date"],
        unique=True,
        postgresql_where=sa.text("status IN ('pending', 'approved')"),
    )
    op.create_table(
        "payroll_adjustments",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("period_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("label", sa.String(length=100), nullable=False),
        sa.Column("amount", sa.Numeric(precision=16, scale=2), nullable=False),
        sa.Column("reason", sa.String(length=1000), nullable=False),
        sa.Column("status", sa.String(length=10), nullable=False),
        sa.Column("related_run_item_id", sa.Uuid(), nullable=True),
        sa.Column("expense_claim_id", sa.Uuid(), nullable=True),
        sa.Column("applied_run_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('earning', 'deduction')", name=op.f("ck_payroll_adjustments_kind")),
        sa.CheckConstraint(
            "source IN ('manual', 'correction', 'reversal', 'expense')", name=op.f("ck_payroll_adjustments_source")
        ),
        sa.CheckConstraint("status IN ('pending', 'applied', 'cancelled')", name=op.f("ck_payroll_adjustments_status")),
        sa.CheckConstraint("amount > 0", name=op.f("ck_payroll_adjustments_amount")),
        sa.ForeignKeyConstraint(
            ["applied_run_id"],
            ["payroll_runs.id"],
            name=op.f("fk_payroll_adjustments_applied_run_id_payroll_runs"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_payroll_adjustments_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_payroll_adjustments_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["expense_claim_id"],
            ["expense_claims.id"],
            name=op.f("fk_payroll_adjustments_expense_claim_id_expense_claims"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["period_id"],
            ["payroll_periods.id"],
            name=op.f("fk_payroll_adjustments_period_id_payroll_periods"),
        ),
        sa.ForeignKeyConstraint(
            ["related_run_item_id"],
            ["payroll_run_items.id"],
            name=op.f("fk_payroll_adjustments_related_run_item_id_payroll_run_items"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_payroll_adjustments_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payroll_adjustments")),
    )
    op.create_index(
        "ix_payroll_adjustments_period", "payroll_adjustments", ["tenant_id", "period_id", "status"], unique=False
    )
    op.create_index(op.f("ix_payroll_adjustments_tenant_id"), "payroll_adjustments", ["tenant_id"], unique=False)
    op.create_index(
        "uq_payroll_adjustments_expense",
        "payroll_adjustments",
        ["expense_claim_id"],
        unique=True,
        postgresql_where=sa.text("expense_claim_id IS NOT NULL AND status <> 'cancelled'"),
    )
    op.create_table(
        "payroll_payments",
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("run_item_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=12), nullable=False),
        sa.Column("method", sa.String(length=20), nullable=False),
        sa.Column("reference", sa.String(length=120), nullable=True),
        sa.Column("note", sa.String(length=500), nullable=True),
        sa.Column("recorded_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("status IN ('processing', 'paid', 'failed')", name=op.f("ck_payroll_payments_status")),
        sa.ForeignKeyConstraint(
            ["recorded_by"], ["users.id"], name=op.f("fk_payroll_payments_recorded_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["payroll_runs.id"], name=op.f("fk_payroll_payments_run_id_payroll_runs"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["run_item_id"],
            ["payroll_run_items.id"],
            name=op.f("fk_payroll_payments_run_item_id_payroll_run_items"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_payroll_payments_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payroll_payments")),
    )
    op.create_index("ix_payroll_payments_run", "payroll_payments", ["tenant_id", "run_id", "created_at"], unique=False)
    op.create_index(op.f("ix_payroll_payments_tenant_id"), "payroll_payments", ["tenant_id"], unique=False)
    op.create_table(
        "payslips",
        sa.Column("run_item_id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("period_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("number", sa.String(length=40), nullable=False),
        sa.Column("content", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("statutory_note", sa.Text(), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["employee_id"], ["employees.id"], name=op.f("fk_payslips_employee_id_employees")
        ),
        sa.ForeignKeyConstraint(
            ["period_id"],
            ["payroll_periods.id"],
            name=op.f("fk_payslips_period_id_payroll_periods"),
        ),
        sa.ForeignKeyConstraint(
            ["run_id"], ["payroll_runs.id"], name=op.f("fk_payslips_run_id_payroll_runs")
        ),
        sa.ForeignKeyConstraint(
            ["run_item_id"],
            ["payroll_run_items.id"],
            name=op.f("fk_payslips_run_item_id_payroll_run_items"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_payslips_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_payslips")),
        sa.UniqueConstraint("run_item_id", name=op.f("uq_payslips_run_item_id")),
        sa.UniqueConstraint("tenant_id", "number", name=op.f("uq_payslips_tenant_id_number")),
    )
    op.create_index("ix_payslips_employee", "payslips", ["tenant_id", "employee_id", "issued_at"], unique=False)
    op.create_index(op.f("ix_payslips_tenant_id"), "payslips", ["tenant_id"], unique=False)
    # ### end Alembic commands ###
    _catalogue_up(op.get_bind())


def downgrade() -> None:
    _catalogue_down(op.get_bind())
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index(op.f("ix_payslips_tenant_id"), table_name="payslips")
    op.drop_index("ix_payslips_employee", table_name="payslips")
    op.drop_table("payslips")
    op.drop_index(op.f("ix_payroll_payments_tenant_id"), table_name="payroll_payments")
    op.drop_index("ix_payroll_payments_run", table_name="payroll_payments")
    op.drop_table("payroll_payments")
    op.drop_index(
        "uq_payroll_adjustments_expense",
        table_name="payroll_adjustments",
        postgresql_where=sa.text("expense_claim_id IS NOT NULL AND status <> 'cancelled'"),
    )
    op.drop_index(op.f("ix_payroll_adjustments_tenant_id"), table_name="payroll_adjustments")
    op.drop_index("ix_payroll_adjustments_period", table_name="payroll_adjustments")
    op.drop_table("payroll_adjustments")
    op.drop_index(
        "uq_overtime_requests_active",
        table_name="overtime_requests",
        postgresql_where=sa.text("status IN ('pending', 'approved')"),
    )
    op.drop_index(op.f("ix_overtime_requests_tenant_id"), table_name="overtime_requests")
    op.drop_index("ix_overtime_requests_status", table_name="overtime_requests")
    op.drop_table("overtime_requests")
    op.drop_index(op.f("ix_shift_assignments_tenant_id"), table_name="shift_assignments")
    op.drop_index("ix_shift_assignments_team", table_name="shift_assignments")
    op.drop_index("ix_shift_assignments_employee", table_name="shift_assignments")
    op.drop_table("shift_assignments")
    op.drop_index(op.f("ix_salary_component_lines_tenant_id"), table_name="salary_component_lines")
    op.drop_index(op.f("ix_salary_component_lines_salary_configuration_id"), table_name="salary_component_lines")
    op.drop_table("salary_component_lines")
    op.drop_index(op.f("ix_payroll_run_items_tenant_id"), table_name="payroll_run_items")
    op.drop_index(op.f("ix_payroll_run_items_run_id"), table_name="payroll_run_items")
    op.drop_index("ix_payroll_run_items_employee", table_name="payroll_run_items")
    op.drop_table("payroll_run_items")
    op.drop_index(
        "uq_leave_balance_transactions_period",
        table_name="leave_balance_transactions",
        postgresql_where=sa.text("period_key IS NOT NULL"),
    )
    op.drop_index("ix_leave_balance_transactions_employee", table_name="leave_balance_transactions")
    op.drop_table("leave_balance_transactions")
    op.drop_index(op.f("ix_expense_items_tenant_id"), table_name="expense_items")
    op.drop_index(op.f("ix_expense_items_claim_id"), table_name="expense_items")
    op.drop_table("expense_items")
    op.drop_index(op.f("ix_daily_attendance_summaries_tenant_id"), table_name="daily_attendance_summaries")
    op.drop_index("ix_daily_attendance_employee", table_name="daily_attendance_summaries")
    op.drop_index("ix_daily_attendance_date_status", table_name="daily_attendance_summaries")
    op.drop_table("daily_attendance_summaries")
    op.drop_index("ix_attendance_punches_employee_date", table_name="attendance_punches")
    op.drop_index("ix_attendance_punches_date", table_name="attendance_punches")
    op.drop_table("attendance_punches")
    op.drop_index(op.f("ix_salary_configurations_tenant_id"), table_name="salary_configurations")
    op.drop_index("ix_salary_configurations_employee", table_name="salary_configurations")
    op.drop_table("salary_configurations")
    op.drop_index(op.f("ix_leave_requests_tenant_id"), table_name="leave_requests")
    op.drop_index("ix_leave_requests_status", table_name="leave_requests")
    op.drop_index("ix_leave_requests_range", table_name="leave_requests")
    op.drop_index("ix_leave_requests_employee", table_name="leave_requests")
    op.drop_table("leave_requests")
    op.drop_index(op.f("ix_expense_claims_tenant_id"), table_name="expense_claims")
    op.drop_index("ix_expense_claims_status", table_name="expense_claims")
    op.drop_index("ix_expense_claims_employee", table_name="expense_claims")
    op.drop_table("expense_claims")
    op.drop_index(op.f("ix_calendar_assignments_tenant_id"), table_name="calendar_assignments")
    op.drop_index("ix_calendar_assignments_target", table_name="calendar_assignments")
    op.drop_table("calendar_assignments")
    op.drop_index(
        "uq_attendance_corrections_pending",
        table_name="attendance_corrections",
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.drop_index(op.f("ix_attendance_corrections_tenant_id"), table_name="attendance_corrections")
    op.drop_index("ix_attendance_corrections_status", table_name="attendance_corrections")
    op.drop_table("attendance_corrections")
    op.drop_index(
        "uq_payroll_runs_live",
        table_name="payroll_runs",
        postgresql_where=sa.text("status NOT IN ('cancelled', 'failed')"),
    )
    op.drop_index("ix_payroll_runs_tenant_status", table_name="payroll_runs")
    op.drop_index(op.f("ix_payroll_runs_tenant_id"), table_name="payroll_runs")
    op.drop_table("payroll_runs")
    op.drop_index(op.f("ix_leave_policies_tenant_id"), table_name="leave_policies")
    op.drop_table("leave_policies")
    op.drop_index(op.f("ix_company_holidays_tenant_id"), table_name="company_holidays")
    op.drop_index("ix_company_holidays_date", table_name="company_holidays")
    op.drop_table("company_holidays")
    op.drop_index("uq_work_calendars_default", table_name="work_calendars", postgresql_where=sa.text("is_default"))
    op.drop_index(op.f("ix_work_calendars_tenant_id"), table_name="work_calendars")
    op.drop_table("work_calendars")
    op.drop_index(op.f("ix_shift_templates_tenant_id"), table_name="shift_templates")
    op.drop_table("shift_templates")
    op.drop_index(op.f("ix_payroll_settings_tenant_id"), table_name="payroll_settings")
    op.drop_table("payroll_settings")
    op.drop_index(op.f("ix_payroll_periods_tenant_id"), table_name="payroll_periods")
    op.drop_table("payroll_periods")
    op.drop_index(op.f("ix_pay_components_tenant_id"), table_name="pay_components")
    op.drop_table("pay_components")
    op.drop_index(op.f("ix_leave_types_tenant_id"), table_name="leave_types")
    op.drop_table("leave_types")
    op.drop_index(op.f("ix_expense_categories_tenant_id"), table_name="expense_categories")
    op.drop_table("expense_categories")
    op.drop_index(op.f("ix_attendance_policies_tenant_id"), table_name="attendance_policies")
    op.drop_table("attendance_policies")
    op.drop_index("ix_approval_records_subject", table_name="approval_records")
    op.drop_table("approval_records")
    # ### end Alembic commands ###
