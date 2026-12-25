"""strength plan: onboarding templates, e-signature, travel, assets, surveys, reports,
reminders, attendance verification, SSO and mobile OTP

Phase 7. Adds versioned onboarding/offboarding templates (checklists remember the version they
were generated from; tasks get a category, a document to collect and a unique source key),
e-signature configuration, requests, recipients and status history, idempotent webhook event
records, travel requests and attachments, assets with an insert-only event history and at most
one open assignment per asset, surveys with anonymous or identifiable responses, saved reports
and report runs, reminder rules, attendance verification (policy, geofences, consents,
exemptions, per-punch records), OIDC configuration, login states and linked identities, OTP
challenges and verified phone numbers, plus e-mail retry columns on notifications.

Registers the Strength-plan features (granted to every plan version that grants people
analytics, i.e. Strength and above), marks the existing geofencing and people-analytics
features implemented, and adds the Phase 7 permissions.

Revision ID: 0009
Revises: 0008
Create Date: 2026-10-27 20:00:00
"""

import runpy
import uuid
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rbac_sync import sync_catalogue

revision: str = "0009"
down_revision: str | None = "0008"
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
                "reminders:manage",
                "reports:export",
                "reports:read",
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
                "reminders:manage",
                "reports:export",
                "reports:read",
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
                "profile:correction:request",
                "profile:correction:review",
                "recognition:create",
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

PREVIOUS_CATALOGUE = runpy.run_path(str(Path(__file__).with_name("20261026_0008_employee_self_service.py")))[
    "CATALOGUE"
]

NEW = [
    (
        "strength.advanced_onboarding",
        "Onboarding templates",
        "strength",
        "Versioned onboarding/offboarding templates, conditional tasks and progress dashboards",
    ),
    (
        "strength.esignature",
        "E-signature",
        "strength",
        "Send employee documents for signature through a configured provider",
    ),
    ("strength.travel_desk", "Travel desk", "strength", "Travel requests and approvals"),
    ("strength.asset_tracking", "Asset tracking", "strength", "Company assets, assignments, transfers and returns"),
    ("strength.employee_timeline", "Employee timeline", "strength", "One timeline of an employee's recorded events"),
    ("strength.exit_surveys", "Exit surveys", "strength", "Exit surveys for offboarding"),
    (
        "strength.advanced_reports",
        "Advanced reports",
        "strength",
        "Report library with filters, saved reports, schedules and run history",
    ),
    (
        "strength.advanced_notifications",
        "Reminder rules",
        "strength",
        "Configurable reminders for tasks, approvals, documents, assets and surveys",
    ),
    (
        "strength.selfie_attendance",
        "Selfie clock-in",
        "strength",
        "Photo with clock-in for manual review (no face recognition)",
    ),
    ("strength.sso", "Single sign-on", "strength", "OpenID Connect sign-in"),
    ("strength.mobile_otp", "Mobile OTP", "strength", "Mobile number verification and sign-in with an SMS code"),
    ("strength.employee_pulse", "Pulse surveys", "strength", "Short recurring pulse surveys"),
    (
        "strength.employee_surveys",
        "Employee surveys",
        "strength",
        "Engagement surveys with anonymous or named responses",
    ),
]

# Existing catalogue entries that become implemented: (key, description now, description before).
IMPLEMENTED = [
    (
        "attendance.geofencing",
        "Location check at clock-in against company work-location geofences",
        "Location-restricted check-in",
    ),
    (
        "analytics.people_analytics",
        "Aggregated headcount, movement, tenure, leave, attendance and asset analytics",
        "Advanced workforce analytics",
    ),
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
    for key, description, _ in IMPLEMENTED:
        conn.execute(features.update().where(features.c.key == key).values(implemented=True, description=description))
    conn.execute(
        sa.text(
            "INSERT INTO plan_features (plan_version_id, feature_id) "
            "SELECT pf.plan_version_id, f.id FROM plan_features pf "
            "JOIN features base ON base.id = pf.feature_id AND base.key = 'analytics.people_analytics' "
            "CROSS JOIN features f WHERE f.key = ANY(:keys) "
            "ON CONFLICT DO NOTHING"
        ),
        {"keys": [k for k, _, _, _ in NEW]},
    )


def _catalogue_down(conn: sa.Connection) -> None:
    keys = [k for k, _, _, _ in NEW]
    conn.execute(
        sa.text("DELETE FROM plan_features WHERE feature_id IN (SELECT id FROM features WHERE key = ANY(:k))"),
        {"k": keys},
    )
    conn.execute(sa.text("DELETE FROM features WHERE key = ANY(:k)"), {"k": keys})
    for key, _, before in IMPLEMENTED:
        conn.execute(
            sa.text("UPDATE features SET implemented = false, description = :d WHERE key = :k"), {"k": key, "d": before}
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
        "asset_categories",
        sa.Column("name", sa.String(length=80), nullable=False),
        sa.Column("code", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_asset_categories_status")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_asset_categories_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_asset_categories")),
        sa.UniqueConstraint("tenant_id", "code", name=op.f("uq_asset_categories_tenant_id_code")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_asset_categories_tenant_id_name")),
    )
    op.create_index(op.f("ix_asset_categories_tenant_id"), "asset_categories", ["tenant_id"], unique=False)
    op.create_table(
        "attendance_verification_consents",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=False),
        sa.Column("policy_version", sa.Integer(), nullable=False),
        sa.Column("given_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("withdrawn_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('selfie', 'location')", name=op.f("ck_attendance_verification_consents_kind")),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_attendance_verification_consents_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name=op.f("fk_attendance_verification_consents_user_id_users"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attendance_verification_consents")),
    )
    op.create_index(
        "uq_attendance_verification_consents_active",
        "attendance_verification_consents",
        ["tenant_id", "user_id", "kind"],
        unique=True,
        postgresql_where=sa.text("withdrawn_at IS NULL"),
    )
    op.create_table(
        "attendance_verification_policies",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("selfie_mode", sa.String(length=10), server_default="off", nullable=False),
        sa.Column("location_mode", sa.String(length=10), server_default="off", nullable=False),
        sa.Column("outside_action", sa.String(length=10), server_default="flag", nullable=False),
        sa.Column("max_accuracy_m", sa.Integer(), server_default="150", nullable=False),
        sa.Column("selfie_retention_days", sa.Integer(), server_default="30", nullable=False),
        sa.Column("location_retention_days", sa.Integer(), server_default="90", nullable=False),
        sa.Column("consent_version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("purpose_text", sa.String(length=1000), server_default="", nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "location_mode IN ('off', 'optional', 'required')",
            name=op.f("ck_attendance_verification_policies_location_mode"),
        ),
        sa.CheckConstraint(
            "outside_action IN ('flag', 'block')", name=op.f("ck_attendance_verification_policies_outside_action")
        ),
        sa.CheckConstraint(
            "selfie_mode IN ('off', 'optional', 'required')",
            name=op.f("ck_attendance_verification_policies_selfie_mode"),
        ),
        sa.CheckConstraint(
            "location_retention_days BETWEEN 1 AND 365",
            name=op.f("ck_attendance_verification_policies_location_retention"),
        ),
        sa.CheckConstraint(
            "max_accuracy_m BETWEEN 10 AND 5000", name=op.f("ck_attendance_verification_policies_accuracy")
        ),
        sa.CheckConstraint(
            "selfie_retention_days BETWEEN 1 AND 365", name=op.f("ck_attendance_verification_policies_selfie_retention")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_attendance_verification_policies_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_attendance_verification_policies_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_attendance_verification_policies")),
    )
    op.create_table(
        "esignature_configs",
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="configured", nullable=False),
        sa.Column("account_id", sa.String(length=200), nullable=True),
        sa.Column("api_key_encrypted", sa.Text(), nullable=True),
        sa.Column("webhook_secret_encrypted", sa.Text(), nullable=True),
        sa.Column("last_test_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_test_ok", sa.Boolean(), nullable=True),
        sa.Column("last_test_message", sa.String(length=300), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('unconfigured', 'configured', 'active', 'disabled')", name=op.f("ck_esignature_configs_status")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_esignature_configs_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_esignature_configs_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_esignature_configs")),
        sa.UniqueConstraint("tenant_id", name=op.f("uq_esignature_configs_tenant_id")),
    )
    op.create_index(op.f("ix_esignature_configs_tenant_id"), "esignature_configs", ["tenant_id"], unique=False)
    op.create_table(
        "integration_webhook_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("integration", sa.String(length=30), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("event_id", sa.String(length=200), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("event_type", sa.String(length=60), nullable=False),
        sa.Column("outcome", sa.String(length=30), nullable=False),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_integration_webhook_events_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_integration_webhook_events")),
        sa.UniqueConstraint(
            "integration",
            "provider",
            "event_id",
            name=op.f("uq_integration_webhook_events_integration_provider_event_id"),
        ),
    )
    op.create_table(
        "otp_challenges",
        sa.Column("purpose", sa.String(length=30), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("phone_e164", sa.String(length=20), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivery_status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("provider_message_id", sa.String(length=200), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("purpose IN ('phone_verification', 'login')", name=op.f("ck_otp_challenges_purpose")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_otp_challenges_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_otp_challenges_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_otp_challenges")),
    )
    op.create_index("ix_otp_challenges_phone", "otp_challenges", ["phone_e164", "created_at"], unique=False)
    op.create_table(
        "reminder_rules",
        sa.Column("kind", sa.String(length=30), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("days_before", sa.Integer(), nullable=False),
        sa.Column("repeat_every_days", sa.Integer(), nullable=True),
        sa.Column("max_reminders", sa.Integer(), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("last_run_on", sa.Date(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "kind IN ('onboarding_task_due', 'pending_approvals', 'document_expiry', 'asset_return_due', 'survey_due', 'travel_upcoming')",
            name=op.f("ck_reminder_rules_kind"),
        ),
        sa.CheckConstraint("days_before BETWEEN 0 AND 60", name=op.f("ck_reminder_rules_days_before")),
        sa.CheckConstraint("max_reminders BETWEEN 1 AND 10", name=op.f("ck_reminder_rules_max_reminders")),
        sa.CheckConstraint(
            "repeat_every_days IS NULL OR repeat_every_days BETWEEN 1 AND 30", name=op.f("ck_reminder_rules_repeat")
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_reminder_rules_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_reminder_rules_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reminder_rules")),
        sa.UniqueConstraint("tenant_id", "kind", name=op.f("uq_reminder_rules_tenant_id_kind")),
    )
    op.create_index(op.f("ix_reminder_rules_tenant_id"), "reminder_rules", ["tenant_id"], unique=False)
    op.create_table(
        "saved_reports",
        sa.Column("owner_user_id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("report_key", sa.String(length=60), nullable=False),
        sa.Column("filters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("schedule", sa.String(length=20), server_default="none", nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "schedule IN ('none', 'daily', 'weekly', 'monthly')", name=op.f("ck_saved_reports_schedule")
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"], ["users.id"], name=op.f("fk_saved_reports_owner_user_id_users"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_saved_reports_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_saved_reports")),
        sa.UniqueConstraint(
            "tenant_id", "owner_user_id", "name", name=op.f("uq_saved_reports_tenant_id_owner_user_id_name")
        ),
    )
    op.create_index(
        "ix_saved_reports_due",
        "saved_reports",
        ["next_run_at"],
        unique=False,
        postgresql_where=sa.text("schedule <> 'none'"),
    )
    op.create_index(op.f("ix_saved_reports_tenant_id"), "saved_reports", ["tenant_id"], unique=False)
    op.create_table(
        "sso_configs",
        sa.Column("protocol", sa.String(length=10), server_default="oidc", nullable=False),
        sa.Column("display_name", sa.String(length=80), nullable=False),
        sa.Column("issuer", sa.String(length=300), nullable=False),
        sa.Column("client_id", sa.String(length=300), nullable=False),
        sa.Column("client_secret_encrypted", sa.Text(), nullable=True),
        sa.Column("scopes", sa.String(length=200), nullable=False),
        sa.Column("authorization_endpoint", sa.String(length=500), nullable=True),
        sa.Column("token_endpoint", sa.String(length=500), nullable=True),
        sa.Column("jwks_uri", sa.String(length=500), nullable=True),
        sa.Column("link_by_verified_email", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("status", sa.String(length=20), server_default="draft", nullable=False),
        sa.Column("last_test_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_test_message", sa.String(length=300), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("protocol = 'oidc'", name=op.f("ck_sso_configs_protocol")),
        sa.CheckConstraint("status IN ('draft', 'tested', 'active', 'disabled')", name=op.f("ck_sso_configs_status")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_sso_configs_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_sso_configs_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sso_configs")),
        sa.UniqueConstraint("tenant_id", name=op.f("uq_sso_configs_tenant_id")),
    )
    op.create_index(op.f("ix_sso_configs_tenant_id"), "sso_configs", ["tenant_id"], unique=False)
    op.create_table(
        "sso_login_states",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("state_hash", sa.String(length=64), nullable=False),
        sa.Column("nonce", sa.String(length=100), nullable=False),
        sa.Column("code_verifier", sa.String(length=128), nullable=False),
        sa.Column("mode", sa.String(length=10), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("mode IN ('login', 'test', 'link')", name=op.f("ck_sso_login_states_mode")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_sso_login_states_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_sso_login_states_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_sso_login_states")),
        sa.UniqueConstraint("state_hash", name=op.f("uq_sso_login_states_state_hash")),
    )
    op.create_index(op.f("ix_sso_login_states_tenant_id"), "sso_login_states", ["tenant_id"], unique=False)
    op.create_table(
        "surveys",
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("anonymous", sa.Boolean(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="draft", nullable=False),
        sa.Column("audience", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("opens_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closes_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("response_days", sa.Integer(), nullable=True),
        sa.Column("min_group_size", sa.Integer(), server_default="5", nullable=False),
        sa.Column("retention_days", sa.Integer(), nullable=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('exit', 'pulse', 'engagement')", name=op.f("ck_surveys_kind")),
        sa.CheckConstraint("status IN ('draft', 'open', 'closed', 'archived')", name=op.f("ck_surveys_status")),
        sa.CheckConstraint(
            "closes_at IS NULL OR opens_at IS NULL OR closes_at > opens_at", name=op.f("ck_surveys_window")
        ),
        sa.CheckConstraint("min_group_size BETWEEN 3 AND 100", name=op.f("ck_surveys_min_group")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_surveys_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_surveys_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_surveys")),
    )
    op.create_index(op.f("ix_surveys_tenant_id"), "surveys", ["tenant_id"], unique=False)
    op.create_index("ix_surveys_tenant_kind", "surveys", ["tenant_id", "kind", "status"], unique=False)
    op.create_table(
        "tenant_auth_settings",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("otp_login_enabled", sa.Boolean(), server_default="false", nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_tenant_auth_settings_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_tenant_auth_settings_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("tenant_id", name=op.f("pk_tenant_auth_settings")),
    )
    op.create_table(
        "user_identities",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("issuer", sa.String(length=300), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("email_at_link", sa.String(length=255), nullable=True),
        sa.Column("linked_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_user_identities_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_user_identities_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_user_identities")),
        sa.UniqueConstraint("tenant_id", "issuer", "subject", name=op.f("uq_user_identities_tenant_id_issuer_subject")),
        sa.UniqueConstraint("tenant_id", "user_id", "issuer", name=op.f("uq_user_identities_tenant_id_user_id_issuer")),
    )
    op.create_index(op.f("ix_user_identities_user_id"), "user_identities", ["user_id"], unique=False)
    op.create_table(
        "assets",
        sa.Column("asset_tag", sa.String(length=40), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("make", sa.String(length=80), nullable=True),
        sa.Column("model", sa.String(length=120), nullable=True),
        sa.Column("serial_number", sa.String(length=120), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="available", nullable=False),
        sa.Column("condition", sa.String(length=20), server_default="good", nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("purchase_date", sa.Date(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("condition IN ('new', 'good', 'fair', 'poor', 'damaged')", name=op.f("ck_assets_condition")),
        sa.CheckConstraint(
            "status IN ('available', 'assigned', 'in_maintenance', 'lost', 'retired')", name=op.f("ck_assets_status")
        ),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["asset_categories.id"],
            name=op.f("fk_assets_category_id_asset_categories"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_assets_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["location_id"], ["locations.id"], name=op.f("fk_assets_location_id_locations"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_assets_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_assets")),
    )
    op.create_index(op.f("ix_assets_tenant_id"), "assets", ["tenant_id"], unique=False)
    op.create_index("ix_assets_tenant_status", "assets", ["tenant_id", "status", "category_id"], unique=False)
    op.create_index(
        "uq_assets_serial",
        "assets",
        ["tenant_id", sa.literal_column("lower(serial_number)")],
        unique=True,
        postgresql_where=sa.text("serial_number IS NOT NULL"),
    )
    op.create_index("uq_assets_tag", "assets", ["tenant_id", sa.literal_column("lower(asset_tag)")], unique=True)
    op.create_table(
        "onboarding_templates",
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("description", sa.String(length=500), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("department_id", sa.Uuid(), nullable=True),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("designation_id", sa.Uuid(), nullable=True),
        sa.Column("employment_type", sa.String(length=20), nullable=True),
        sa.Column("current_version_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("kind IN ('onboarding', 'offboarding')", name=op.f("ck_onboarding_templates_kind")),
        sa.CheckConstraint("status IN ('active', 'archived')", name=op.f("ck_onboarding_templates_status")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_onboarding_templates_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["department_id"],
            ["departments.id"],
            name=op.f("fk_onboarding_templates_department_id_departments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["designation_id"],
            ["designations.id"],
            name=op.f("fk_onboarding_templates_designation_id_designations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["location_id"],
            ["locations.id"],
            name=op.f("fk_onboarding_templates_location_id_locations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_onboarding_templates_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_onboarding_templates")),
        sa.UniqueConstraint("tenant_id", "kind", "name", name=op.f("uq_onboarding_templates_tenant_id_kind_name")),
    )
    op.create_index(op.f("ix_onboarding_templates_tenant_id"), "onboarding_templates", ["tenant_id"], unique=False)
    op.create_index(
        "ix_onboarding_templates_tenant_kind", "onboarding_templates", ["tenant_id", "kind", "status"], unique=False
    )
    op.create_table(
        "report_runs",
        sa.Column("saved_report_id", sa.Uuid(), nullable=True),
        sa.Column("report_key", sa.String(length=60), nullable=False),
        sa.Column("filters", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("trigger", sa.String(length=20), nullable=False),
        sa.Column("scheduled_for", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="queued", nullable=False),
        sa.Column("requested_by", sa.Uuid(), nullable=True),
        sa.Column("row_count", sa.Integer(), nullable=True),
        sa.Column("file_id", sa.Uuid(), nullable=True),
        sa.Column("error", sa.String(length=300), nullable=True),
        sa.Column("attempts", sa.Integer(), server_default="0", nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('queued', 'running', 'succeeded', 'failed', 'expired')", name=op.f("ck_report_runs_status")
        ),
        sa.CheckConstraint("trigger IN ('manual', 'schedule')", name=op.f("ck_report_runs_trigger")),
        sa.ForeignKeyConstraint(
            ["file_id"], ["stored_files.id"], name=op.f("fk_report_runs_file_id_stored_files"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["requested_by"], ["users.id"], name=op.f("fk_report_runs_requested_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["saved_report_id"],
            ["saved_reports.id"],
            name=op.f("fk_report_runs_saved_report_id_saved_reports"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_report_runs_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_report_runs")),
    )
    op.create_index(
        "ix_report_runs_queue",
        "report_runs",
        ["status", "created_at"],
        unique=False,
        postgresql_where=sa.text("status = 'queued'"),
    )
    op.create_index("ix_report_runs_tenant", "report_runs", ["tenant_id", "requested_by", "created_at"], unique=False)
    op.create_index(op.f("ix_report_runs_tenant_id"), "report_runs", ["tenant_id"], unique=False)
    op.create_index(
        "uq_report_runs_schedule",
        "report_runs",
        ["saved_report_id", "scheduled_for"],
        unique=True,
        postgresql_where=sa.text("scheduled_for IS NOT NULL"),
    )
    op.create_table(
        "survey_questions",
        sa.Column("survey_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("text", sa.String(length=500), nullable=False),
        sa.Column("type", sa.String(length=20), nullable=False),
        sa.Column("options", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("required", sa.Boolean(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "type IN ('rating', 'scale_10', 'single_choice', 'multi_choice', 'yes_no', 'text')",
            name=op.f("ck_survey_questions_type"),
        ),
        sa.ForeignKeyConstraint(
            ["survey_id"], ["surveys.id"], name=op.f("fk_survey_questions_survey_id_surveys"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_survey_questions_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_survey_questions")),
        sa.UniqueConstraint("survey_id", "position", name=op.f("uq_survey_questions_survey_id_position")),
    )
    op.create_index(op.f("ix_survey_questions_tenant_id"), "survey_questions", ["tenant_id"], unique=False)
    op.create_table(
        "work_location_geofences",
        sa.Column("name", sa.String(length=120), nullable=False),
        sa.Column("location_id", sa.Uuid(), nullable=True),
        sa.Column("latitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("longitude", sa.Numeric(precision=9, scale=6), nullable=False),
        sa.Column("radius_m", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="active", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("status IN ('active', 'inactive')", name=op.f("ck_work_location_geofences_status")),
        sa.CheckConstraint("latitude BETWEEN -90 AND 90", name=op.f("ck_work_location_geofences_latitude")),
        sa.CheckConstraint("longitude BETWEEN -180 AND 180", name=op.f("ck_work_location_geofences_longitude")),
        sa.CheckConstraint("radius_m BETWEEN 20 AND 5000", name=op.f("ck_work_location_geofences_radius")),
        sa.ForeignKeyConstraint(
            ["location_id"],
            ["locations.id"],
            name=op.f("fk_work_location_geofences_location_id_locations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_work_location_geofences_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_work_location_geofences")),
        sa.UniqueConstraint("tenant_id", "name", name=op.f("uq_work_location_geofences_tenant_id_name")),
    )
    op.create_index(
        op.f("ix_work_location_geofences_tenant_id"), "work_location_geofences", ["tenant_id"], unique=False
    )
    op.create_table(
        "asset_assignments",
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("assigned_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("assigned_by", sa.Uuid(), nullable=True),
        sa.Column("expected_return_date", sa.Date(), nullable=True),
        sa.Column("condition_at_assignment", sa.String(length=20), nullable=False),
        sa.Column("assignment_notes", sa.String(length=1000), nullable=True),
        sa.Column("returned_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("received_by", sa.Uuid(), nullable=True),
        sa.Column("condition_at_return", sa.String(length=20), nullable=True),
        sa.Column("return_notes", sa.String(length=1000), nullable=True),
        sa.Column("end_reason", sa.String(length=20), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "condition_at_assignment IN ('new', 'good', 'fair', 'poor', 'damaged')",
            name=op.f("ck_asset_assignments_condition_out"),
        ),
        sa.CheckConstraint(
            "condition_at_return IS NULL OR condition_at_return IN ('new', 'good', 'fair', 'poor', 'damaged')",
            name=op.f("ck_asset_assignments_condition_in"),
        ),
        sa.CheckConstraint(
            "end_reason IS NULL OR end_reason IN ('returned', 'transferred', 'lost', 'retired')",
            name=op.f("ck_asset_assignments_end_reason"),
        ),
        sa.CheckConstraint("(returned_at IS NULL) = (end_reason IS NULL)", name=op.f("ck_asset_assignments_closed")),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["assets.id"], name=op.f("fk_asset_assignments_asset_id_assets"), ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by"], ["users.id"], name=op.f("fk_asset_assignments_assigned_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_asset_assignments_employee_id_employees"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["received_by"], ["users.id"], name=op.f("fk_asset_assignments_received_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_asset_assignments_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_asset_assignments")),
    )
    op.create_index(
        "ix_asset_assignments_due",
        "asset_assignments",
        ["tenant_id", "expected_return_date"],
        unique=False,
        postgresql_where=sa.text("returned_at IS NULL AND expected_return_date IS NOT NULL"),
    )
    op.create_index(
        "ix_asset_assignments_employee", "asset_assignments", ["tenant_id", "employee_id", "assigned_at"], unique=False
    )
    op.create_index(op.f("ix_asset_assignments_tenant_id"), "asset_assignments", ["tenant_id"], unique=False)
    op.create_index(
        "uq_asset_assignments_open",
        "asset_assignments",
        ["asset_id"],
        unique=True,
        postgresql_where=sa.text("returned_at IS NULL"),
    )
    op.create_table(
        "attendance_verification_exemptions",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("reason", sa.String(length=500), nullable=False),
        sa.Column("valid_until", sa.Date(), nullable=True),
        sa.Column("granted_by", sa.Uuid(), nullable=True),
        sa.Column("granted_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_attendance_verification_exemptions_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["granted_by"],
            ["users.id"],
            name=op.f("fk_attendance_verification_exemptions_granted_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["revoked_by"],
            ["users.id"],
            name=op.f("fk_attendance_verification_exemptions_revoked_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_attendance_verification_exemptions_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attendance_verification_exemptions")),
    )
    op.create_index(
        op.f("ix_attendance_verification_exemptions_tenant_id"),
        "attendance_verification_exemptions",
        ["tenant_id"],
        unique=False,
    )
    op.create_index(
        "uq_attendance_verification_exemptions_active",
        "attendance_verification_exemptions",
        ["employee_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.create_table(
        "onboarding_template_versions",
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("note", sa.String(length=300), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_onboarding_template_versions_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["template_id"],
            ["onboarding_templates.id"],
            name=op.f("fk_onboarding_template_versions_template_id_onboarding_templates"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_onboarding_template_versions_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_onboarding_template_versions")),
        sa.UniqueConstraint("template_id", "version", name=op.f("uq_onboarding_template_versions_template_id_version")),
    )
    op.create_index(
        op.f("ix_onboarding_template_versions_tenant_id"), "onboarding_template_versions", ["tenant_id"], unique=False
    )
    op.create_foreign_key(
        op.f("fk_onboarding_templates_current_version_id_onboarding_template_versions"),
        "onboarding_templates",
        "onboarding_template_versions",
        ["current_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_table(
        "travel_requests",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("purpose", sa.String(length=300), nullable=False),
        sa.Column("origin", sa.String(length=120), nullable=True),
        sa.Column("destination", sa.String(length=120), nullable=False),
        sa.Column("start_date", sa.Date(), nullable=False),
        sa.Column("end_date", sa.Date(), nullable=False),
        sa.Column("estimated_amount", sa.Numeric(precision=14, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=3), nullable=False),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="draft", nullable=False),
        sa.Column("submitted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_comment", sa.String(length=1000), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('draft', 'submitted', 'under_review', 'approved', 'rejected', 'cancelled', 'completed')",
            name=op.f("ck_travel_requests_status"),
        ),
        sa.CheckConstraint("end_date >= start_date", name=op.f("ck_travel_requests_dates")),
        sa.CheckConstraint("estimated_amount >= 0", name=op.f("ck_travel_requests_amount")),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_travel_requests_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_travel_requests_decided_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"], ["employees.id"], name=op.f("fk_travel_requests_employee_id_employees"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_travel_requests_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_travel_requests")),
    )
    op.create_index(
        "ix_travel_requests_employee", "travel_requests", ["tenant_id", "employee_id", "start_date"], unique=False
    )
    op.create_index("ix_travel_requests_status", "travel_requests", ["tenant_id", "status", "start_date"], unique=False)
    op.create_index(op.f("ix_travel_requests_tenant_id"), "travel_requests", ["tenant_id"], unique=False)
    op.create_table(
        "asset_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), nullable=False),
        sa.Column("event", sa.String(length=30), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("assignment_id", sa.Uuid(), nullable=True),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], name=op.f("fk_asset_events_actor_user_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["asset_id"], ["assets.id"], name=op.f("fk_asset_events_asset_id_assets"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["assignment_id"],
            ["asset_assignments.id"],
            name=op.f("fk_asset_events_assignment_id_asset_assignments"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"], ["employees.id"], name=op.f("fk_asset_events_employee_id_employees"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_asset_events_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_asset_events")),
    )
    op.create_index("ix_asset_events_asset", "asset_events", ["asset_id", "id"], unique=False)
    op.create_index(
        "ix_asset_events_employee", "asset_events", ["tenant_id", "employee_id", "occurred_at"], unique=False
    )
    op.create_table(
        "onboarding_template_tasks",
        sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("category", sa.String(length=20), nullable=False),
        sa.Column("owner_type", sa.String(length=20), nullable=False),
        sa.Column("owner_user_id", sa.Uuid(), nullable=True),
        sa.Column("due_offset_days", sa.Integer(), nullable=False),
        sa.Column("employee_visible", sa.Boolean(), nullable=False),
        sa.Column("document_category_id", sa.Uuid(), nullable=True),
        sa.Column("conditions", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "category IN ('hr', 'it', 'finance', 'facilities', 'manager', 'employee', 'compliance', 'other')",
            name=op.f("ck_onboarding_template_tasks_category"),
        ),
        sa.CheckConstraint(
            "owner_type <> 'user' OR owner_user_id IS NOT NULL", name=op.f("ck_onboarding_template_tasks_owner_user")
        ),
        sa.CheckConstraint(
            "owner_type IN ('employee', 'manager', 'record_creator', 'user')",
            name=op.f("ck_onboarding_template_tasks_owner_type"),
        ),
        sa.CheckConstraint(
            "due_offset_days BETWEEN -365 AND 365", name=op.f("ck_onboarding_template_tasks_due_offset")
        ),
        sa.ForeignKeyConstraint(
            ["document_category_id"],
            ["document_categories.id"],
            name=op.f("fk_onboarding_template_tasks_document_category_id_document_categories"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["owner_user_id"],
            ["users.id"],
            name=op.f("fk_onboarding_template_tasks_owner_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_onboarding_template_tasks_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["version_id"],
            ["onboarding_template_versions.id"],
            name=op.f("fk_onboarding_template_tasks_version_id_onboarding_template_versions"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_onboarding_template_tasks")),
    )
    op.create_index(
        op.f("ix_onboarding_template_tasks_tenant_id"), "onboarding_template_tasks", ["tenant_id"], unique=False
    )
    op.create_index(
        "ix_onboarding_template_tasks_version", "onboarding_template_tasks", ["version_id", "position"], unique=False
    )
    op.create_table(
        "signature_requests",
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("document_id", sa.Uuid(), nullable=False),
        sa.Column("document_sha256", sa.String(length=64), nullable=False),
        sa.Column("provider", sa.String(length=40), nullable=False),
        sa.Column("provider_request_id", sa.String(length=200), nullable=False),
        sa.Column("subject", sa.String(length=200), nullable=False),
        sa.Column("message", sa.String(length=1000), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="sent", nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("signed_document_id", sa.Uuid(), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint(
            "status IN ('sent', 'partially_signed', 'completed', 'declined', 'expired', 'cancelled', 'failed')",
            name=op.f("ck_signature_requests_status"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_signature_requests_created_by_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["document_id"],
            ["employee_documents.id"],
            name=op.f("fk_signature_requests_document_id_employee_documents"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_signature_requests_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["signed_document_id"],
            ["employee_documents.id"],
            name=op.f("fk_signature_requests_signed_document_id_employee_documents"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_signature_requests_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_signature_requests")),
        sa.UniqueConstraint(
            "provider", "provider_request_id", name=op.f("uq_signature_requests_provider_provider_request_id")
        ),
    )
    op.create_index("ix_signature_requests_employee", "signature_requests", ["tenant_id", "employee_id"], unique=False)
    op.create_index(
        "ix_signature_requests_tenant", "signature_requests", ["tenant_id", "status", "created_at"], unique=False
    )
    op.create_index(op.f("ix_signature_requests_tenant_id"), "signature_requests", ["tenant_id"], unique=False)
    op.create_table(
        "travel_attachments",
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("file_id", sa.Uuid(), nullable=False),
        sa.Column("uploaded_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["file_id"],
            ["stored_files.id"],
            name=op.f("fk_travel_attachments_file_id_stored_files"),
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["travel_requests.id"],
            name=op.f("fk_travel_attachments_request_id_travel_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_travel_attachments_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["uploaded_by"], ["users.id"], name=op.f("fk_travel_attachments_uploaded_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_travel_attachments")),
    )
    op.create_index("ix_travel_attachments_request", "travel_attachments", ["request_id"], unique=False)
    op.create_index(op.f("ix_travel_attachments_tenant_id"), "travel_attachments", ["tenant_id"], unique=False)
    op.create_table(
        "attendance_verifications",
        sa.Column("punch_id", sa.BigInteger(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=False),
        sa.Column("location_result", sa.String(length=20), nullable=False),
        sa.Column("latitude", sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column("longitude", sa.Numeric(precision=9, scale=6), nullable=True),
        sa.Column("accuracy_m", sa.Integer(), nullable=True),
        sa.Column("distance_m", sa.Integer(), nullable=True),
        sa.Column("geofence_id", sa.Uuid(), nullable=True),
        sa.Column("location_error", sa.String(length=30), nullable=True),
        sa.Column("location_erased_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("selfie_result", sa.String(length=20), nullable=False),
        sa.Column("selfie_file_id", sa.Uuid(), nullable=True),
        sa.Column("review_status", sa.String(length=20), nullable=False),
        sa.Column("reviewed_by", sa.Uuid(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("review_note", sa.String(length=500), nullable=True),
        sa.Column("exempt", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "location_result IN ('not_requested', 'inside', 'outside', 'low_accuracy', 'unavailable', 'exempt')",
            name=op.f("ck_attendance_verifications_location_result"),
        ),
        sa.CheckConstraint(
            "review_status IN ('not_needed', 'pending', 'accepted', 'rejected')",
            name=op.f("ck_attendance_verifications_review_status"),
        ),
        sa.CheckConstraint(
            "selfie_result IN ('not_requested', 'captured', 'unavailable', 'exempt', 'erased')",
            name=op.f("ck_attendance_verifications_selfie_result"),
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_attendance_verifications_employee_id_employees"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["geofence_id"],
            ["work_location_geofences.id"],
            name=op.f("fk_attendance_verifications_geofence_id_work_location_geofences"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["punch_id"],
            ["attendance_punches.id"],
            name=op.f("fk_attendance_verifications_punch_id_attendance_punches"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by"],
            ["users.id"],
            name=op.f("fk_attendance_verifications_reviewed_by_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["selfie_file_id"],
            ["stored_files.id"],
            name=op.f("fk_attendance_verifications_selfie_file_id_stored_files"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_attendance_verifications_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_attendance_verifications")),
        sa.UniqueConstraint("punch_id", name=op.f("uq_attendance_verifications_punch_id")),
    )
    op.create_index(
        "ix_attendance_verifications_employee",
        "attendance_verifications",
        ["tenant_id", "employee_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_attendance_verifications_review",
        "attendance_verifications",
        ["tenant_id", "review_status", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_attendance_verifications_tenant_id"), "attendance_verifications", ["tenant_id"], unique=False
    )
    op.create_table(
        "signature_events",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("provider_event_id", sa.String(length=200), nullable=True),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("occurred_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], name=op.f("fk_signature_events_actor_user_id_users"), ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["signature_requests.id"],
            name=op.f("fk_signature_events_request_id_signature_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_signature_events_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_signature_events")),
    )
    op.create_index("ix_signature_events_request", "signature_events", ["request_id", "id"], unique=False)
    op.create_table(
        "signature_recipients",
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=True),
        sa.Column("provider_recipient_id", sa.String(length=200), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("signed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint("status IN ('pending', 'signed', 'declined')", name=op.f("ck_signature_recipients_status")),
        sa.ForeignKeyConstraint(
            ["request_id"],
            ["signature_requests.id"],
            name=op.f("fk_signature_recipients_request_id_signature_requests"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_signature_recipients_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_signature_recipients_user_id_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_signature_recipients")),
        sa.UniqueConstraint("request_id", "position", name=op.f("uq_signature_recipients_request_id_position")),
    )
    op.create_index(op.f("ix_signature_recipients_tenant_id"), "signature_recipients", ["tenant_id"], unique=False)
    op.create_table(
        "survey_invitations",
        sa.Column("survey_id", sa.Uuid(), nullable=False),
        sa.Column("user_id", sa.Uuid(), nullable=False),
        sa.Column("employee_id", sa.Uuid(), nullable=True),
        sa.Column("offboarding_record_id", sa.Uuid(), nullable=True),
        sa.Column("status", sa.String(length=20), server_default="pending", nullable=False),
        sa.Column("invited_on", sa.Date(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=True),
        sa.Column("completed_on", sa.Date(), nullable=True),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "status IN ('pending', 'completed', 'cancelled')", name=op.f("ck_survey_invitations_status")
        ),
        sa.ForeignKeyConstraint(
            ["employee_id"],
            ["employees.id"],
            name=op.f("fk_survey_invitations_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["offboarding_record_id"],
            ["offboarding_records.id"],
            name=op.f("fk_survey_invitations_offboarding_record_id_offboarding_records"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["survey_id"], ["surveys.id"], name=op.f("fk_survey_invitations_survey_id_surveys"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_survey_invitations_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["user_id"], ["users.id"], name=op.f("fk_survey_invitations_user_id_users"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_survey_invitations")),
    )
    op.create_index("ix_survey_invitations_survey", "survey_invitations", ["survey_id", "status"], unique=False)
    op.create_index(op.f("ix_survey_invitations_tenant_id"), "survey_invitations", ["tenant_id"], unique=False)
    op.create_index(
        "ix_survey_invitations_user", "survey_invitations", ["tenant_id", "user_id", "status"], unique=False
    )
    op.create_index("uq_survey_invitations_user", "survey_invitations", ["survey_id", "user_id"], unique=True)
    op.create_table(
        "survey_responses",
        sa.Column("survey_id", sa.Uuid(), nullable=False),
        sa.Column("anonymous", sa.Boolean(), nullable=False),
        sa.Column("invitation_id", sa.Uuid(), nullable=True),
        sa.Column("respondent_user_id", sa.Uuid(), nullable=True),
        sa.Column("respondent_employee_id", sa.Uuid(), nullable=True),
        sa.Column("submitted_on", sa.Date(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "(anonymous AND respondent_user_id IS NULL AND invitation_id IS NULL) OR (NOT anonymous AND respondent_user_id IS NOT NULL)",
            name=op.f("ck_survey_responses_privacy"),
        ),
        sa.ForeignKeyConstraint(
            ["invitation_id"],
            ["survey_invitations.id"],
            name=op.f("fk_survey_responses_invitation_id_survey_invitations"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["respondent_employee_id"],
            ["employees.id"],
            name=op.f("fk_survey_responses_respondent_employee_id_employees"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["respondent_user_id"],
            ["users.id"],
            name=op.f("fk_survey_responses_respondent_user_id_users"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["survey_id"], ["surveys.id"], name=op.f("fk_survey_responses_survey_id_surveys"), ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_survey_responses_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_survey_responses")),
    )
    op.create_index("ix_survey_responses_survey", "survey_responses", ["survey_id", "submitted_on"], unique=False)
    op.create_index(op.f("ix_survey_responses_tenant_id"), "survey_responses", ["tenant_id"], unique=False)
    op.create_index(
        "uq_survey_responses_invitation",
        "survey_responses",
        ["invitation_id"],
        unique=True,
        postgresql_where=sa.text("NOT anonymous"),
    )
    op.create_table(
        "survey_answers",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("response_id", sa.Uuid(), nullable=False),
        sa.Column("question_id", sa.Uuid(), nullable=False),
        sa.Column("number_value", sa.Integer(), nullable=True),
        sa.Column("text_value", sa.Text(), nullable=True),
        sa.Column("choice_values", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.ForeignKeyConstraint(
            ["question_id"],
            ["survey_questions.id"],
            name=op.f("fk_survey_answers_question_id_survey_questions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["response_id"],
            ["survey_responses.id"],
            name=op.f("fk_survey_answers_response_id_survey_responses"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_survey_answers_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_survey_answers")),
        sa.UniqueConstraint("response_id", "question_id", name=op.f("uq_survey_answers_response_id_question_id")),
    )
    op.create_index("ix_survey_answers_question", "survey_answers", ["question_id"], unique=False)
    op.add_column("notifications", sa.Column("email_attempts", sa.Integer(), server_default="0", nullable=False))
    op.add_column("notifications", sa.Column("email_next_attempt_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("offboarding_records", sa.Column("template_version_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_offboarding_records_template_version_id_onboarding_template_versions"),
        "offboarding_records",
        "onboarding_template_versions",
        ["template_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("offboarding_tasks", sa.Column("category", sa.String(length=20), nullable=True))
    op.add_column("offboarding_tasks", sa.Column("document_category_id", sa.Uuid(), nullable=True))
    op.add_column("offboarding_tasks", sa.Column("source_key", sa.String(length=80), nullable=True))
    op.create_index(
        "uq_offboarding_tasks_source",
        "offboarding_tasks",
        ["record_id", "source_key"],
        unique=True,
        postgresql_where=sa.text("source_key IS NOT NULL"),
    )
    op.create_foreign_key(
        op.f("fk_offboarding_tasks_document_category_id_document_categories"),
        "offboarding_tasks",
        "document_categories",
        ["document_category_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("onboarding_records", sa.Column("template_version_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_onboarding_records_template_version_id_onboarding_template_versions"),
        "onboarding_records",
        "onboarding_template_versions",
        ["template_version_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("onboarding_tasks", sa.Column("category", sa.String(length=20), nullable=True))
    op.add_column("onboarding_tasks", sa.Column("document_category_id", sa.Uuid(), nullable=True))
    op.add_column("onboarding_tasks", sa.Column("source_key", sa.String(length=80), nullable=True))
    op.create_index(
        "uq_onboarding_tasks_source",
        "onboarding_tasks",
        ["record_id", "source_key"],
        unique=True,
        postgresql_where=sa.text("source_key IS NOT NULL"),
    )
    op.create_foreign_key(
        op.f("fk_onboarding_tasks_document_category_id_document_categories"),
        "onboarding_tasks",
        "document_categories",
        ["document_category_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("users", sa.Column("phone_e164", sa.String(length=20), nullable=True))
    op.add_column("users", sa.Column("phone_verified_at", sa.DateTime(timezone=True), nullable=True))
    op.create_index(
        "uq_users_verified_phone",
        "users",
        ["phone_e164"],
        unique=True,
        postgresql_where=sa.text("phone_verified_at IS NOT NULL"),
    )
    # ### end Alembic commands ###
    _catalogue_up(op.get_bind())
    op.drop_constraint(op.f("ck_approval_records_subject_type"), "approval_records", type_="check")
    op.create_check_constraint(
        "subject_type",
        "approval_records",
        "subject_type IN ('attendance_correction', 'leave_request', 'overtime_request', "
        "'expense_claim', 'payroll_run', 'travel_request')",
    )


def downgrade() -> None:
    _catalogue_down(op.get_bind())
    op.execute("DELETE FROM approval_records WHERE subject_type = 'travel_request'")
    op.drop_constraint(op.f("ck_approval_records_subject_type"), "approval_records", type_="check")
    op.create_check_constraint(
        "subject_type",
        "approval_records",
        "subject_type IN ('attendance_correction', 'leave_request', 'overtime_request', "
        "'expense_claim', 'payroll_run')",
    )
    op.drop_constraint(
        op.f("fk_onboarding_templates_current_version_id_onboarding_template_versions"),
        "onboarding_templates",
        type_="foreignkey",
    )
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index(
        "uq_users_verified_phone", table_name="users", postgresql_where=sa.text("phone_verified_at IS NOT NULL")
    )
    op.drop_column("users", "phone_verified_at")
    op.drop_column("users", "phone_e164")
    op.drop_constraint(
        op.f("fk_onboarding_tasks_document_category_id_document_categories"), "onboarding_tasks", type_="foreignkey"
    )
    op.drop_index(
        "uq_onboarding_tasks_source", table_name="onboarding_tasks", postgresql_where=sa.text("source_key IS NOT NULL")
    )
    op.drop_column("onboarding_tasks", "source_key")
    op.drop_column("onboarding_tasks", "document_category_id")
    op.drop_column("onboarding_tasks", "category")
    op.drop_constraint(
        op.f("fk_onboarding_records_template_version_id_onboarding_template_versions"),
        "onboarding_records",
        type_="foreignkey",
    )
    op.drop_column("onboarding_records", "template_version_id")
    op.drop_constraint(
        op.f("fk_offboarding_tasks_document_category_id_document_categories"), "offboarding_tasks", type_="foreignkey"
    )
    op.drop_index(
        "uq_offboarding_tasks_source",
        table_name="offboarding_tasks",
        postgresql_where=sa.text("source_key IS NOT NULL"),
    )
    op.drop_column("offboarding_tasks", "source_key")
    op.drop_column("offboarding_tasks", "document_category_id")
    op.drop_column("offboarding_tasks", "category")
    op.drop_constraint(
        op.f("fk_offboarding_records_template_version_id_onboarding_template_versions"),
        "offboarding_records",
        type_="foreignkey",
    )
    op.drop_column("offboarding_records", "template_version_id")
    op.drop_column("notifications", "email_next_attempt_at")
    op.drop_column("notifications", "email_attempts")
    op.drop_index("ix_survey_answers_question", table_name="survey_answers")
    op.drop_table("survey_answers")
    op.drop_index(
        "uq_survey_responses_invitation", table_name="survey_responses", postgresql_where=sa.text("NOT anonymous")
    )
    op.drop_index(op.f("ix_survey_responses_tenant_id"), table_name="survey_responses")
    op.drop_index("ix_survey_responses_survey", table_name="survey_responses")
    op.drop_table("survey_responses")
    op.drop_index("uq_survey_invitations_user", table_name="survey_invitations")
    op.drop_index("ix_survey_invitations_user", table_name="survey_invitations")
    op.drop_index(op.f("ix_survey_invitations_tenant_id"), table_name="survey_invitations")
    op.drop_index("ix_survey_invitations_survey", table_name="survey_invitations")
    op.drop_table("survey_invitations")
    op.drop_index(op.f("ix_signature_recipients_tenant_id"), table_name="signature_recipients")
    op.drop_table("signature_recipients")
    op.drop_index("ix_signature_events_request", table_name="signature_events")
    op.drop_table("signature_events")
    op.drop_index(op.f("ix_attendance_verifications_tenant_id"), table_name="attendance_verifications")
    op.drop_index("ix_attendance_verifications_review", table_name="attendance_verifications")
    op.drop_index("ix_attendance_verifications_employee", table_name="attendance_verifications")
    op.drop_table("attendance_verifications")
    op.drop_index(op.f("ix_travel_attachments_tenant_id"), table_name="travel_attachments")
    op.drop_index("ix_travel_attachments_request", table_name="travel_attachments")
    op.drop_table("travel_attachments")
    op.drop_index(op.f("ix_signature_requests_tenant_id"), table_name="signature_requests")
    op.drop_index("ix_signature_requests_tenant", table_name="signature_requests")
    op.drop_index("ix_signature_requests_employee", table_name="signature_requests")
    op.drop_table("signature_requests")
    op.drop_index("ix_onboarding_template_tasks_version", table_name="onboarding_template_tasks")
    op.drop_index(op.f("ix_onboarding_template_tasks_tenant_id"), table_name="onboarding_template_tasks")
    op.drop_table("onboarding_template_tasks")
    op.drop_index("ix_asset_events_employee", table_name="asset_events")
    op.drop_index("ix_asset_events_asset", table_name="asset_events")
    op.drop_table("asset_events")
    op.drop_index(op.f("ix_travel_requests_tenant_id"), table_name="travel_requests")
    op.drop_index("ix_travel_requests_status", table_name="travel_requests")
    op.drop_index("ix_travel_requests_employee", table_name="travel_requests")
    op.drop_table("travel_requests")
    op.drop_index(op.f("ix_onboarding_template_versions_tenant_id"), table_name="onboarding_template_versions")
    op.drop_table("onboarding_template_versions")
    op.drop_index(
        "uq_attendance_verification_exemptions_active",
        table_name="attendance_verification_exemptions",
        postgresql_where=sa.text("revoked_at IS NULL"),
    )
    op.drop_index(
        op.f("ix_attendance_verification_exemptions_tenant_id"), table_name="attendance_verification_exemptions"
    )
    op.drop_table("attendance_verification_exemptions")
    op.drop_index(
        "uq_asset_assignments_open", table_name="asset_assignments", postgresql_where=sa.text("returned_at IS NULL")
    )
    op.drop_index(op.f("ix_asset_assignments_tenant_id"), table_name="asset_assignments")
    op.drop_index("ix_asset_assignments_employee", table_name="asset_assignments")
    op.drop_index(
        "ix_asset_assignments_due",
        table_name="asset_assignments",
        postgresql_where=sa.text("returned_at IS NULL AND expected_return_date IS NOT NULL"),
    )
    op.drop_table("asset_assignments")
    op.drop_index(op.f("ix_work_location_geofences_tenant_id"), table_name="work_location_geofences")
    op.drop_table("work_location_geofences")
    op.drop_index(op.f("ix_survey_questions_tenant_id"), table_name="survey_questions")
    op.drop_table("survey_questions")
    op.drop_index(
        "uq_report_runs_schedule", table_name="report_runs", postgresql_where=sa.text("scheduled_for IS NOT NULL")
    )
    op.drop_index(op.f("ix_report_runs_tenant_id"), table_name="report_runs")
    op.drop_index("ix_report_runs_tenant", table_name="report_runs")
    op.drop_index("ix_report_runs_queue", table_name="report_runs", postgresql_where=sa.text("status = 'queued'"))
    op.drop_table("report_runs")
    op.drop_index("ix_onboarding_templates_tenant_kind", table_name="onboarding_templates")
    op.drop_index(op.f("ix_onboarding_templates_tenant_id"), table_name="onboarding_templates")
    op.drop_table("onboarding_templates")
    op.drop_index("uq_assets_tag", table_name="assets")
    op.drop_index("uq_assets_serial", table_name="assets", postgresql_where=sa.text("serial_number IS NOT NULL"))
    op.drop_index("ix_assets_tenant_status", table_name="assets")
    op.drop_index(op.f("ix_assets_tenant_id"), table_name="assets")
    op.drop_table("assets")
    op.drop_index(op.f("ix_user_identities_user_id"), table_name="user_identities")
    op.drop_table("user_identities")
    op.drop_table("tenant_auth_settings")
    op.drop_index("ix_surveys_tenant_kind", table_name="surveys")
    op.drop_index(op.f("ix_surveys_tenant_id"), table_name="surveys")
    op.drop_table("surveys")
    op.drop_index(op.f("ix_sso_login_states_tenant_id"), table_name="sso_login_states")
    op.drop_table("sso_login_states")
    op.drop_index(op.f("ix_sso_configs_tenant_id"), table_name="sso_configs")
    op.drop_table("sso_configs")
    op.drop_index(op.f("ix_saved_reports_tenant_id"), table_name="saved_reports")
    op.drop_index("ix_saved_reports_due", table_name="saved_reports", postgresql_where=sa.text("schedule <> 'none'"))
    op.drop_table("saved_reports")
    op.drop_index(op.f("ix_reminder_rules_tenant_id"), table_name="reminder_rules")
    op.drop_table("reminder_rules")
    op.drop_index("ix_otp_challenges_phone", table_name="otp_challenges")
    op.drop_table("otp_challenges")
    op.drop_table("integration_webhook_events")
    op.drop_index(op.f("ix_esignature_configs_tenant_id"), table_name="esignature_configs")
    op.drop_table("esignature_configs")
    op.drop_table("attendance_verification_policies")
    op.drop_index(
        "uq_attendance_verification_consents_active",
        table_name="attendance_verification_consents",
        postgresql_where=sa.text("withdrawn_at IS NULL"),
    )
    op.drop_table("attendance_verification_consents")
    op.drop_index(op.f("ix_asset_categories_tenant_id"), table_name="asset_categories")
    op.drop_table("asset_categories")
    # ### end Alembic commands ###
