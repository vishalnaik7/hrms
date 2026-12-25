"""company administration, organisation structure, users and RBAC

Phase 3. Adds locations (replacing branches, same ids), department hierarchy, heads and
status, teams and team memberships, an effective-dated history of employees'
department/location/manager, typed company settings, stored files (company logo), user
invitations, bulk user imports and per-tenant sequences. Roles gain company-defined
custom roles, so memberships now reference roles by id. Membership status gains
"invited" and "inactive" becomes "deactivated". The catalogue splits ``org:manage`` and
``users:manage`` into finer permissions. Existing data is preserved.

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-25 09:00:00
"""

import runpy
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rbac_sync import sync_catalogue

revision: str = "0005"
down_revision: str | None = "0004"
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
                "audit:read",
                "billing:manage",
                "billing:read",
                "dashboard:org",
                "dashboard:team",
                "employees:create",
                "employees:delete",
                "employees:read:all",
                "employees:read:compensation",
                "employees:read:self",
                "employees:read:team",
                "employees:update",
                "employees:update:compensation",
                "employees:update:self",
                "org:departments:manage",
                "org:locations:manage",
                "org:read",
                "org:settings:manage",
                "org:teams:manage",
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
                "audit:read",
                "dashboard:org",
                "dashboard:team",
                "employees:create",
                "employees:delete",
                "employees:read:all",
                "employees:read:compensation",
                "employees:read:self",
                "employees:read:team",
                "employees:update",
                "employees:update:compensation",
                "employees:update:self",
                "org:departments:manage",
                "org:locations:manage",
                "org:read",
                "org:teams:manage",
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
                "employees:create",
                "employees:read:all",
                "employees:read:self",
                "employees:update",
                "employees:update:self",
                "org:read",
            ],
        ),
        "manager": (
            "Manager",
            ["dashboard:team", "employees:read:self", "employees:read:team", "employees:update:self", "org:read"],
        ),
        "payroll_admin": (
            "Payroll Admin",
            [
                "dashboard:org",
                "employees:read:all",
                "employees:read:compensation",
                "employees:read:self",
                "employees:update:self",
                "org:read",
            ],
        ),
        "finance": ("Finance / Accounts", ["billing:read", "employees:read:self", "employees:update:self", "org:read"]),
        "employee": ("Employee", ["employees:read:self", "employees:update:self", "org:read"]),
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

# The catalogue as it was at 0004, for downgrades.
PREVIOUS_CATALOGUE = runpy.run_path(str(Path(__file__).with_name("20261024_0004_plans_subscriptions_billing.py")))[
    "CATALOGUE"
]


def upgrade() -> None:
    op.create_table(
        "company_settings",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("key", sa.String(length=60), nullable=False),
        sa.Column("value", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_company_settings_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_company_settings_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("tenant_id", "key", name=op.f("pk_company_settings")),
    )
    op.create_table(
        "locations",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("address", sa.String(length=300), nullable=True),
        sa.Column("city", sa.String(length=120), nullable=True),
        sa.Column("region", sa.String(length=120), nullable=True),
        sa.Column("postal_code", sa.String(length=20), nullable=True),
        sa.Column("country", sa.String(length=80), nullable=True),
        sa.Column("timezone", sa.String(length=64), nullable=True),
        sa.Column("is_primary", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("NOT is_primary OR status = 'active'", name=op.f("ck_locations_primary_active")),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_locations_status")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_locations_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_locations")),
        sa.UniqueConstraint("tenant_id", "code", name=op.f("uq_locations_tenant_id_code")),
    )
    op.create_index(op.f("ix_locations_tenant_id"), "locations", ["tenant_id"], unique=False)
    op.create_index("ix_locations_tenant_status", "locations", ["tenant_id", "status"], unique=False)
    op.create_index(
        "uq_locations_primary", "locations", ["tenant_id"], unique=True, postgresql_where=sa.text("is_primary")
    )
    op.create_table(
        "stored_files",
        sa.Column("purpose", sa.String(length=40), nullable=False),
        sa.Column("storage_key", sa.String(length=200), nullable=False),
        sa.Column("content_type", sa.String(length=100), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("original_name", sa.String(length=255), nullable=True),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("size_bytes >= 0", name=op.f("ck_stored_files_size")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_stored_files_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"], ["users.id"], name=op.f("fk_stored_files_uploaded_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_stored_files")),
        sa.UniqueConstraint("storage_key", name=op.f("uq_stored_files_storage_key")),
    )
    op.create_index(op.f("ix_stored_files_tenant_id"), "stored_files", ["tenant_id"], unique=False)
    op.create_table(
        "teams",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("department_id", sa.Uuid(), nullable=True),
        sa.Column("lead_employee_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_teams_status")),
        sa.ForeignKeyConstraint(
            ["department_id"], ["departments.id"], name=op.f("fk_teams_department_id_departments"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["lead_employee_id"],
            ["employees.id"],
            name=op.f("fk_teams_lead_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_teams_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_teams")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_teams_tenant_id_name")),
    )
    op.create_index("ix_teams_tenant_department", "teams", ["tenant_id", "department_id"], unique=False)
    op.create_index(op.f("ix_teams_tenant_id"), "teams", ["tenant_id"], unique=False)
    op.create_index("ix_teams_tenant_status", "teams", ["tenant_id", "status"], unique=False)
    op.create_table(
        "tenant_sequences",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=40), nullable=False),
        sa.Column("value", sa.Integer(), server_default="0", nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_tenant_sequences_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("tenant_id", "name", name=op.f("pk_tenant_sequences")),
    )
    op.create_table(
        "employee_org_assignments",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("department_id", sa.Uuid(), nullable=True),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("manager_employee_id", sa.Uuid(), nullable=True),
        sa.Column("effective_from", sa.Date(), nullable=False),
        sa.Column("effective_to", sa.Date(), nullable=True),
        sa.Column("changed_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "effective_to IS NULL OR effective_to >= effective_from", name=op.f("ck_employee_org_assignments_dates")
        ),
        sa.ForeignKeyConstraint(
            ["changed_by"], ["users.id"], name=op.f("fk_employee_org_assignments_changed_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["departments.id"],
            name=op.f("fk_employee_org_assignments_department_id_departments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_employee_org_assignments_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["location_id"],
            ["locations.id"],
            name=op.f("fk_employee_org_assignments_location_id_locations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["manager_employee_id"],
            ["employees.id"],
            name=op.f("fk_employee_org_assignments_manager_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_employee_org_assignments_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_employee_org_assignments")),
    )
    op.create_index(
        "ix_employee_org_assignments_employee",
        "employee_org_assignments",
        ["tenant_id", "employee_id", "effective_from"],
        unique=False,
    )
    op.create_index(
        op.f("ix_employee_org_assignments_tenant_id"), "employee_org_assignments", ["tenant_id"], unique=False
    )
    op.create_index(
        "uq_employee_org_assignments_open",
        "employee_org_assignments",
        ["employee_id"],
        unique=True,
        postgresql_where=sa.text("effective_to IS NULL"),
    )
    op.create_table(
        "team_memberships",
        sa.Column("team_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("joined_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("ended_at IS NULL OR ended_at >= joined_at", name=op.f("ck_team_memberships_dates")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_team_memberships_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_team_memberships_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["team_id"], ["teams.id"], name=op.f("fk_team_memberships_team_id_teams"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_team_memberships_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_team_memberships")),
    )
    op.create_index("ix_team_memberships_employee", "team_memberships", ["tenant_id", "employee_id"], unique=False)
    op.create_index(op.f("ix_team_memberships_team_id"), "team_memberships", ["team_id"], unique=False)
    op.create_index(op.f("ix_team_memberships_tenant_id"), "team_memberships", ["tenant_id"], unique=False)
    op.create_index(
        "uq_team_memberships_open",
        "team_memberships",
        ["team_id", "employee_id"],
        unique=True,
        postgresql_where=sa.text("ended_at IS NULL"),
    )
    op.create_table(
        "user_imports",
        sa.Column("status", sa.String(length=20), server_default="validated", nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=True),
        sa.Column("original_name", sa.String(length=255), nullable=True),
        sa.Column("send_invitations", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("ignored_columns", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("total_rows", sa.Integer(), server_default="0", nullable=False),
        sa.Column("valid_rows", sa.Integer(), server_default="0", nullable=False),
        sa.Column("invalid_rows", sa.Integer(), server_default="0", nullable=False),
        sa.Column("processed_rows", sa.Integer(), server_default="0", nullable=False),
        sa.Column("succeeded_rows", sa.Integer(), server_default="0", nullable=False),
        sa.Column("failed_rows", sa.Integer(), server_default="0", nullable=False),
        sa.Column("attempts", sa.SmallInteger(), server_default="0", nullable=False),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("confirmed_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('validated', 'queued', 'processing', 'completed', 'failed', 'cancelled')",
            name=op.f("ck_user_imports_status"),
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_by"], ["users.id"], name=op.f("fk_user_imports_confirmed_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_user_imports_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["file_id"], ["stored_files.id"], name=op.f("fk_user_imports_file_id_stored_files"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_user_imports_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_imports")),
    )
    op.create_index(
        "ix_user_imports_queue",
        "user_imports",
        ["status", "created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index("ix_user_imports_tenant_created", "user_imports", ["tenant_id", "created_at"], unique=False)
    op.create_index(op.f("ix_user_imports_tenant_id"), "user_imports", ["tenant_id"], unique=False)
    op.create_table(
        "user_import_rows",
        sa.Column("import_id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("row_number", sa.Integer(), nullable=False),
        sa.Column("data", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("errors", postgresql.JSONB(astext_type=sa.Text()), server_default="[]", nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('invalid', 'pending', 'created', 'failed')", name=op.f("ck_user_import_rows_status")
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_user_import_rows_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["import_id"],
            ["user_imports.id"],
            name=op.f("fk_user_import_rows_import_id_user_imports"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_user_import_rows_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_import_rows_user_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_import_rows")),
        sa.UniqueConstraint("import_id", "row_number", name=op.f("uq_user_import_rows_import_id_row_number")),
    )
    op.create_index("ix_user_import_rows_import_status", "user_import_rows", ["import_id", "status"], unique=False)
    op.create_table(
        "user_invitations",
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("normalized_email", sa.String(length=255), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("membership_id", sa.Uuid(), nullable=False),
        sa.Column("role_id", sa.Integer(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("invited_by", sa.Uuid(), nullable=True),
        sa.Column("import_id", sa.Uuid(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("send_count", sa.SmallInteger(), server_default="1", nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'revoked', 'expired')", name=op.f("ck_user_invitations_status")
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_user_invitations_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["import_id"],
            ["user_imports.id"],
            name=op.f("fk_user_invitations_import_id_user_imports"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["invited_by"], ["users.id"], name=op.f("fk_user_invitations_invited_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["membership_id"],
            ["tenant_memberships.id"],
            name=op.f("fk_user_invitations_membership_id_tenant_memberships"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["role_id"], ["roles.id"], name=op.f("fk_user_invitations_role_id_roles"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_user_invitations_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_invitations")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_user_invitations_token_hash")),
    )
    op.create_index(op.f("ix_user_invitations_membership_id"), "user_invitations", ["membership_id"], unique=False)
    op.create_index(op.f("ix_user_invitations_tenant_id"), "user_invitations", ["tenant_id"], unique=False)
    op.create_index(
        "ix_user_invitations_tenant_status", "user_invitations", ["tenant_id", "status", "created_at"], unique=False
    )
    op.create_index(
        "uq_user_invitations_pending",
        "user_invitations",
        ["tenant_id", "normalized_email"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )
    conn = op.get_bind()

    # --- Locations replace branches (same ids, so references carry over) -------------
    conn.execute(
        sa.text(
            "INSERT INTO locations (id, tenant_id, name, code, city, country, created_at, updated_at) "
            "SELECT id, tenant_id, name, code, city, country, created_at, updated_at FROM branches"
        )
    )
    op.add_column("employees", sa.Column("location_id", sa.Uuid(), nullable=True))
    conn.execute(sa.text("UPDATE employees SET location_id = branch_id WHERE branch_id IS NOT NULL"))
    op.create_index("ix_employees_tenant_location", "employees", ["tenant_id", "location_id"], unique=False)
    op.drop_constraint(op.f("fk_employees_branch_id_branches"), "employees", type_="foreignkey")
    op.create_foreign_key(
        op.f("fk_employees_location_id_locations"),
        "employees",
        "locations",
        ["location_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_column("employees", "branch_id")
    op.drop_index(op.f("ix_branches_tenant_id"), table_name="branches")
    op.drop_table("branches")

    # --- Departments: description, hierarchy, head, status -----------------------------
    op.add_column("departments", sa.Column("description", sa.Text(), nullable=True))
    op.add_column("departments", sa.Column("parent_department_id", sa.Uuid(), nullable=True))
    op.add_column("departments", sa.Column("head_employee_id", sa.Uuid(), nullable=True))
    op.add_column("departments", sa.Column("status", sa.String(length=20), server_default="active", nullable=False))
    op.create_check_constraint(op.f("ck_departments_status"), "departments", "status IN ('active', 'inactive')")
    op.create_check_constraint(
        op.f("ck_departments_not_own_parent"),
        "departments",
        "parent_department_id IS NULL OR parent_department_id <> id",
    )
    op.create_index("ix_departments_tenant_parent", "departments", ["tenant_id", "parent_department_id"], unique=False)
    op.create_index("ix_departments_tenant_status", "departments", ["tenant_id", "status"], unique=False)
    op.create_foreign_key(
        op.f("fk_departments_head_employee_id_employees"),
        "departments",
        "employees",
        ["head_employee_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        op.f("fk_departments_parent_department_id_departments"),
        "departments",
        "departments",
        ["parent_department_id"],
        ["id"],
        ondelete="RESTRICT",
    )

    # Current assignment of every live employee becomes the first history row.
    conn.execute(
        sa.text(
            "INSERT INTO employee_org_assignments "
            "(id, tenant_id, employee_id, department_id, location_id, manager_employee_id, effective_from) "
            "SELECT gen_random_uuid(), tenant_id, id, department_id, location_id, manager_id, date_of_joining "
            "FROM employees WHERE archived_at IS NULL"
        )
    )

    # --- Company profile ----------------------------------------------------------------
    op.add_column("company_profiles", sa.Column("website", sa.String(length=255), nullable=True))
    op.add_column("company_profiles", sa.Column("phone", sa.String(length=30), nullable=True))
    op.add_column("company_profiles", sa.Column("address_line1", sa.String(length=200), nullable=True))
    op.add_column("company_profiles", sa.Column("address_line2", sa.String(length=200), nullable=True))
    op.add_column("company_profiles", sa.Column("city", sa.String(length=120), nullable=True))
    op.add_column("company_profiles", sa.Column("region", sa.String(length=120), nullable=True))
    op.add_column("company_profiles", sa.Column("postal_code", sa.String(length=20), nullable=True))
    op.add_column("company_profiles", sa.Column("logo_file_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_company_profiles_logo_file_id_stored_files"),
        "company_profiles",
        "stored_files",
        ["logo_file_id"],
        ["id"],
        ondelete="SET NULL",
    )

    # --- Users: lockout -------------------------------------------------------------------
    op.add_column("users", sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("failed_login_count", sa.Integer(), server_default="0", nullable=False))

    # --- Roles: system + company-defined custom roles -----------------------------------
    op.add_column("permissions", sa.Column("module", sa.String(length=40), server_default="", nullable=False))
    op.add_column("roles", sa.Column("tenant_id", sa.Uuid(), nullable=True))
    op.add_column("roles", sa.Column("description", sa.String(length=300), server_default="", nullable=False))
    op.add_column("roles", sa.Column("is_system", sa.Boolean(), server_default="false", nullable=False))
    op.add_column("roles", sa.Column("status", sa.String(length=20), server_default="active", nullable=False))
    op.add_column(
        "roles", sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False)
    )
    op.add_column(
        "roles", sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False)
    )
    op.alter_column(
        "roles", "code", existing_type=sa.VARCHAR(length=40), type_=sa.String(length=60), existing_nullable=False
    )
    conn.execute(sa.text("UPDATE roles SET is_system = true"))
    op.create_check_constraint(op.f("ck_roles_status"), "roles", "status IN ('active', 'inactive')")
    op.create_check_constraint(
        op.f("ck_roles_custom_in_tenant"), "roles", "is_system OR (tenant_id IS NOT NULL AND scope = 'tenant')"
    )
    op.create_index(op.f("ix_roles_tenant_id"), "roles", ["tenant_id"], unique=False)
    op.create_unique_constraint(op.f("uq_roles_id_scope"), "roles", ["id", "scope"])
    op.create_index(
        "uq_roles_system_code", "roles", ["code"], unique=True, postgresql_where=sa.text("tenant_id IS NULL")
    )
    op.create_unique_constraint(op.f("uq_roles_tenant_id_code"), "roles", ["tenant_id", "code"])
    op.create_foreign_key(
        op.f("fk_roles_tenant_id_tenants"), "roles", "tenants", ["tenant_id"], ["id"], ondelete="CASCADE"
    )

    # Memberships reference roles by id (custom role codes are only unique per company).
    for table in ("tenant_memberships", "platform_memberships"):
        op.add_column(table, sa.Column("role_id", sa.Integer(), nullable=True))
        conn.execute(
            sa.text(
                f"UPDATE {table} m SET role_id = r.id FROM roles r "  # noqa: S608 - fixed table names
                "WHERE r.code = m.role AND r.scope = m.role_scope AND r.tenant_id IS NULL"
            )
        )
        op.alter_column(table, "role_id", nullable=False)
        op.drop_constraint(f"fk_{table}_role", table, type_="foreignkey")
        op.create_foreign_key(f"fk_{table}_role", table, "roles", ["role_id", "role_scope"], ["id", "scope"])
        op.drop_column(table, "role")
    op.drop_constraint(op.f("uq_roles_code_scope"), "roles", type_="unique")
    op.drop_constraint(op.f("uq_roles_code"), "roles", type_="unique")

    # Membership lifecycle: invited -> active <-> deactivated.
    op.add_column("tenant_memberships", sa.Column("deactivated_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("tenant_memberships", sa.Column("activated_at", sa.DateTime(timezone=True), nullable=True))
    conn.execute(sa.text("UPDATE tenant_memberships SET activated_at = created_at"))
    op.drop_constraint(op.f("ck_tenant_memberships_status"), "tenant_memberships", type_="check")
    conn.execute(
        sa.text(
            "UPDATE tenant_memberships SET status = 'deactivated', deactivated_at = updated_at "
            "WHERE status = 'inactive'"
        )
    )
    op.create_check_constraint(
        op.f("ck_tenant_memberships_status"), "tenant_memberships", "status IN ('invited', 'active', 'deactivated')"
    )
    op.create_index("ix_tenant_memberships_tenant_role", "tenant_memberships", ["tenant_id", "role_id"], unique=False)
    op.create_index("ix_tenant_memberships_tenant_status", "tenant_memberships", ["tenant_id", "status"], unique=False)

    conn.execute(
        sa.text(
            "UPDATE features SET description = 'Departments, locations, teams, designations and reporting lines' "
            "WHERE key = 'core.org_structure'"
        )
    )

    # Catalogue: split org:manage and users:manage into finer permissions. No custom roles
    # exist yet, so re-syncing the system roles is the whole remap; then drop the old codes.
    sync_catalogue(conn, **CATALOGUE)
    obsolete = sa.text("SELECT id FROM permissions WHERE code IN ('org:manage', 'users:manage')")
    conn.execute(sa.text(f"DELETE FROM role_permissions WHERE permission_id IN ({obsolete.text})"))  # noqa: S608
    conn.execute(sa.text("DELETE FROM permissions WHERE code IN ('org:manage', 'users:manage')"))


def downgrade() -> None:
    conn = op.get_bind()
    # Custom roles cannot be represented before this revision: their holders fall back to
    # the Employee role and the roles are dropped.
    conn.execute(
        sa.text(
            "UPDATE tenant_memberships m "
            "SET role_id = (SELECT id FROM roles WHERE code = 'employee' AND tenant_id IS NULL) "
            "FROM roles r WHERE r.id = m.role_id AND r.tenant_id IS NOT NULL"
        )
    )
    conn.execute(sa.text("DELETE FROM roles WHERE tenant_id IS NOT NULL"))
    sync_catalogue(
        conn,
        **PREVIOUS_CATALOGUE,
        modules={c: c.split(":", 1)[0] for c in PREVIOUS_CATALOGUE["permissions"]},
        role_descriptions={c: "" for c in PREVIOUS_CATALOGUE["roles"]},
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

    op.drop_index("ix_tenant_memberships_tenant_status", table_name="tenant_memberships")
    op.drop_index("ix_tenant_memberships_tenant_role", table_name="tenant_memberships")
    op.drop_constraint(op.f("ck_tenant_memberships_status"), "tenant_memberships", type_="check")
    # Pending invitations had no login before; they are removed with their memberships.
    conn.execute(sa.text("DELETE FROM tenant_memberships WHERE status = 'invited'"))
    conn.execute(sa.text("UPDATE tenant_memberships SET status = 'inactive' WHERE status = 'deactivated'"))
    op.create_check_constraint(
        op.f("ck_tenant_memberships_status"), "tenant_memberships", "status IN ('active', 'inactive')"
    )
    op.drop_column("tenant_memberships", "deactivated_at")
    op.drop_column("tenant_memberships", "activated_at")

    op.create_unique_constraint(op.f("uq_roles_code"), "roles", ["code"])
    op.create_unique_constraint(op.f("uq_roles_code_scope"), "roles", ["code", "scope"])
    for table in ("tenant_memberships", "platform_memberships"):
        op.add_column(table, sa.Column("role", sa.String(length=40), nullable=True))
        conn.execute(sa.text(f"UPDATE {table} m SET role = r.code FROM roles r WHERE r.id = m.role_id"))  # noqa: S608
        op.alter_column(table, "role", nullable=False)
        op.drop_constraint(f"fk_{table}_role", table, type_="foreignkey")
        op.create_foreign_key(f"fk_{table}_role", table, "roles", ["role", "role_scope"], ["code", "scope"])
        op.drop_column(table, "role_id")

    op.drop_constraint(op.f("fk_roles_tenant_id_tenants"), "roles", type_="foreignkey")
    op.drop_constraint(op.f("uq_roles_tenant_id_code"), "roles", type_="unique")
    op.drop_index("uq_roles_system_code", table_name="roles", postgresql_where=sa.text("tenant_id IS NULL"))
    op.drop_constraint(op.f("uq_roles_id_scope"), "roles", type_="unique")
    op.drop_index(op.f("ix_roles_tenant_id"), table_name="roles")
    op.drop_constraint(op.f("ck_roles_custom_in_tenant"), "roles", type_="check")
    op.drop_constraint(op.f("ck_roles_status"), "roles", type_="check")
    op.alter_column(
        "roles", "code", existing_type=sa.String(length=60), type_=sa.VARCHAR(length=40), existing_nullable=False
    )
    for col in ("updated_at", "created_at", "status", "is_system", "description", "tenant_id"):
        op.drop_column("roles", col)
    op.drop_column("permissions", "module")

    op.drop_column("users", "failed_login_count")
    op.drop_column("users", "locked_until")
    op.drop_constraint(op.f("fk_company_profiles_logo_file_id_stored_files"), "company_profiles", type_="foreignkey")
    for col in ("logo_file_id", "postal_code", "region", "city", "address_line2", "address_line1", "phone", "website"):
        op.drop_column("company_profiles", col)

    op.drop_constraint(op.f("fk_departments_parent_department_id_departments"), "departments", type_="foreignkey")
    op.drop_constraint(op.f("fk_departments_head_employee_id_employees"), "departments", type_="foreignkey")
    op.drop_index("ix_departments_tenant_status", table_name="departments")
    op.drop_index("ix_departments_tenant_parent", table_name="departments")
    op.drop_constraint(op.f("ck_departments_not_own_parent"), "departments", type_="check")
    op.drop_constraint(op.f("ck_departments_status"), "departments", type_="check")
    for col in ("status", "head_employee_id", "parent_department_id", "description"):
        op.drop_column("departments", col)

    op.create_table(
        "branches",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("code", sa.String(length=20), nullable=False),
        sa.Column("city", sa.String(length=120), nullable=True),
        sa.Column("country", sa.String(length=80), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_branches_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_branches")),
        sa.UniqueConstraint("tenant_id", "code", name=op.f("uq_branches_tenant_id_code")),
    )
    op.create_index(op.f("ix_branches_tenant_id"), "branches", ["tenant_id"], unique=False)
    conn.execute(
        sa.text(
            "INSERT INTO branches (id, tenant_id, name, code, city, country, created_at, updated_at) "
            "SELECT id, tenant_id, name, code, city, country, created_at, updated_at FROM locations"
        )
    )
    op.add_column("employees", sa.Column("branch_id", sa.Uuid(), nullable=True))
    conn.execute(sa.text("UPDATE employees SET branch_id = location_id"))
    op.create_foreign_key(
        op.f("fk_employees_branch_id_branches"), "employees", "branches", ["branch_id"], ["id"], ondelete="SET NULL"
    )
    op.drop_constraint(op.f("fk_employees_location_id_locations"), "employees", type_="foreignkey")
    op.drop_index("ix_employees_tenant_location", table_name="employees")
    op.drop_column("employees", "location_id")

    for table in (
        "user_invitations",
        "user_import_rows",
        "user_imports",
        "team_memberships",
        "employee_org_assignments",
        "tenant_sequences",
        "teams",
        "stored_files",
        "locations",
        "company_settings",
    ):
        op.drop_table(table)
