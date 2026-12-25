"""saas tenancy: tenants, domains, memberships, company profiles, account tokens

Renames organisations to tenants (and organisation_id to tenant_id everywhere),
splits company settings into company_profiles, adds tenant_domains for hostname
resolution, moves each login's company, role and employee link into
tenant_memberships (so one person can later belong to several companies), adds
platform-level roles, single-use password-reset and e-mail-verification tokens,
and makes audit_logs.tenant_id nullable for platform events. Renames the
super_admin role to company_admin. Existing data is preserved.

Revision ID: 0003
Revises: 0002
Create Date: 2026-10-24 14:00:00
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.core.config import get_settings
from app.db.rbac_sync import sync_catalogue

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The RBAC catalogue as it was at this revision (frozen; later revisions change it).
CATALOGUE = {
    "permissions": {
        "employees:read:all": "View every employee in the company",
        "employees:read:team": "View employees in the user's reporting line",
        "employees:read:self": "View the user's own employee record",
        "employees:create": "Create employees",
        "employees:update": "Update employee records",
        "employees:update:self": "Update own contact details",
        "employees:delete": "Archive employees",
        "employees:read:compensation": "View salary (CTC) of employees",
        "employees:update:compensation": "Change salary (CTC) of employees",
        "org:read": "View company settings, branches, departments and designations",
        "org:manage": "Manage branches, departments and designations",
        "org:settings:manage": "Change the company profile (name, timezone, currency, jurisdiction, work week)",
        "users:manage": "Create company logins, change roles and deactivate logins",
        "audit:read": "View the company audit trail",
        "dashboard:org": "View company-wide workforce analytics",
        "dashboard:team": "View team analytics",
        "platform:tenants:read": "View registered companies and platform statistics",
        "platform:tenants:manage": "Activate or deactivate companies",
        "platform:audit:read": "View platform-level audit events",
    },
    "roles": {
        "company_admin": (
            "Company Admin",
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
                "org:manage",
                "org:read",
                "org:settings:manage",
                "users:manage",
            ],
        ),
        "hr_admin": (
            "HR Admin",
            [
                "audit:read",
                "dashboard:org",
                "employees:create",
                "employees:delete",
                "employees:read:all",
                "employees:read:compensation",
                "employees:read:self",
                "employees:update",
                "employees:update:compensation",
                "employees:update:self",
                "org:manage",
                "org:read",
                "users:manage",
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
        "finance": ("Finance / Accounts", ["employees:read:self", "employees:update:self", "org:read"]),
        "employee": ("Employee", ["employees:read:self", "employees:update:self", "org:read"]),
        "platform_owner": (
            "Platform Owner",
            ["platform:audit:read", "platform:tenants:manage", "platform:tenants:read"],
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
}


def _rename_constraints_and_indexes(conn: sa.Connection) -> None:
    """Rename every constraint and index whose name refers to the old organisation naming."""

    def new_name(name: str) -> str:
        return (
            name.replace("organisation_id", "tenant_id")
            .replace("organisations", "tenants")
            .replace("_org_entity", "_tenant_resource")
            .replace("_org_", "_tenant_")
        )

    constraints = conn.execute(
        sa.text(
            "SELECT c.conname, t.relname FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "WHERE n.nspname = current_schema() AND (c.conname LIKE '%organisation%' OR c.conname LIKE '%\\_org\\_%')"
        )
    ).all()
    for name, table in constraints:
        op.execute(f'ALTER TABLE "{table}" RENAME CONSTRAINT "{name}" TO "{new_name(name)}"')
    # Constraint renames also rename their backing indexes; rename the plain indexes.
    indexes = conn.execute(
        sa.text(
            "SELECT indexname FROM pg_indexes WHERE schemaname = current_schema() "
            "AND (indexname LIKE '%organisation%' OR indexname LIKE '%\\_org\\_%')"
        )
    ).scalars()
    for name in list(indexes):
        op.execute(f'ALTER INDEX "{name}" RENAME TO "{new_name(name)}"')


def upgrade() -> None:
    conn = op.get_bind()

    # --- tenants (was organisations) and company_profiles -------------------------------
    op.rename_table("organisations", "tenants")
    for table in ("branches", "departments", "designations", "employees", "audit_logs"):
        op.alter_column(table, "organisation_id", new_column_name="tenant_id")
    _rename_constraints_and_indexes(conn)

    op.add_column("tenants", sa.Column("status", sa.String(length=20), server_default="active", nullable=False))
    op.execute("UPDATE tenants SET status = CASE WHEN is_active THEN 'active' ELSE 'inactive' END")
    op.create_check_constraint(op.f("ck_tenants_status"), "tenants", "status IN ('active', 'inactive')")
    op.alter_column("tenants", "country_code", new_column_name="country")
    op.alter_column("tenants", "slug", type_=sa.String(length=63), existing_type=sa.String(length=80))
    op.create_index("ix_tenants_created_at", "tenants", ["created_at"])

    op.create_table(
        "company_profiles",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=False),
        sa.Column("legal_name", sa.String(length=200), nullable=True),
        sa.Column("business_email", sa.String(length=255), nullable=True),
        sa.Column("country", sa.String(length=2), server_default="IN", nullable=False),
        sa.Column("timezone", sa.String(length=64), server_default="Asia/Kolkata", nullable=False),
        sa.Column("default_currency", sa.String(length=3), server_default="INR", nullable=False),
        sa.Column("fiscal_year_start_month", sa.SmallInteger(), server_default="4", nullable=False),
        sa.Column("work_week", postgresql.ARRAY(sa.SmallInteger()), server_default="{1,2,3,4,5}", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("fiscal_year_start_month BETWEEN 1 AND 12", name=op.f("ck_company_profiles_fiscal_month")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_company_profiles_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_company_profiles")),
        sa.UniqueConstraint("tenant_id", name=op.f("uq_company_profiles_tenant_id")),
    )
    op.execute(
        "INSERT INTO company_profiles (id, tenant_id, display_name, legal_name, country, timezone, "
        "default_currency, fiscal_year_start_month, work_week) "
        "SELECT gen_random_uuid(), id, name, legal_name, country, timezone, default_currency, "
        "fiscal_year_start_month, work_week FROM tenants"
    )
    op.drop_constraint(op.f("ck_tenants_fiscal_month"), "tenants", type_="check")
    for column in ("is_active", "legal_name", "default_currency", "fiscal_year_start_month", "work_week"):
        op.drop_column("tenants", column)

    op.create_table(
        "tenant_domains",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("hostname", sa.String(length=253), nullable=False),
        sa.Column("is_primary", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("is_verified", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("hostname = lower(hostname)", name=op.f("ck_tenant_domains_hostname_lowercase")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_tenant_domains_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenant_domains")),
        sa.UniqueConstraint("hostname", name=op.f("uq_tenant_domains_hostname")),
    )
    op.create_index(op.f("ix_tenant_domains_tenant_id"), "tenant_domains", ["tenant_id"])
    op.create_index(
        "uq_tenant_domains_primary",
        "tenant_domains",
        ["tenant_id"],
        unique=True,
        postgresql_where=sa.text("is_primary"),
    )
    # Existing tenants get <slug>.<primary base domain> as their verified primary hostname.
    op.execute(
        sa.text(
            "INSERT INTO tenant_domains (id, tenant_id, hostname, is_primary, is_verified) "
            "SELECT gen_random_uuid(), id, slug || '.' || :base, true, true FROM tenants"
        ).bindparams(base=get_settings().primary_base_domain)
    )

    # --- roles: scope, Company Admin, Platform Owner --------------------------------------
    op.add_column("roles", sa.Column("scope", sa.String(length=20), server_default="tenant", nullable=False))
    op.create_check_constraint(op.f("ck_roles_scope"), "roles", "scope IN ('tenant', 'platform')")
    op.create_unique_constraint(op.f("uq_roles_code_scope"), "roles", ["code", "scope"])
    op.execute("UPDATE roles SET code = 'company_admin', name = 'Company Admin' WHERE code = 'super_admin'")
    sync_catalogue(conn, **CATALOGUE)

    # --- memberships replace users.organisation_id / role_id / employee_id -----------------
    op.create_table(
        "tenant_memberships",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=40), nullable=False),
        sa.Column("role_scope", sa.String(length=20), server_default="tenant", nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("role_scope = 'tenant'", name=op.f("ck_tenant_memberships_role_scope")),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_tenant_memberships_status")),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_tenant_memberships_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["role", "role_scope"],
            ["roles.code", "roles.scope"],
            name="fk_tenant_memberships_role",
            onupdate="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_tenant_memberships_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_tenant_memberships_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_tenant_memberships")),
        sa.UniqueConstraint("tenant_id", "employee_id", name=op.f("uq_tenant_memberships_tenant_id_employee_id")),
        sa.UniqueConstraint("tenant_id", "user_id", name=op.f("uq_tenant_memberships_tenant_id_user_id")),
    )
    op.create_index(op.f("ix_tenant_memberships_tenant_id"), "tenant_memberships", ["tenant_id"])
    op.create_index(op.f("ix_tenant_memberships_user_id"), "tenant_memberships", ["user_id"])
    op.execute(
        "INSERT INTO tenant_memberships (id, tenant_id, user_id, role, employee_id, status, created_at) "
        "SELECT gen_random_uuid(), u.organisation_id, u.id, r.code, u.employee_id, "
        "CASE WHEN u.is_active THEN 'active' ELSE 'inactive' END, u.created_at "
        "FROM users u JOIN roles r ON r.id = u.role_id"
    )

    op.create_table(
        "platform_memberships",
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("role", sa.String(length=40), nullable=False),
        sa.Column("role_scope", sa.String(length=20), server_default="platform", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("role_scope = 'platform'", name=op.f("ck_platform_memberships_role_scope")),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_platform_memberships_status")),
        sa.ForeignKeyConstraint(
            ["role", "role_scope"],
            ["roles.code", "roles.scope"],
            name="fk_platform_memberships_role",
            onupdate="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_platform_memberships_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_memberships")),
        sa.UniqueConstraint("user_id", name=op.f("uq_platform_memberships_user_id")),
    )

    # Sessions are bound to the tenant they were started in.
    op.add_column("refresh_tokens", sa.Column("tenant_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_refresh_tokens_tenant_id_tenants"),
        "refresh_tokens",
        "tenants",
        ["tenant_id"],
        ["id"],
        ondelete="CASCADE",
    )
    op.execute("UPDATE refresh_tokens rt SET tenant_id = u.organisation_id FROM users u WHERE u.id = rt.user_id")

    # --- users: identity only -------------------------------------------------------------
    op.add_column("users", sa.Column("normalized_email", sa.String(length=255), nullable=True))
    op.add_column("users", sa.Column("full_name", sa.String(length=200), nullable=True))
    op.add_column("users", sa.Column("status", sa.String(length=20), server_default="active", nullable=False))
    op.add_column("users", sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True))
    # Existing logins were provisioned by administrators, so their e-mail counts as verified.
    op.execute(
        "UPDATE users u SET normalized_email = lower(trim(u.email)), email_verified_at = u.created_at, "
        "full_name = COALESCE((SELECT e.first_name || ' ' || e.last_name FROM employees e WHERE e.id = u.employee_id), "
        "split_part(u.email, '@', 1))"
    )
    op.alter_column("users", "normalized_email", nullable=False)
    op.alter_column("users", "full_name", nullable=False)
    op.create_unique_constraint(op.f("uq_users_normalized_email"), "users", ["normalized_email"])
    op.create_check_constraint(op.f("ck_users_status"), "users", "status IN ('active', 'disabled')")
    op.drop_constraint(op.f("uq_users_email"), "users", type_="unique")
    op.drop_constraint(op.f("fk_users_employee_id_employees"), "users", type_="foreignkey")
    op.drop_constraint(op.f("fk_users_role_id_roles"), "users", type_="foreignkey")
    op.drop_constraint(op.f("fk_users_tenant_id_tenants"), "users", type_="foreignkey")
    op.drop_index("ix_users_tenant_id", table_name="users")
    for column in ("organisation_id", "role_id", "employee_id", "is_active"):
        op.drop_column("users", column)

    # --- one-time tokens ------------------------------------------------------------------
    for table in ("password_reset_tokens", "email_verification_tokens"):
        op.create_table(
            table,
            sa.Column("user_id", sa.Uuid(), nullable=False),
            sa.Column("token_hash", sa.String(length=64), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
            sa.Column("id", sa.Uuid(), nullable=False),
            sa.ForeignKeyConstraint(
                ["user_id"], ["users.id"], name=op.f(f"fk_{table}_user_id_users"), ondelete="CASCADE"
            ),
            sa.PrimaryKeyConstraint("id", name=op.f(f"pk_{table}")),
            sa.UniqueConstraint("token_hash", name=op.f(f"uq_{table}_token_hash")),
        )
        op.create_index(op.f(f"ix_{table}_user_id"), table, ["user_id"])

    # --- audit_logs: platform events have no tenant ----------------------------------------
    op.alter_column("audit_logs", "tenant_id", nullable=True)
    op.alter_column("audit_logs", "entity_type", new_column_name="resource_type")
    op.alter_column("audit_logs", "entity_id", new_column_name="resource_id")
    op.alter_column("audit_logs", "changes", new_column_name="metadata")
    op.create_index("ix_audit_logs_created", "audit_logs", ["created_at"])


def downgrade() -> None:
    # Users may now belong to several companies and platform roles exist, neither of which
    # the 0002 schema can represent. Restore a pre-upgrade backup to go back.
    raise NotImplementedError("0003 is irreversible; restore the database from a backup taken before upgrading")
