"""foundation roles and company settings

Renames the department_manager role to manager (keeping its id, so existing logins
keep their role), adds the finance role and org:settings:manage permission, and adds
company settings columns to organisations.

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-24 11:00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rbac_sync import sync_catalogue

# The RBAC catalogue as it was at this revision (frozen; later revisions change it).
_EMP = ["employees:read:self", "employees:update:self", "org:read"]
_PERMISSIONS = {
    "employees:read:all": "View every employee in the organisation",
    "employees:read:team": "View employees in the user's reporting line",
    "employees:read:self": "View the user's own employee record",
    "employees:create": "Create employees",
    "employees:update": "Update employee records",
    "employees:update:self": "Update own contact details",
    "employees:delete": "Archive employees",
    "employees:read:compensation": "View salary (CTC) of employees",
    "employees:update:compensation": "Change salary (CTC) of employees",
    "org:read": "View branches, departments and designations",
    "org:manage": "Manage branches, departments and designations",
    "org:settings:manage": "Change company settings (timezone, currency, jurisdiction, work week)",
    "users:manage": "Create login accounts, change roles and deactivate logins",
    "audit:read": "View the audit trail",
    "dashboard:org": "View organisation-wide workforce analytics",
    "dashboard:team": "View team analytics",
}
CATALOGUE = {
    "permissions": _PERMISSIONS,
    "roles": {
        "super_admin": ("Super Admin", list(_PERMISSIONS)),
        "hr_admin": (
            "HR Admin",
            _EMP + [
                "employees:read:all", "employees:create", "employees:update", "employees:delete",
                "employees:read:compensation", "employees:update:compensation", "org:manage", "users:manage",
                "audit:read", "dashboard:org",
            ],
        ),
        "hr_executive": ("HR Executive", _EMP + ["employees:read:all", "employees:create", "employees:update", "dashboard:org"]),
        "manager": ("Manager", _EMP + ["employees:read:team", "dashboard:team"]),
        "payroll_admin": ("Payroll Admin", _EMP + ["employees:read:all", "employees:read:compensation", "dashboard:org"]),
        "finance": ("Finance / Accounts", list(_EMP)),
        "employee": ("Employee", list(_EMP)),
    },
}

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Rename before syncing, otherwise the sync would create a second, empty manager role.
    op.execute("UPDATE roles SET code = 'manager', name = 'Manager' WHERE code = 'department_manager'")
    sync_catalogue(op.get_bind(), **CATALOGUE)

    op.add_column("organisations", sa.Column("legal_name", sa.String(length=200), nullable=True))
    op.add_column(
        "organisations", sa.Column("country_code", sa.String(length=2), server_default="IN", nullable=False)
    )
    op.add_column(
        "organisations", sa.Column("timezone", sa.String(length=64), server_default="Asia/Kolkata", nullable=False)
    )
    op.add_column(
        "organisations", sa.Column("default_currency", sa.String(length=3), server_default="INR", nullable=False)
    )
    op.add_column(
        "organisations",
        sa.Column("fiscal_year_start_month", sa.SmallInteger(), server_default="4", nullable=False),
    )
    op.add_column(
        "organisations",
        sa.Column(
            "work_week", postgresql.ARRAY(sa.SmallInteger()), server_default="{1,2,3,4,5}", nullable=False
        ),
    )
    op.create_check_constraint(
        op.f("ck_organisations_fiscal_month"), "organisations", "fiscal_year_start_month BETWEEN 1 AND 12"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_organisations_fiscal_month"), "organisations", type_="check")
    for column in ("work_week", "fiscal_year_start_month", "default_currency", "timezone", "country_code", "legal_name"):
        op.drop_column("organisations", column)

    # Users holding the finance role fall back to employee rather than losing their login.
    op.execute(
        "UPDATE users SET role_id = (SELECT id FROM roles WHERE code = 'employee') "
        "WHERE role_id = (SELECT id FROM roles WHERE code = 'finance')"
    )
    op.execute(
        "DELETE FROM permissions WHERE code = 'org:settings:manage'"
    )
    op.execute("DELETE FROM roles WHERE code = 'finance'")
    op.execute("UPDATE roles SET code = 'department_manager', name = 'Department Manager' WHERE code = 'manager'")
