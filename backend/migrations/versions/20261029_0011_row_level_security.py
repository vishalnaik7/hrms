"""row-level security: restricted application role and tenant isolation policies

Phase 9. Creates the ``hrms_app`` role (NOLOGIN here; ``python -m app.scripts.db_roles`` gives it a
login password from APP_DB_PASSWORD), grants it data access (no DDL, no access to
``alembic_version``) and enables row-level security with policies on every tenant-owned table.
The policies read the transaction-local settings ``app.scope`` / ``app.tenant_id`` set by
``app.db.rls``. The table owner (the migration role) and superusers are not subject to the policies;
``hrms_app`` is.

Exceptions (documented in docs/security-rls.md):
- ``roles``: rows with NULL tenant_id are the built-in roles, readable in every scope.
- ``tenant_domains``: readable in every scope (host routing happens before a tenant is known;
  hostnames are public). Writes are tenant/system-scoped.
- ``audit_logs`` / ``refresh_tokens``: the platform scope sees only platform rows (tenant_id NULL);
  audit entries with NULL tenant may be written from any scope (insert only).
- ``invoice_lines``, ``subscription_items``, ``poll_options`` have no tenant_id: their policies
  require the parent row to be visible (the parent is itself protected).
- Global catalogue/identity tables (tenants, users, plans, features, permissions, ...) carry no
  tenant data and have no policies.

Downgrade removes the policies and grants; the role is kept (roles are cluster-wide and may own
sessions); drop it manually if wanted.

Revision ID: 0011
Revises: 0010
Create Date: 2026-10-29 10:00:00
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0011"
down_revision: str | None = "0010"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "hrms_app"

# Frozen at this revision: every table with a tenant_id column. Later migrations that add
# tenant-owned tables enable RLS for them (tests/test_rls.py checks nothing is missed).
TENANT_TABLES = [
    "announcement_reads",
    "announcements",
    "approval_records",
    "asset_assignments",
    "asset_categories",
    "asset_events",
    "assets",
    "attendance_corrections",
    "attendance_policies",
    "attendance_punches",
    "attendance_verification_consents",
    "attendance_verification_exemptions",
    "attendance_verification_policies",
    "attendance_verifications",
    "audit_logs",
    "billing_customers",
    "calendar_assignments",
    "company_holidays",
    "company_profiles",
    "company_settings",
    "custom_reports",
    "daily_attendance_summaries",
    "departments",
    "designations",
    "document_categories",
    "domain_events",
    "employee_documents",
    "employee_org_assignments",
    "employees",
    "esignature_configs",
    "expense_categories",
    "expense_claims",
    "expense_items",
    "headcount_expected_departures",
    "headcount_scenario_versions",
    "headcount_scenarios",
    "integration_webhook_events",
    "invoices",
    "leave_balance_transactions",
    "leave_policies",
    "leave_requests",
    "leave_types",
    "locations",
    "notification_preferences",
    "notifications",
    "offboarding_records",
    "offboarding_tasks",
    "onboarding_records",
    "onboarding_tasks",
    "onboarding_template_tasks",
    "onboarding_template_versions",
    "onboarding_templates",
    "otp_challenges",
    "overtime_requests",
    "pay_components",
    "payments",
    "payroll_adjustments",
    "payroll_payments",
    "payroll_periods",
    "payroll_run_items",
    "payroll_runs",
    "payroll_settings",
    "payslips",
    "planned_positions",
    "poll_participations",
    "poll_responses",
    "polls",
    "position_fills",
    "preboarding_invitations",
    "preboarding_records",
    "preboarding_tasks",
    "profile_correction_requests",
    "recognition_categories",
    "recognition_moderation_actions",
    "recognition_posts",
    "recognition_reports",
    "refresh_tokens",
    "reminder_rules",
    "report_runs",
    "roles",
    "salary_component_lines",
    "salary_configurations",
    "saved_reports",
    "shift_assignments",
    "shift_templates",
    "signature_events",
    "signature_recipients",
    "signature_requests",
    "sso_configs",
    "sso_login_states",
    "stored_files",
    "subscription_events",
    "subscriptions",
    "survey_answers",
    "survey_invitations",
    "survey_questions",
    "survey_responses",
    "surveys",
    "team_memberships",
    "teams",
    "tenant_auth_settings",
    "tenant_domains",
    "tenant_entitlement_overrides",
    "tenant_memberships",
    "tenant_sequences",
    "travel_attachments",
    "travel_requests",
    "usage_counters",
    "user_identities",
    "user_import_rows",
    "user_imports",
    "user_invitations",
    "work_calendars",
    "work_location_geofences",
    "workflow_approvals",
    "workflow_execution_steps",
    "workflow_executions",
    "workflow_versions",
    "workflows",
]

# Tables the platform console may read and write in full (tenant catalogue and billing).
PLATFORM_TABLES = {
    "subscriptions",
    "subscription_events",
    "invoices",
    "payments",
    "billing_customers",
    "tenant_entitlement_overrides",
    "usage_counters",
    "tenant_domains",
    "company_profiles",
}
# Tables where the platform console sees only rows that belong to no tenant.
PLATFORM_NULL_ONLY = {"audit_logs", "refresh_tokens"}

SYSTEM = "current_setting('app.scope', true) = 'system'"
PLATFORM = "current_setting('app.scope', true) = 'platform'"
TENANT = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"
CHILDREN = {
    "invoice_lines": ("invoices", "invoice_id"),
    "subscription_items": ("subscriptions", "subscription_id"),
    "poll_options": ("polls", "poll_id"),
}


def _tenant_expr(table: str) -> str:
    parts = [SYSTEM, TENANT]
    if table in PLATFORM_TABLES:
        parts.append(PLATFORM)
    elif table in PLATFORM_NULL_ONLY:
        parts.append(f"({PLATFORM} AND tenant_id IS NULL)")
    return " OR ".join(f"({p})" for p in parts)


def upgrade() -> None:
    op.execute(
        f"""DO $$ BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{APP_ROLE}') THEN
                CREATE ROLE {APP_ROLE} NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOBYPASSRLS;
            END IF;
        END $$"""  # noqa: S608 - constant role name
    )
    op.execute(f"GRANT USAGE ON SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO {APP_ROLE}")
    op.execute(f"GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO {APP_ROLE}")
    op.execute(f"REVOKE ALL ON alembic_version FROM {APP_ROLE}")
    op.execute(
        f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO {APP_ROLE}"
    )
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO {APP_ROLE}")

    for table in TENANT_TABLES:
        expr = _tenant_expr(table)
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY rls_tenant ON {table} USING ({expr}) WITH CHECK ({expr})")
    op.execute("CREATE POLICY rls_builtin_read ON roles FOR SELECT USING (tenant_id IS NULL)")
    op.execute("CREATE POLICY rls_public_read ON tenant_domains FOR SELECT USING (true)")
    op.execute("CREATE POLICY rls_platform_insert ON audit_logs FOR INSERT WITH CHECK (tenant_id IS NULL)")
    for child, (parent, fk) in CHILDREN.items():
        expr = f"({SYSTEM}) OR EXISTS (SELECT 1 FROM {parent} p WHERE p.id = {child}.{fk})"  # noqa: S608 - constants
        op.execute(f"ALTER TABLE {child} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY rls_parent ON {child} USING ({expr}) WITH CHECK ({expr})")


def downgrade() -> None:
    for child in CHILDREN:
        op.execute(f"DROP POLICY IF EXISTS rls_parent ON {child}")
        op.execute(f"ALTER TABLE {child} DISABLE ROW LEVEL SECURITY")
    op.execute("DROP POLICY IF EXISTS rls_builtin_read ON roles")
    op.execute("DROP POLICY IF EXISTS rls_public_read ON tenant_domains")
    op.execute("DROP POLICY IF EXISTS rls_platform_insert ON audit_logs")
    for table in TENANT_TABLES:
        op.execute(f"DROP POLICY IF EXISTS rls_tenant ON {table}")
        op.execute(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY")
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM {APP_ROLE}")
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM {APP_ROLE}")
    op.execute(f"REVOKE ALL ON ALL TABLES IN SCHEMA public FROM {APP_ROLE}")
    op.execute(f"REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM {APP_ROLE}")
    op.execute(f"REVOKE USAGE ON SCHEMA public FROM {APP_ROLE}")
