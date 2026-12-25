"""employee self-service: profile corrections, notification preferences, polls, recognition

Phase 6. Adds profile correction requests, per-category notification preferences (plus in-app
and e-mail delivery columns on notifications), announcement read receipts, polls (options,
participations and — for named polls only — responses), recognition categories, posts,
reports and moderation actions, an employee-visible flag on checklist tasks, and leave
attachments with an optional policy rule. Registers the Phase 6 features (granted to every plan
version that grants core onboarding, as a no-cost catalogue update) and permissions.

Revision ID: 0008
Revises: 0007
Create Date: 2026-10-26 18:00:00
"""

import runpy
import uuid
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rbac_sync import sync_catalogue

revision: str = "0008"
down_revision: str | None = "0007"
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
                "polls:manage",
                "polls:vote",
                "profile:correction:request",
                "profile:correction:review",
                "recognition:create",
                "recognition:moderate",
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
                "polls:manage",
                "polls:vote",
                "profile:correction:request",
                "profile:correction:review",
                "recognition:create",
                "recognition:moderate",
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
                "polls:vote",
                "profile:correction:request",
                "profile:correction:review",
                "recognition:create",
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
                "polls:vote",
                "profile:correction:request",
                "recognition:create",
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
                "polls:vote",
                "profile:correction:request",
                "recognition:create",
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
                "polls:vote",
                "profile:correction:request",
                "recognition:create",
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
                "polls:vote",
                "profile:correction:request",
                "recognition:create",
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

PREVIOUS_CATALOGUE = runpy.run_path(str(Path(__file__).with_name("20261026_0007_time_leave_payroll_expenses.py")))[
    "CATALOGUE"
]

NEW = [
    (
        "ess.profile_self_service",
        "Profile corrections",
        "Employees request corrections to official profile fields; HR approves",
    ),
    ("ess.notification_preferences", "Notification preferences", "Per-category in-app and e-mail notification choices"),
    ("ess.company_polls", "Company polls", "Named or anonymous polls for the company"),
    ("ess.employee_recognition", "Recognition", "Colleague recognition feed with reporting and moderation"),
]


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
    for key, name, description in NEW:
        conn.execute(
            features.insert().values(
                id=uuid.uuid4(),
                key=key,
                name=name,
                category="ess",
                description=description,
                status="active",
                implemented=True,
            )
        )
    conn.execute(
        sa.text(
            "INSERT INTO plan_features (plan_version_id, feature_id) "
            "SELECT pf.plan_version_id, f.id FROM plan_features pf "
            "JOIN features base ON base.id = pf.feature_id AND base.key = 'core.onboarding' "
            "CROSS JOIN features f WHERE f.key = ANY(:keys) "
            "ON CONFLICT DO NOTHING"
        ),
        {"keys": [k for k, _, _ in NEW]},
    )


def _catalogue_down(conn: sa.Connection) -> None:
    keys = [k for k, _, _ in NEW]
    conn.execute(
        sa.text("DELETE FROM plan_features WHERE feature_id IN (SELECT id FROM features WHERE key = ANY(:k))"),
        {"k": keys},
    )
    conn.execute(sa.text("DELETE FROM features WHERE key = ANY(:k)"), {"k": keys})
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
        "notification_preferences",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(length=20), nullable=False),
        sa.Column("in_app", sa.Boolean(), nullable=False),
        sa.Column("email", sa.Boolean(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "category IN ('attendance', 'leave', 'payroll', 'expenses', 'documents', 'onboarding', 'announcements')",
            name=op.f("ck_notification_preferences_category"),
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_notification_preferences_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_notification_preferences_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("tenant_id", "user_id", "category", name=op.f("pk_notification_preferences")),
    )
    op.create_table(
        "polls",
        sa.Column("question", sa.String(length=300), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("anonymous", sa.Boolean(), nullable=False),
        sa.Column("results_visibility", sa.String(length=20), nullable=False),
        sa.Column("audience", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "results_visibility IN ('always', 'after_vote', 'after_close', 'managers_only')",
            name=op.f("ck_polls_results"),
        ),
        sa.CheckConstraint("status IN ('draft', 'published', 'closed', 'archived')", name=op.f("ck_polls_status")),
        sa.CheckConstraint("ends_at IS NULL OR starts_at IS NULL OR ends_at > starts_at", name=op.f("ck_polls_dates")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_polls_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_polls_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_polls")),
    )
    op.create_index(op.f("ix_polls_tenant_id"), "polls", ["tenant_id"], unique=False)
    op.create_index("ix_polls_tenant_status", "polls", ["tenant_id", "status", "created_at"], unique=False)
    op.create_table(
        "recognition_categories",
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_recognition_categories_status")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_recognition_categories_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recognition_categories")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_recognition_categories_tenant_id_name")),
    )
    op.create_index(op.f("ix_recognition_categories_tenant_id"), "recognition_categories", ["tenant_id"], unique=False)
    op.create_table(
        "announcement_reads",
        sa.Column("announcement_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("read_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["announcement_id"],
            ["announcements.id"],
            name=op.f("fk_announcement_reads_announcement_id_announcements"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_announcement_reads_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_announcement_reads_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("announcement_id", "user_id", name=op.f("pk_announcement_reads")),
    )
    op.create_index(op.f("ix_announcement_reads_tenant_id"), "announcement_reads", ["tenant_id"], unique=False)
    op.create_table(
        "poll_options",
        sa.Column("poll_id", sa.Uuid(), nullable=False),
        sa.Column("label", sa.String(length=200), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("vote_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("vote_count >= 0", name=op.f("ck_poll_options_votes")),
        sa.ForeignKeyConstraint(
            ["poll_id"], ["polls.id"], name=op.f("fk_poll_options_poll_id_polls"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_poll_options")),
        sa.UniqueConstraint("poll_id", "position", name=op.f("uq_poll_options_poll_id_position")),
    )
    op.create_index(op.f("ix_poll_options_poll_id"), "poll_options", ["poll_id"], unique=False)
    op.create_table(
        "poll_participations",
        sa.Column("poll_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["poll_id"], ["polls.id"], name=op.f("fk_poll_participations_poll_id_polls"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_poll_participations_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_poll_participations_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("poll_id", "user_id", name=op.f("pk_poll_participations")),
    )
    op.create_index(op.f("ix_poll_participations_tenant_id"), "poll_participations", ["tenant_id"], unique=False)
    op.create_table(
        "poll_responses",
        sa.Column("poll_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("option_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["option_id"],
            ["poll_options.id"],
            name=op.f("fk_poll_responses_option_id_poll_options"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["poll_id"], ["polls.id"], name=op.f("fk_poll_responses_poll_id_polls"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_poll_responses_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_poll_responses_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("poll_id", "user_id", name=op.f("pk_poll_responses")),
    )
    op.create_index(op.f("ix_poll_responses_tenant_id"), "poll_responses", ["tenant_id"], unique=False)
    op.create_table(
        "profile_correction_requests",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("field", sa.String(length=40), nullable=False),
        sa.Column("current_value", sa.String(length=300), nullable=True),
        sa.Column("requested_value", sa.String(length=300), nullable=True),
        sa.Column("reason", sa.String(length=1000), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_comment", sa.String(length=1000), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "field IN ('first_name', 'middle_name', 'last_name', 'date_of_birth', 'gender', 'work_phone', 'date_of_joining', 'employment_type', 'department_id', 'designation_id', 'location_id', 'manager_id')",  # noqa: E501
            name=op.f("ck_profile_correction_requests_field"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'approved', 'rejected', 'cancelled')",
            name=op.f("ck_profile_correction_requests_status"),
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_profile_correction_requests_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"],
            ["users.id"],
            name=op.f("fk_profile_correction_requests_requested_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"],
            ["users.id"],
            name=op.f("fk_profile_correction_requests_reviewed_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_profile_correction_requests_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_profile_correction_requests")),
    )
    op.create_index(
        "ix_profile_correction_requests_status",
        "profile_correction_requests",
        ["tenant_id", "status", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_profile_correction_requests_tenant_id"), "profile_correction_requests", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_profile_correction_requests_pending",
        "profile_correction_requests",
        ["employee_id", "field"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.create_table(
        "recognition_posts",
        sa.Column("author_user_id", sa.Uuid(), nullable=True),
        sa.Column("author_employee_id", sa.Uuid(), nullable=True),
        sa.Column("recipient_employee_id", sa.Uuid(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=True),
        sa.Column("message", sa.String(length=1000), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("open_reports", sa.Integer(), server_default="0", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('published', 'hidden', 'removed')", name=op.f("ck_recognition_posts_status")),
        sa.CheckConstraint(
            "author_employee_id IS NULL OR author_employee_id <> recipient_employee_id",
            name=op.f("ck_recognition_posts_not_self"),
        ),
        sa.ForeignKeyConstraint(
            ["author_employee_id"],
            ["employees.id"],
            name=op.f("fk_recognition_posts_author_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["author_user_id"],
            ["users.id"],
            name=op.f("fk_recognition_posts_author_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["recognition_categories.id"],
            name=op.f("fk_recognition_posts_category_id_recognition_categories"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["recipient_employee_id"],
            ["employees.id"],
            name=op.f("fk_recognition_posts_recipient_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_recognition_posts_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recognition_posts")),
    )
    op.create_index(
        "ix_recognition_posts_feed", "recognition_posts", ["tenant_id", "status", "created_at"], unique=False
    )
    op.create_index(
        "ix_recognition_posts_recipient",
        "recognition_posts",
        ["tenant_id", "recipient_employee_id", "created_at"],
        unique=False,
    )
    op.create_index(op.f("ix_recognition_posts_tenant_id"), "recognition_posts", ["tenant_id"], unique=False)
    op.create_table(
        "recognition_moderation_actions",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("post_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "action IN ('hide', 'restore', 'remove', 'dismiss_reports')",
            name=op.f("ck_recognition_moderation_actions_action"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name=op.f("fk_recognition_moderation_actions_actor_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["post_id"],
            ["recognition_posts.id"],
            name=op.f("fk_recognition_moderation_actions_post_id_recognition_posts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_recognition_moderation_actions_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recognition_moderation_actions")),
    )
    op.create_index(
        "ix_recognition_moderation_post",
        "recognition_moderation_actions",
        ["tenant_id", "post_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "recognition_reports",
        sa.Column("post_id", sa.Uuid(), nullable=False),
        sa.Column("reporter_user_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("status IN ('open', 'resolved')", name=op.f("ck_recognition_reports_status")),
        sa.ForeignKeyConstraint(
            ["post_id"],
            ["recognition_posts.id"],
            name=op.f("fk_recognition_reports_post_id_recognition_posts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reporter_user_id"],
            ["users.id"],
            name=op.f("fk_recognition_reports_reporter_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_recognition_reports_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_recognition_reports")),
        sa.UniqueConstraint(
            "post_id", "reporter_user_id", name=op.f("uq_recognition_reports_post_id_reporter_user_id")
        ),
    )
    op.create_index(op.f("ix_recognition_reports_tenant_id"), "recognition_reports", ["tenant_id"], unique=False)
    op.add_column(
        "leave_policies", sa.Column("attachment_required_over_days", sa.Numeric(precision=5, scale=1), nullable=True)
    )
    op.add_column("leave_requests", sa.Column("attachment_file_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_leave_requests_attachment_file_id_stored_files"),
        "leave_requests",
        "stored_files",
        ["attachment_file_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("notifications", sa.Column("in_app", sa.Boolean(), server_default="true", nullable=False))
    op.add_column("notifications", sa.Column("email_status", sa.String(length=10), nullable=True))
    op.add_column("notifications", sa.Column("email_attempted_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "offboarding_tasks", sa.Column("employee_visible", sa.Boolean(), server_default="false", nullable=False)
    )
    op.add_column(
        "onboarding_tasks", sa.Column("employee_visible", sa.Boolean(), server_default="false", nullable=False)
    )
    op.create_index(
        "ix_notifications_email_pending",
        "notifications",
        ["id"],
        unique=False,
        postgresql_where=sa.text("email_status = 'pending'"),
    )
    # ### end Alembic commands ###
    _catalogue_up(op.get_bind())


def downgrade() -> None:
    _catalogue_down(op.get_bind())
    op.drop_index(
        "ix_notifications_email_pending",
        table_name="notifications",
        postgresql_where=sa.text("email_status = 'pending'"),
    )
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_column("onboarding_tasks", "employee_visible")
    op.drop_column("offboarding_tasks", "employee_visible")
    op.drop_column("notifications", "email_attempted_at")
    op.drop_column("notifications", "email_status")
    op.drop_column("notifications", "in_app")
    op.drop_constraint(op.f("fk_leave_requests_attachment_file_id_stored_files"), "leave_requests", type_="foreignkey")
    op.drop_column("leave_requests", "attachment_file_id")
    op.drop_column("leave_policies", "attachment_required_over_days")
    op.drop_index(op.f("ix_recognition_reports_tenant_id"), table_name="recognition_reports")
    op.drop_table("recognition_reports")
    op.drop_index("ix_recognition_moderation_post", table_name="recognition_moderation_actions")
    op.drop_table("recognition_moderation_actions")
    op.drop_index(op.f("ix_recognition_posts_tenant_id"), table_name="recognition_posts")
    op.drop_index("ix_recognition_posts_recipient", table_name="recognition_posts")
    op.drop_index("ix_recognition_posts_feed", table_name="recognition_posts")
    op.drop_table("recognition_posts")
    op.drop_index(
        "uq_profile_correction_requests_pending",
        table_name="profile_correction_requests",
        postgresql_where=sa.text("status = 'pending'"),
    )
    op.drop_index(op.f("ix_profile_correction_requests_tenant_id"), table_name="profile_correction_requests")
    op.drop_index("ix_profile_correction_requests_status", table_name="profile_correction_requests")
    op.drop_table("profile_correction_requests")
    op.drop_index(op.f("ix_poll_responses_tenant_id"), table_name="poll_responses")
    op.drop_table("poll_responses")
    op.drop_index(op.f("ix_poll_participations_tenant_id"), table_name="poll_participations")
    op.drop_table("poll_participations")
    op.drop_index(op.f("ix_poll_options_poll_id"), table_name="poll_options")
    op.drop_table("poll_options")
    op.drop_index(op.f("ix_announcement_reads_tenant_id"), table_name="announcement_reads")
    op.drop_table("announcement_reads")
    op.drop_index(op.f("ix_recognition_categories_tenant_id"), table_name="recognition_categories")
    op.drop_table("recognition_categories")
    op.drop_index("ix_polls_tenant_status", table_name="polls")
    op.drop_index(op.f("ix_polls_tenant_id"), table_name="polls")
    op.drop_table("polls")
    op.drop_table("notification_preferences")
    # ### end Alembic commands ###
