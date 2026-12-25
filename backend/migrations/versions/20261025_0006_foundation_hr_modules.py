"""foundation HR modules: documents, onboarding, offboarding, notifications, announcements

Phase 4. Adds employee profile fields (middle and display name, work phone, preferred
language, photo, created/updated by), company-defined document categories, employee
documents, onboarding and offboarding checklists with tasks, in-app notifications and
announcements. Registers the Foundation features (documents, onboarding and offboarding were
catalogue placeholders; notifications, announcements and HR reports are new), adds the three
new ones to the HRMS base plans that already include the core modules (Foundation and above,
existing versions included, as a no-cost catalogue update), and adds the Phase 4 permissions.

Revision ID: 0006
Revises: 0005
Create Date: 2026-10-25 12:00:00
"""

import runpy
import uuid
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rbac_sync import sync_catalogue

revision: str = "0006"
down_revision: str | None = "0005"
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
                "offboarding:manage",
                "offboarding:read",
                "onboarding:manage",
                "onboarding:read",
                "org:departments:manage",
                "org:locations:manage",
                "org:read",
                "org:settings:manage",
                "org:teams:manage",
                "reports:export",
                "reports:read",
                "roles:manage",
                "roles:read",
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
                "offboarding:manage",
                "offboarding:read",
                "onboarding:manage",
                "onboarding:read",
                "org:departments:manage",
                "org:locations:manage",
                "org:read",
                "org:teams:manage",
                "reports:export",
                "reports:read",
                "roles:read",
                "users:deactivate",
                "users:invite",
                "users:read",
                "users:update",
            ],
        ),
        "hr_executive": (
            "HR Executive",
            [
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
                "offboarding:read",
                "onboarding:manage",
                "onboarding:read",
                "org:read",
                "reports:read",
            ],
        ),
        "manager": (
            "Manager",
            [
                "dashboard:team",
                "documents:upload:self",
                "employees:read:self",
                "employees:read:team",
                "employees:update:self",
                "org:read",
            ],
        ),
        "payroll_admin": (
            "Payroll Admin",
            [
                "dashboard:org",
                "documents:upload:self",
                "employees:read:all",
                "employees:read:compensation",
                "employees:read:self",
                "employees:update:self",
                "org:read",
                "reports:read",
            ],
        ),
        "finance": (
            "Finance / Accounts",
            ["billing:read", "documents:upload:self", "employees:read:self", "employees:update:self", "org:read"],
        ),
        "employee": ("Employee", ["documents:upload:self", "employees:read:self", "employees:update:self", "org:read"]),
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
        "manager": "Their reporting line only.",
        "payroll_admin": "Read employees including salaries.",
        "finance": "Own record and read-only billing.",
        "employee": "Own record and account.",
        "platform_owner": "ConnectHiveCRM platform administration. No access to company employee data.",
    },
}

PREVIOUS_CATALOGUE = runpy.run_path(str(Path(__file__).with_name("20261025_0005_company_administration.py")))[
    "CATALOGUE"
]

# (key, name, description) of features implemented in this revision.
IMPLEMENTED = [
    ("core.employee_documents", "Employee documents", "Employee document storage, categories and review"),
    ("core.onboarding", "Onboarding", "New-joiner checklists, owners and due dates"),
    ("core.offboarding", "Offboarding", "Exit checklists and explicit finalisation"),
]
NEW = [
    ("core.notifications", "Notifications", "In-app notification inbox"),
    ("core.announcements", "Announcements", "Company announcements to all or part of the company"),
    ("core.basic_hr_reports", "HR reports", "Headcount, structure, onboarding, offboarding and document reports"),
]


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table(
        "announcements",
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("audience", postgresql.JSONB(astext_type=sa.Text()), server_default='{"all": true}', nullable=False),
        sa.Column("status", sa.String(length=20), server_default="draft", nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name=op.f("ck_announcements_status")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_announcements_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_announcements_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_announcements_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_announcements")),
    )
    op.create_index(op.f("ix_announcements_tenant_id"), "announcements", ["tenant_id"], unique=False)
    op.create_index(
        "ix_announcements_tenant_status", "announcements", ["tenant_id", "status", "published_at"], unique=False
    )
    op.create_table(
        "document_categories",
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("description", sa.String(length=300), nullable=True),
        sa.Column("is_sensitive", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_required", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_document_categories_status")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_document_categories_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_document_categories")),
        sa.UniqueConstraint("tenant_id", "code", name=op.f("uq_document_categories_tenant_id_code")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_document_categories_tenant_id_name")),
    )
    op.create_index(op.f("ix_document_categories_tenant_id"), "document_categories", ["tenant_id"], unique=False)
    op.create_table(
        "notifications",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("recipient_user_id", sa.Uuid(), nullable=False),
        sa.Column("type", sa.String(length=60), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("body", sa.String(length=500), nullable=True),
        sa.Column("resource_type", sa.String(length=60), nullable=True),
        sa.Column("resource_id", sa.String(length=64), nullable=True),
        sa.Column("link", sa.String(length=300), nullable=True),
        sa.Column("dedupe_key", sa.String(length=120), nullable=True),
        sa.Column("read_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["recipient_user_id"],
            ["users.id"],
            name=op.f("fk_notifications_recipient_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_notifications_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_notifications")),
        sa.UniqueConstraint(
            "recipient_user_id", "dedupe_key", name=op.f("uq_notifications_recipient_user_id_dedupe_key")
        ),
    )
    op.create_index(
        "ix_notifications_inbox", "notifications", ["tenant_id", "recipient_user_id", "created_at"], unique=False
    )
    op.create_index(
        "ix_notifications_unread",
        "notifications",
        ["tenant_id", "recipient_user_id"],
        unique=False,
        postgresql_where=sa.text("read_at IS NULL"),
    )
    op.create_table(
        "employee_documents",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("review_status", sa.String(length=20), server_default="submitted", nullable=False),
        sa.Column("scan_status", sa.String(length=20), server_default="not_scanned", nullable=False),
        sa.Column("notes", sa.String(length=1000), nullable=True),
        sa.Column("expires_on", sa.Date(), nullable=True),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("archived_by", sa.Uuid(), nullable=True),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "review_status IN ('submitted', 'verified', 'rejected')", name=op.f("ck_employee_documents_review_status")
        ),
        sa.CheckConstraint(
            "scan_status IN ('not_scanned', 'clean', 'infected')", name=op.f("ck_employee_documents_scan_status")
        ),
        sa.CheckConstraint("status IN ('active', 'archived')", name=op.f("ck_employee_documents_status")),
        sa.ForeignKeyConstraint(
            ["archived_by"], ["users.id"], name=op.f("fk_employee_documents_archived_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["document_categories.id"],
            name=op.f("fk_employee_documents_category_id_document_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_employee_documents_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["stored_files.id"],
            name=op.f("fk_employee_documents_file_id_stored_files"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"], ["users.id"], name=op.f("fk_employee_documents_reviewed_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_employee_documents_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"], ["users.id"], name=op.f("fk_employee_documents_uploaded_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_employee_documents")),
    )
    op.create_index(
        "ix_employee_documents_category", "employee_documents", ["tenant_id", "category_id", "status"], unique=False
    )
    op.create_index(
        "ix_employee_documents_employee", "employee_documents", ["tenant_id", "employee_id", "status"], unique=False
    )
    op.create_index(op.f("ix_employee_documents_tenant_id"), "employee_documents", ["tenant_id"], unique=False)
    op.create_table(
        "offboarding_records",
        sa.Column("exit_date", sa.Date(), nullable=False),
        sa.Column("reason_category", sa.String(length=30), nullable=True),
        sa.Column("reason_notes", sa.Text(), nullable=True),
        sa.Column("finalized_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finalized_by", sa.Uuid(), nullable=True),
        sa.Column("account_deactivated", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="not_started", nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "reason_category IS NULL OR reason_category IN ('resignation', 'termination', 'retirement', 'contract_end', 'mutual', 'other')",
            name=op.f("ck_offboarding_records_reason_category"),
        ),
        sa.CheckConstraint(
            "status IN ('not_started', 'in_progress', 'completed', 'cancelled')",
            name=op.f("ck_offboarding_records_status"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_offboarding_records_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_offboarding_records_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["finalized_by"], ["users.id"], name=op.f("fk_offboarding_records_finalized_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_offboarding_records_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_offboarding_records")),
    )
    op.create_index(op.f("ix_offboarding_records_tenant_id"), "offboarding_records", ["tenant_id"], unique=False)
    op.create_index(
        "ix_offboarding_records_tenant_status",
        "offboarding_records",
        ["tenant_id", "status", "exit_date"],
        unique=False,
    )
    op.create_index(
        "uq_offboarding_records_open",
        "offboarding_records",
        ["employee_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('not_started', 'in_progress')"),
    )
    op.create_table(
        "onboarding_records",
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("target_date", sa.Date(), nullable=True),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="not_started", nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('not_started', 'in_progress', 'completed', 'cancelled')",
            name=op.f("ck_onboarding_records_status"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_onboarding_records_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_onboarding_records_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_onboarding_records_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_onboarding_records")),
    )
    op.create_index(op.f("ix_onboarding_records_tenant_id"), "onboarding_records", ["tenant_id"], unique=False)
    op.create_index(
        "ix_onboarding_records_tenant_status", "onboarding_records", ["tenant_id", "status", "created_at"], unique=False
    )
    op.create_index(
        "uq_onboarding_records_open",
        "onboarding_records",
        ["employee_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('not_started', 'in_progress')"),
    )
    op.create_table(
        "offboarding_tasks",
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("assignee_user_id", sa.Uuid(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'completed', 'cancelled')", name=op.f("ck_offboarding_tasks_status")),
        sa.ForeignKeyConstraint(
            ["assignee_user_id"],
            ["users.id"],
            name=op.f("fk_offboarding_tasks_assignee_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["completed_by"], ["users.id"], name=op.f("fk_offboarding_tasks_completed_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["offboarding_records.id"],
            name=op.f("fk_offboarding_tasks_record_id_offboarding_records"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_offboarding_tasks_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_offboarding_tasks")),
    )
    op.create_index(
        "ix_offboarding_tasks_assignee",
        "offboarding_tasks",
        ["tenant_id", "assignee_user_id", "status", "due_date"],
        unique=False,
    )
    op.create_index("ix_offboarding_tasks_due", "offboarding_tasks", ["tenant_id", "status", "due_date"], unique=False)
    op.create_index("ix_offboarding_tasks_record", "offboarding_tasks", ["record_id", "position"], unique=False)
    op.create_index(op.f("ix_offboarding_tasks_tenant_id"), "offboarding_tasks", ["tenant_id"], unique=False)
    op.create_table(
        "onboarding_tasks",
        sa.Column("record_id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("assignee_user_id", sa.Uuid(), nullable=True),
        sa.Column("due_date", sa.Date(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("position", sa.Integer(), server_default="0", nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'completed', 'cancelled')", name=op.f("ck_onboarding_tasks_status")),
        sa.ForeignKeyConstraint(
            ["assignee_user_id"],
            ["users.id"],
            name=op.f("fk_onboarding_tasks_assignee_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["completed_by"], ["users.id"], name=op.f("fk_onboarding_tasks_completed_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["record_id"],
            ["onboarding_records.id"],
            name=op.f("fk_onboarding_tasks_record_id_onboarding_records"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_onboarding_tasks_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_onboarding_tasks")),
    )
    op.create_index(
        "ix_onboarding_tasks_assignee",
        "onboarding_tasks",
        ["tenant_id", "assignee_user_id", "status", "due_date"],
        unique=False,
    )
    op.create_index("ix_onboarding_tasks_due", "onboarding_tasks", ["tenant_id", "status", "due_date"], unique=False)
    op.create_index("ix_onboarding_tasks_record", "onboarding_tasks", ["record_id", "position"], unique=False)
    op.create_index(op.f("ix_onboarding_tasks_tenant_id"), "onboarding_tasks", ["tenant_id"], unique=False)
    op.add_column("employees", sa.Column("middle_name", sa.String(length=100), nullable=True))
    op.add_column("employees", sa.Column("display_name", sa.String(length=200), nullable=True))
    op.add_column("employees", sa.Column("work_phone", sa.String(length=30), nullable=True))
    op.add_column("employees", sa.Column("preferred_language", sa.String(length=10), nullable=True))
    op.add_column("employees", sa.Column("photo_file_id", sa.Uuid(), nullable=True))
    op.add_column("employees", sa.Column("created_by", sa.Uuid(), nullable=True))
    op.add_column("employees", sa.Column("updated_by", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_employees_created_by_users"), "employees", "users", ["created_by"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        op.f("fk_employees_updated_by_users"), "employees", "users", ["updated_by"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        op.f("fk_employees_photo_file_id_stored_files"),
        "employees",
        "stored_files",
        ["photo_file_id"],
        ["id"],
        ondelete="SET NULL",
    )
    # ### end Alembic commands ###

    op.create_index(
        "ix_audit_logs_tenant_employee",
        "audit_logs",
        ["tenant_id", sa.text("(metadata ->> 'employee_id')")],
        unique=False,
        postgresql_where=sa.text("metadata ? 'employee_id'"),
    )
    conn = op.get_bind()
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
    for key, name, description in NEW:
        conn.execute(
            features.insert().values(
                id=uuid.uuid4(),
                key=key,
                name=name,
                category="core",
                description=description,
                status="active",
                implemented=True,
            )
        )
    # Every plan version that grants the core onboarding module gets the new Foundation features.
    conn.execute(
        sa.text(
            "INSERT INTO plan_features (plan_version_id, feature_id) "
            "SELECT pf.plan_version_id, f.id FROM plan_features pf "
            "JOIN features core ON core.id = pf.feature_id AND core.key = 'core.onboarding' "
            "CROSS JOIN features f WHERE f.key IN ('core.notifications', 'core.announcements', 'core.basic_hr_reports') "
            "ON CONFLICT DO NOTHING"
        )
    )


def downgrade() -> None:
    conn = op.get_bind()
    op.drop_index("ix_audit_logs_tenant_employee", table_name="audit_logs")
    new_keys = [k for k, _, _ in NEW]
    conn.execute(
        sa.text("DELETE FROM plan_features WHERE feature_id IN (SELECT id FROM features WHERE key = ANY(:k))"),
        {"k": new_keys},
    )
    conn.execute(sa.text("DELETE FROM features WHERE key = ANY(:k)"), {"k": new_keys})
    conn.execute(
        sa.text("UPDATE features SET implemented = false WHERE key = ANY(:k)"), {"k": [k for k, _, _ in IMPLEMENTED]}
    )
    sync_catalogue(
        conn,
        **PREVIOUS_CATALOGUE,
    )
    keep = list(PREVIOUS_CATALOGUE["permissions"])
    conn.execute(
        sa.text(
            "DELETE FROM role_permissions "
            "WHERE permission_id IN (SELECT id FROM permissions WHERE NOT (code = ANY(:k)))"
        ),
        {"k": keep},
    )
    conn.execute(sa.text("DELETE FROM permissions WHERE NOT (code = ANY(:k))"), {"k": keep})
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_constraint(op.f("fk_employees_photo_file_id_stored_files"), "employees", type_="foreignkey")
    op.drop_constraint(op.f("fk_employees_updated_by_users"), "employees", type_="foreignkey")
    op.drop_constraint(op.f("fk_employees_created_by_users"), "employees", type_="foreignkey")
    op.drop_column("employees", "updated_by")
    op.drop_column("employees", "created_by")
    op.drop_column("employees", "photo_file_id")
    op.drop_column("employees", "preferred_language")
    op.drop_column("employees", "work_phone")
    op.drop_column("employees", "display_name")
    op.drop_column("employees", "middle_name")
    op.drop_index(op.f("ix_onboarding_tasks_tenant_id"), table_name="onboarding_tasks")
    op.drop_index("ix_onboarding_tasks_record", table_name="onboarding_tasks")
    op.drop_index("ix_onboarding_tasks_due", table_name="onboarding_tasks")
    op.drop_index("ix_onboarding_tasks_assignee", table_name="onboarding_tasks")
    op.drop_table("onboarding_tasks")
    op.drop_index(op.f("ix_offboarding_tasks_tenant_id"), table_name="offboarding_tasks")
    op.drop_index("ix_offboarding_tasks_record", table_name="offboarding_tasks")
    op.drop_index("ix_offboarding_tasks_due", table_name="offboarding_tasks")
    op.drop_index("ix_offboarding_tasks_assignee", table_name="offboarding_tasks")
    op.drop_table("offboarding_tasks")
    op.drop_index(
        "uq_onboarding_records_open",
        table_name="onboarding_records",
        postgresql_where=sa.text("status IN ('not_started', 'in_progress')"),
    )
    op.drop_index("ix_onboarding_records_tenant_status", table_name="onboarding_records")
    op.drop_index(op.f("ix_onboarding_records_tenant_id"), table_name="onboarding_records")
    op.drop_table("onboarding_records")
    op.drop_index(
        "uq_offboarding_records_open",
        table_name="offboarding_records",
        postgresql_where=sa.text("status IN ('not_started', 'in_progress')"),
    )
    op.drop_index("ix_offboarding_records_tenant_status", table_name="offboarding_records")
    op.drop_index(op.f("ix_offboarding_records_tenant_id"), table_name="offboarding_records")
    op.drop_table("offboarding_records")
    op.drop_index(op.f("ix_employee_documents_tenant_id"), table_name="employee_documents")
    op.drop_index("ix_employee_documents_employee", table_name="employee_documents")
    op.drop_index("ix_employee_documents_category", table_name="employee_documents")
    op.drop_table("employee_documents")
    op.drop_index("ix_notifications_unread", table_name="notifications", postgresql_where=sa.text("read_at IS NULL"))
    op.drop_index("ix_notifications_inbox", table_name="notifications")
    op.drop_table("notifications")
    op.drop_index(op.f("ix_document_categories_tenant_id"), table_name="document_categories")
    op.drop_table("document_categories")
    op.drop_index("ix_announcements_tenant_status", table_name="announcements")
    op.drop_index(op.f("ix_announcements_tenant_id"), table_name="announcements")
    op.drop_table("announcements")
    # ### end Alembic commands ###
