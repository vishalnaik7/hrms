"""plans, subscriptions, billing and entitlements

Adds the feature registry, versioned plans, tenant subscriptions with items and an
event history, invoices, payments, webhook events, usage counters and entitlement
overrides. Seeds the example plan catalogue and moves every existing company onto the
unlisted Enterprise plan with manual billing, so nothing they use today is blocked.
Adds billing permissions to the role catalogue.

Revision ID: 0004
Revises: 0003
Create Date: 2026-10-24 20:21:34.795226
"""
from collections.abc import Sequence

import uuid

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rbac_sync import sync_catalogue

revision: str = '0004'
down_revision: str | None = '0003'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Frozen at this revision.
CATALOGUE = {'permissions': {'employees:read:all': 'View every employee in the company',
                 'employees:read:team': "View employees in the user's reporting line",
                 'employees:read:self': "View the user's own employee record",
                 'employees:create': 'Create employees',
                 'employees:update': 'Update employee records',
                 'employees:update:self': 'Update own contact details',
                 'employees:delete': 'Archive employees',
                 'employees:read:compensation': 'View salary (CTC) of employees',
                 'employees:update:compensation': 'Change salary (CTC) of employees',
                 'org:read': 'View company settings, branches, departments and designations',
                 'org:manage': 'Manage branches, departments and designations',
                 'org:settings:manage': 'Change the company profile (name, timezone, currency, jurisdiction, '
                                        'work week)',
                 'users:manage': 'Create company logins, change roles and deactivate logins',
                 'audit:read': 'View the company audit trail',
                 'dashboard:org': 'View company-wide workforce analytics',
                 'dashboard:team': 'View team analytics',
                 'billing:read': "View the company's subscription, usage and invoices",
                 'billing:manage': "Change, pay for or cancel the company's subscription",
                 'platform:tenants:read': 'View registered companies and platform statistics',
                 'platform:tenants:manage': 'Activate or deactivate companies',
                 'platform:audit:read': 'View platform-level audit events',
                 'platform:plans:manage': 'Create, publish and archive plans and their features',
                 'platform:subscriptions:manage': 'Change, cancel, suspend and override company '
                                                  'subscriptions',
                 'platform:billing:read': 'View subscriptions, invoices, payments and revenue'},
 'roles': {'company_admin': ('Company Admin',
                             ['audit:read',
                              'billing:manage',
                              'billing:read',
                              'dashboard:org',
                              'dashboard:team',
                              'employees:create',
                              'employees:delete',
                              'employees:read:all',
                              'employees:read:compensation',
                              'employees:read:self',
                              'employees:read:team',
                              'employees:update',
                              'employees:update:compensation',
                              'employees:update:self',
                              'org:manage',
                              'org:read',
                              'org:settings:manage',
                              'users:manage']),
           'hr_admin': ('HR Admin',
                        ['audit:read',
                         'dashboard:org',
                         'employees:create',
                         'employees:delete',
                         'employees:read:all',
                         'employees:read:compensation',
                         'employees:read:self',
                         'employees:update',
                         'employees:update:compensation',
                         'employees:update:self',
                         'org:manage',
                         'org:read',
                         'users:manage']),
           'hr_executive': ('HR Executive',
                            ['dashboard:org',
                             'employees:create',
                             'employees:read:all',
                             'employees:read:self',
                             'employees:update',
                             'employees:update:self',
                             'org:read']),
           'manager': ('Manager',
                       ['dashboard:team',
                        'employees:read:self',
                        'employees:read:team',
                        'employees:update:self',
                        'org:read']),
           'payroll_admin': ('Payroll Admin',
                             ['dashboard:org',
                              'employees:read:all',
                              'employees:read:compensation',
                              'employees:read:self',
                              'employees:update:self',
                              'org:read']),
           'finance': ('Finance / Accounts',
                       ['billing:read', 'employees:read:self', 'employees:update:self', 'org:read']),
           'employee': ('Employee', ['employees:read:self', 'employees:update:self', 'org:read']),
           'platform_owner': ('Platform Owner',
                              ['platform:audit:read',
                               'platform:billing:read',
                               'platform:plans:manage',
                               'platform:subscriptions:manage',
                               'platform:tenants:manage',
                               'platform:tenants:read'])},
 'scopes': {'company_admin': 'tenant',
            'hr_admin': 'tenant',
            'hr_executive': 'tenant',
            'manager': 'tenant',
            'payroll_admin': 'tenant',
            'finance': 'tenant',
            'employee': 'tenant',
            'platform_owner': 'platform'}}

FEATURES = [('core.employee_directory',
  'Employee directory',
  'core',
  'Employee records, search, profiles and reporting lines',
  True),
 ('core.org_structure', 'Organisation structure', 'core', 'Departments, designations and branches', True),
 ('core.employee_documents', 'Employee documents', 'core', 'Documents and generated letters', False),
 ('core.onboarding', 'Onboarding', 'core', 'New-joiner checklists and tasks', False),
 ('core.offboarding', 'Offboarding', 'core', 'Exit process and settlement tracking', False),
 ('attendance.leave_management',
  'Leave management',
  'attendance',
  'Leave policies, balances, approvals',
  False),
 ('attendance.shift_management', 'Shift management', 'attendance', 'Shifts, rosters and overtime', False),
 ('attendance.geofencing', 'Geofenced attendance', 'attendance', 'Location-restricted check-in', False),
 ('payroll.payroll_processing', 'Payroll processing', 'payroll', 'Payroll runs and payslips', False),
 ('payroll.tax_management', 'Tax management', 'payroll', 'Employee tax declarations and statements', False),
 ('expenses.expense_management', 'Expense management', 'expenses', 'Claims, approvals, reimbursement', False),
 ('analytics.people_analytics', 'People analytics', 'analytics', 'Advanced workforce analytics', False),
 ('workflows.workflow_automation',
  'Workflow automation',
  'workflows',
  'Configurable approval workflows',
  False),
 ('performance.goal_management', 'Goal management', 'performance', 'Goals and OKRs', False),
 ('performance.performance_reviews',
  'Performance reviews',
  'performance',
  'Review cycles and feedback',
  False),
 ('recruitment.candidate_management', 'Candidate management', 'recruitment', 'Applicant tracking', False),
 ('recruitment.ai_resume_screening',
  'AI resume screening',
  'recruitment',
  'AI-assisted candidate screening',
  False),
 ('projects.project_management', 'Project management', 'projects', 'Projects, tasks and timesheets', False),
 ('projects.resource_planning', 'Resource planning', 'projects', 'Allocation and capacity planning', False),
 ('projects.revenue_forecasting', 'Revenue forecasting', 'projects', 'Project billing and forecasts', False),
 ('ai.hr_assistant', 'AI HR assistant', 'ai', 'Conversational HR assistant', False),
 ('ai.policy_assistant', 'AI policy assistant', 'ai', 'Answers grounded in company policies', False),
 ('ai.document_processing', 'AI document processing', 'ai', 'Extract data from uploaded documents', False)]


# Example catalogue (frozen at this revision). Prices are illustrative, in paise (INR);
# platform owners change them in the console, which creates new plan versions.
_FOUNDATION = [
    "core.employee_directory", "core.org_structure", "core.employee_documents", "core.onboarding",
    "core.offboarding", "attendance.leave_management", "attendance.shift_management",
    "payroll.payroll_processing", "payroll.tax_management", "expenses.expense_management",
]
_STRENGTH = _FOUNDATION + ["attendance.geofencing", "analytics.people_analytics", "ai.policy_assistant"]
_GROWTH = _STRENGTH + [
    "workflows.workflow_automation", "performance.goal_management", "performance.performance_reviews",
    "ai.hr_assistant", "ai.document_processing",
]
_ALL_HRMS = _GROWTH
# (code, name, category, description, order, public, price_minor, trial_days,
#  employee_limit, admin_limit, user_limit, storage_mb, features)
PLANS = [
    ("foundation", "Foundation", "hrms", "Core HR: people records, onboarding, leave, attendance and payroll basics.",
     10, True, 499900, 14, 100, 3, 150, 5120, _FOUNDATION),
    ("strength", "Strength", "hrms", "Everything in Foundation plus advanced HR, attendance and engagement.",
     20, True, 999900, 14, 500, 10, 750, 20480, _STRENGTH),
    ("growth", "Growth", "hrms", "Everything in Strength plus workflows, goals, performance, skills and compensation.",
     30, True, 1999900, 14, 5000, 25, 7500, 102400, _GROWTH),
    ("enterprise", "Enterprise (custom)", "hrms", "Custom terms agreed with ConnectHiveCRM. Not sold publicly.",
     40, False, 0, 0, None, None, None, None, _ALL_HRMS),
    ("recruitment-pro", "Recruitment Pro", "recruitment", "Recruitment and applicant tracking.",
     110, True, 299900, 14, None, None, None, None, ["recruitment.candidate_management"]),
    ("recruitment-advanced", "Recruitment Advanced", "recruitment",
     "Everything in Recruitment Pro plus advanced workflows, integrations and reporting.",
     120, True, 599900, 14, None, None, None, None,
     ["recruitment.candidate_management", "recruitment.ai_resume_screening"]),
    ("pm-basic", "Project Management Basic", "projects", "Projects, tasks, timesheets and project reports.",
     210, True, 199900, 14, None, None, None, None, ["projects.project_management"]),
    ("pm-pro", "Project Management Pro", "projects",
     "Everything in Basic plus resource planning, billing and revenue.",
     220, True, 399900, 14, None, None, None, None, ["projects.project_management", "projects.resource_planning"]),
    ("pm-advanced", "Project Management Advanced", "projects",
     "Everything in Pro plus forecasting, allocation and project health.",
     230, True, 699900, 14, None, None, None, None,
     ["projects.project_management", "projects.resource_planning", "projects.revenue_forecasting"]),
]


def _seed_catalog(conn: sa.Connection) -> None:
    sync_catalogue(conn, **CATALOGUE)

    features = sa.table(
        "features",
        sa.column("id"), sa.column("key"), sa.column("name"), sa.column("category"),
        sa.column("description"), sa.column("implemented"),
    )
    for key, name, category, description, implemented in FEATURES:
        conn.execute(
            features.insert().values(
                id=uuid.uuid4(), key=key, name=name, category=category, description=description, implemented=implemented
            )
        )
    feature_ids = dict(conn.execute(sa.select(features.c.key, features.c.id)).all())

    plans = sa.table(
        "plans",
        sa.column("id"), sa.column("code"), sa.column("name"), sa.column("description"), sa.column("category"),
        sa.column("status"), sa.column("is_public"), sa.column("display_order"), sa.column("current_version_id"),
    )
    versions = sa.table(
        "plan_versions",
        sa.column("id"), sa.column("plan_id"), sa.column("version"), sa.column("status"),
        sa.column("billing_interval"), sa.column("currency"), sa.column("price_minor"), sa.column("trial_days"),
        sa.column("employee_limit"), sa.column("admin_limit"), sa.column("user_limit"),
        sa.column("storage_limit_mb"), sa.column("published_at"),
    )
    plan_features = sa.table("plan_features", sa.column("plan_version_id"), sa.column("feature_id"))
    for (code, name, category, description, order, public, price, trial, emp, admins, users, storage, keys) in PLANS:
        plan_id, version_id = uuid.uuid4(), uuid.uuid4()
        conn.execute(
            plans.insert().values(
                id=plan_id, code=code, name=name, description=description, category=category,
                status="active", is_public=public, display_order=order,
            )
        )
        conn.execute(
            versions.insert().values(
                id=version_id, plan_id=plan_id, version=1, status="published", billing_interval="monthly",
                currency="INR", price_minor=price, trial_days=trial, employee_limit=emp, admin_limit=admins,
                user_limit=users, storage_limit_mb=storage, published_at=sa.func.now(),
            )
        )
        conn.execute(plans.update().where(plans.c.id == plan_id).values(current_version_id=version_id))
        conn.execute(
            plan_features.insert(), [{"plan_version_id": version_id, "feature_id": feature_ids[k]} for k in keys]
        )


def _backfill_subscriptions(conn: sa.Connection) -> None:
    # Existing companies keep everything they have today: Enterprise, managed manually,
    # no limits, no charges. The platform owner can move them to a sold plan later.
    enterprise = conn.execute(
        sa.text("SELECT v.id, v.currency FROM plan_versions v JOIN plans p ON p.id = v.plan_id WHERE p.code = 'enterprise'")
    ).one()
    tenants = conn.execute(sa.text("SELECT id, created_at FROM tenants")).all()
    for tenant_id, created_at in tenants:
        sub_id = uuid.uuid4()
        conn.execute(
            sa.text(
                "INSERT INTO subscriptions (id, tenant_id, status, plan_version_id, billing_mode, current_period_start) "
                "VALUES (:id, :tenant, 'active', :version, 'manual', :start)"
            ),
            {"id": sub_id, "tenant": tenant_id, "version": enterprise.id, "start": created_at},
        )
        conn.execute(
            sa.text(
                "INSERT INTO subscription_items (id, subscription_id, plan_version_id, kind, category, quantity, "
                "unit_price_minor, currency, started_at) "
                "VALUES (:id, :sub, :version, 'base', 'hrms', 1, 0, :currency, :start)"
            ),
            {"id": uuid.uuid4(), "sub": sub_id, "version": enterprise.id, "currency": enterprise.currency, "start": created_at},
        )
        conn.execute(
            sa.text(
                "INSERT INTO subscription_events (subscription_id, tenant_id, event_type, to_status, to_plan_version_id, "
                "source, reason) VALUES (:sub, :tenant, 'migrated', 'active', :version, 'system', "
                "'Existing company moved to Enterprise (manual billing) when subscriptions were introduced')"
            ),
            {"sub": sub_id, "tenant": tenant_id, "version": enterprise.id},
        )
    # Usage gauge: employee records that are not archived.
    conn.execute(
        sa.text(
            "INSERT INTO usage_counters (id, tenant_id, usage_key, period_start, quantity, reconciled_at) "
            "SELECT gen_random_uuid(), t.id, 'employees', DATE '1970-01-01', "
            "(SELECT count(*) FROM employees e WHERE e.tenant_id = t.id AND e.archived_at IS NULL), now() "
            "FROM tenants t"
        )
    )


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table('features',
    sa.Column('key', sa.String(length=80), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('category', sa.String(length=40), nullable=False),
    sa.Column('description', sa.String(length=300), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='active', nullable=False),
    sa.Column('implemented', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('active', 'deprecated')", name=op.f('ck_features_status')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_features')),
    sa.UniqueConstraint('key', name=op.f('uq_features_key'))
    )
    op.create_table('payment_webhook_events',
    sa.Column('provider', sa.String(length=30), nullable=False),
    sa.Column('event_id', sa.String(length=120), nullable=True),
    sa.Column('event_type', sa.String(length=80), nullable=True),
    sa.Column('signature_valid', sa.Boolean(), nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('attempts', sa.Integer(), server_default='0', nullable=False),
    sa.Column('last_error', sa.String(length=500), nullable=True),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('occurred_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('received_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("status IN ('received', 'processed', 'ignored', 'failed', 'rejected')", name=op.f('ck_payment_webhook_events_status')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_payment_webhook_events')),
    sa.UniqueConstraint('provider', 'event_id', name=op.f('uq_payment_webhook_events_provider_event_id'))
    )
    op.create_index('ix_payment_webhook_events_status', 'payment_webhook_events', ['status'], unique=False)
    op.create_table('plans',
    sa.Column('code', sa.String(length=40), nullable=False),
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('description', sa.Text(), server_default='', nullable=False),
    sa.Column('category', sa.String(length=40), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='draft', nullable=False),
    sa.Column('is_public', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('display_order', sa.Integer(), server_default='100', nullable=False),
    sa.Column('current_version_id', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("code ~ '^[a-z0-9][a-z0-9_-]{1,39}$'", name=op.f('ck_plans_code_format')),
    sa.CheckConstraint("status IN ('draft', 'active', 'archived')", name=op.f('ck_plans_status')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_plans')),
    sa.UniqueConstraint('code', name=op.f('uq_plans_code'))
    )
    op.create_table('billing_customers',
    sa.Column('provider', sa.String(length=30), nullable=False),
    sa.Column('provider_customer_id', sa.String(length=120), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_billing_customers_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_billing_customers')),
    sa.UniqueConstraint('provider', 'provider_customer_id', name=op.f('uq_billing_customers_provider_provider_customer_id')),
    sa.UniqueConstraint('tenant_id', 'provider', name=op.f('uq_billing_customers_tenant_id_provider'))
    )
    op.create_index(op.f('ix_billing_customers_tenant_id'), 'billing_customers', ['tenant_id'], unique=False)
    op.create_table('plan_versions',
    sa.Column('plan_id', sa.Uuid(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='draft', nullable=False),
    sa.Column('billing_interval', sa.String(length=20), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('price_minor', sa.BigInteger(), nullable=False),
    sa.Column('trial_days', sa.Integer(), server_default='0', nullable=False),
    sa.Column('employee_limit', sa.Integer(), nullable=True),
    sa.Column('admin_limit', sa.Integer(), nullable=True),
    sa.Column('user_limit', sa.Integer(), nullable=True),
    sa.Column('storage_limit_mb', sa.Integer(), nullable=True),
    sa.Column('api_requests_monthly', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('published_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("billing_interval IN ('monthly', 'yearly', 'one_time')", name=op.f('ck_plan_versions_interval')),
    sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f('ck_plan_versions_currency')),
    sa.CheckConstraint("status IN ('draft', 'published', 'superseded')", name=op.f('ck_plan_versions_status')),
    sa.CheckConstraint('admin_limit IS NULL OR user_limit IS NULL OR admin_limit <= user_limit', name=op.f('ck_plan_versions_admins_le_users')),
    sa.CheckConstraint('coalesce(employee_limit, 0) >= 0 AND coalesce(admin_limit, 1) >= 1 AND coalesce(user_limit, 1) >= 1 AND coalesce(storage_limit_mb, 0) >= 0 AND coalesce(api_requests_monthly, 0) >= 0', name=op.f('ck_plan_versions_limits')),
    sa.CheckConstraint('price_minor >= 0', name=op.f('ck_plan_versions_price')),
    sa.CheckConstraint('trial_days BETWEEN 0 AND 365', name=op.f('ck_plan_versions_trial_days')),
    sa.ForeignKeyConstraint(['plan_id'], ['plans.id'], name=op.f('fk_plan_versions_plan_id_plans')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_plan_versions')),
    sa.UniqueConstraint('plan_id', 'version', name=op.f('uq_plan_versions_plan_id_version'))
    )
    op.create_index(op.f('ix_plan_versions_plan_id'), 'plan_versions', ['plan_id'], unique=False)
    op.create_index('uq_plan_versions_one_draft', 'plan_versions', ['plan_id'], unique=True, postgresql_where=sa.text("status = 'draft'"))
    op.create_table('tenant_entitlement_overrides',
    sa.Column('feature_id', sa.Uuid(), nullable=True),
    sa.Column('enabled', sa.Boolean(), nullable=True),
    sa.Column('limit_key', sa.String(length=40), nullable=True),
    sa.Column('limit_value', sa.Integer(), nullable=True),
    sa.Column('reason', sa.String(length=500), nullable=False),
    sa.Column('expires_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('revoked_by', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('(feature_id IS NULL) <> (limit_key IS NULL)', name=op.f('ck_tenant_entitlement_overrides_one_target')),
    sa.CheckConstraint('feature_id IS NULL OR enabled IS NOT NULL', name=op.f('ck_tenant_entitlement_overrides_feature_flag')),
    sa.CheckConstraint('limit_key IS NULL OR limit_value IS NULL OR limit_value >= 0', name=op.f('ck_tenant_entitlement_overrides_limit_value')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_tenant_entitlement_overrides_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['feature_id'], ['features.id'], name=op.f('fk_tenant_entitlement_overrides_feature_id_features')),
    sa.ForeignKeyConstraint(['revoked_by'], ['users.id'], name=op.f('fk_tenant_entitlement_overrides_revoked_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_tenant_entitlement_overrides_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tenant_entitlement_overrides'))
    )
    op.create_index(op.f('ix_tenant_entitlement_overrides_tenant_id'), 'tenant_entitlement_overrides', ['tenant_id'], unique=False)
    op.create_table('usage_counters',
    sa.Column('usage_key', sa.String(length=40), nullable=False),
    sa.Column('period_start', sa.Date(), nullable=False),
    sa.Column('quantity', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('reconciled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('quantity >= 0', name=op.f('ck_usage_counters_quantity')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_usage_counters_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_usage_counters')),
    sa.UniqueConstraint('tenant_id', 'usage_key', 'period_start', name=op.f('uq_usage_counters_tenant_id_usage_key_period_start'))
    )
    op.create_index(op.f('ix_usage_counters_tenant_id'), 'usage_counters', ['tenant_id'], unique=False)
    op.create_table('plan_features',
    sa.Column('plan_version_id', sa.Uuid(), nullable=False),
    sa.Column('feature_id', sa.Uuid(), nullable=False),
    sa.Column('limit_value', sa.Integer(), nullable=True),
    sa.CheckConstraint('limit_value IS NULL OR limit_value >= 0', name=op.f('ck_plan_features_limit_value')),
    sa.ForeignKeyConstraint(['feature_id'], ['features.id'], name=op.f('fk_plan_features_feature_id_features')),
    sa.ForeignKeyConstraint(['plan_version_id'], ['plan_versions.id'], name=op.f('fk_plan_features_plan_version_id_plan_versions'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('plan_version_id', 'feature_id', name=op.f('pk_plan_features'))
    )
    op.create_index(op.f('ix_plan_features_feature_id'), 'plan_features', ['feature_id'], unique=False)
    op.create_table('subscriptions',
    sa.Column('status', sa.String(length=30), nullable=False),
    sa.Column('status_before_suspension', sa.String(length=30), nullable=True),
    sa.Column('plan_version_id', sa.Uuid(), nullable=False),
    sa.Column('billing_mode', sa.String(length=20), server_default='manual', nullable=False),
    sa.Column('trial_ends_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('current_period_start', sa.DateTime(timezone=True), nullable=True),
    sa.Column('current_period_end', sa.DateTime(timezone=True), nullable=True),
    sa.Column('past_due_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('grace_ends_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('cancelled_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('suspended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('pending_plan_version_id', sa.Uuid(), nullable=True),
    sa.Column('last_provider_event_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("billing_mode IN ('manual', 'provider')", name=op.f('ck_subscriptions_billing_mode')),
    sa.CheckConstraint("status IN ('trialing', 'active', 'past_due', 'grace_period', 'cancel_at_period_end', 'cancelled', 'expired', 'suspended')", name=op.f('ck_subscriptions_status')),
    sa.ForeignKeyConstraint(['pending_plan_version_id'], ['plan_versions.id'], name=op.f('fk_subscriptions_pending_plan_version_id_plan_versions')),
    sa.ForeignKeyConstraint(['plan_version_id'], ['plan_versions.id'], name=op.f('fk_subscriptions_plan_version_id_plan_versions')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_subscriptions_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_subscriptions')),
    sa.UniqueConstraint('tenant_id', name=op.f('uq_subscriptions_tenant_id'))
    )
    op.create_index('ix_subscriptions_period_end', 'subscriptions', ['current_period_end'], unique=False)
    op.create_index('ix_subscriptions_status', 'subscriptions', ['status'], unique=False)
    op.create_index(op.f('ix_subscriptions_tenant_id'), 'subscriptions', ['tenant_id'], unique=False)
    op.create_table('invoices',
    sa.Column('number', sa.String(length=30), nullable=False),
    sa.Column('subscription_id', sa.Uuid(), nullable=True),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('subtotal_minor', sa.BigInteger(), nullable=False),
    sa.Column('tax_minor', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('total_minor', sa.BigInteger(), nullable=False),
    sa.Column('amount_paid_minor', sa.BigInteger(), server_default='0', nullable=False),
    sa.Column('status', sa.String(length=20), nullable=False),
    sa.Column('purpose', sa.String(length=20), nullable=False),
    sa.Column('target_plan_version_id', sa.Uuid(), nullable=True),
    sa.Column('issued_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('due_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('paid_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('period_start', sa.DateTime(timezone=True), nullable=True),
    sa.Column('period_end', sa.DateTime(timezone=True), nullable=True),
    sa.Column('provider', sa.String(length=30), nullable=True),
    sa.Column('provider_reference', sa.String(length=120), nullable=True),
    sa.Column('is_simulated', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f('ck_invoices_currency')),
    sa.CheckConstraint("status IN ('draft', 'open', 'paid', 'void', 'uncollectible')", name=op.f('ck_invoices_status')),
    sa.CheckConstraint('amount_paid_minor >= 0 AND amount_paid_minor <= total_minor', name=op.f('ck_invoices_paid')),
    sa.CheckConstraint('subtotal_minor >= 0 AND tax_minor >= 0 AND total_minor = subtotal_minor + tax_minor', name=op.f('ck_invoices_totals')),
    sa.ForeignKeyConstraint(['subscription_id'], ['subscriptions.id'], name=op.f('fk_invoices_subscription_id_subscriptions')),
    sa.ForeignKeyConstraint(['target_plan_version_id'], ['plan_versions.id'], name=op.f('fk_invoices_target_plan_version_id_plan_versions')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_invoices_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_invoices')),
    sa.UniqueConstraint('number', name=op.f('uq_invoices_number'))
    )
    op.create_index(op.f('ix_invoices_tenant_id'), 'invoices', ['tenant_id'], unique=False)
    op.create_index('ix_invoices_tenant_issued', 'invoices', ['tenant_id', 'issued_at'], unique=False)
    op.create_table('subscription_events',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('subscription_id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('event_type', sa.String(length=40), nullable=False),
    sa.Column('from_status', sa.String(length=30), nullable=True),
    sa.Column('to_status', sa.String(length=30), nullable=True),
    sa.Column('from_plan_version_id', sa.Uuid(), nullable=True),
    sa.Column('to_plan_version_id', sa.Uuid(), nullable=True),
    sa.Column('source', sa.String(length=20), nullable=False),
    sa.Column('actor_user_id', sa.Uuid(), nullable=True),
    sa.Column('reason', sa.String(length=500), nullable=True),
    sa.Column('metadata', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('idempotency_key', sa.String(length=100), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['actor_user_id'], ['users.id'], name=op.f('fk_subscription_events_actor_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['from_plan_version_id'], ['plan_versions.id'], name=op.f('fk_subscription_events_from_plan_version_id_plan_versions')),
    sa.ForeignKeyConstraint(['subscription_id'], ['subscriptions.id'], name=op.f('fk_subscription_events_subscription_id_subscriptions'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_subscription_events_tenant_id_tenants'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['to_plan_version_id'], ['plan_versions.id'], name=op.f('fk_subscription_events_to_plan_version_id_plan_versions')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_subscription_events'))
    )
    op.create_index('ix_subscription_events_created', 'subscription_events', ['created_at'], unique=False)
    op.create_index('ix_subscription_events_sub_created', 'subscription_events', ['subscription_id', 'created_at'], unique=False)
    op.create_index(op.f('ix_subscription_events_tenant_id'), 'subscription_events', ['tenant_id'], unique=False)
    op.create_index('uq_subscription_events_idempotency', 'subscription_events', ['subscription_id', 'idempotency_key'], unique=True, postgresql_where=sa.text('idempotency_key IS NOT NULL'))
    op.create_table('subscription_items',
    sa.Column('subscription_id', sa.Uuid(), nullable=False),
    sa.Column('plan_version_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('category', sa.String(length=40), nullable=False),
    sa.Column('quantity', sa.Integer(), server_default='1', nullable=False),
    sa.Column('unit_price_minor', sa.BigInteger(), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f('ck_subscription_items_currency')),
    sa.CheckConstraint("kind IN ('base', 'addon')", name=op.f('ck_subscription_items_kind')),
    sa.CheckConstraint('quantity >= 1', name=op.f('ck_subscription_items_quantity')),
    sa.CheckConstraint('unit_price_minor >= 0', name=op.f('ck_subscription_items_price')),
    sa.ForeignKeyConstraint(['plan_version_id'], ['plan_versions.id'], name=op.f('fk_subscription_items_plan_version_id_plan_versions')),
    sa.ForeignKeyConstraint(['subscription_id'], ['subscriptions.id'], name=op.f('fk_subscription_items_subscription_id_subscriptions'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_subscription_items'))
    )
    op.create_index(op.f('ix_subscription_items_subscription_id'), 'subscription_items', ['subscription_id'], unique=False)
    op.create_index('uq_subscription_items_live_category', 'subscription_items', ['subscription_id', 'category'], unique=True, postgresql_where=sa.text('ended_at IS NULL'))
    op.create_table('invoice_lines',
    sa.Column('invoice_id', sa.Uuid(), nullable=False),
    sa.Column('position', sa.Integer(), nullable=False),
    sa.Column('description', sa.String(length=300), nullable=False),
    sa.Column('plan_version_id', sa.Uuid(), nullable=True),
    sa.Column('quantity', sa.Integer(), nullable=False),
    sa.Column('unit_amount_minor', sa.BigInteger(), nullable=False),
    sa.Column('amount_minor', sa.BigInteger(), nullable=False),
    sa.Column('period_start', sa.DateTime(timezone=True), nullable=True),
    sa.Column('period_end', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('amount_minor = quantity * unit_amount_minor', name=op.f('ck_invoice_lines_amount')),
    sa.CheckConstraint('quantity >= 1', name=op.f('ck_invoice_lines_quantity')),
    sa.ForeignKeyConstraint(['invoice_id'], ['invoices.id'], name=op.f('fk_invoice_lines_invoice_id_invoices'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['plan_version_id'], ['plan_versions.id'], name=op.f('fk_invoice_lines_plan_version_id_plan_versions')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_invoice_lines'))
    )
    op.create_index(op.f('ix_invoice_lines_invoice_id'), 'invoice_lines', ['invoice_id'], unique=False)
    op.create_table('payments',
    sa.Column('invoice_id', sa.Uuid(), nullable=True),
    sa.Column('provider', sa.String(length=30), nullable=False),
    sa.Column('provider_reference', sa.String(length=120), nullable=False),
    sa.Column('amount_minor', sa.BigInteger(), nullable=False),
    sa.Column('currency', sa.String(length=3), nullable=False),
    sa.Column('status', sa.String(length=20), server_default='pending', nullable=False),
    sa.Column('failure_reason', sa.String(length=300), nullable=True),
    sa.Column('is_simulated', sa.Boolean(), server_default='false', nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('succeeded_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name=op.f('ck_payments_currency')),
    sa.CheckConstraint("status IN ('pending', 'succeeded', 'failed', 'refunded')", name=op.f('ck_payments_status')),
    sa.CheckConstraint('amount_minor >= 0', name=op.f('ck_payments_amount')),
    sa.ForeignKeyConstraint(['invoice_id'], ['invoices.id'], name=op.f('fk_payments_invoice_id_invoices')),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_payments_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_payments')),
    sa.UniqueConstraint('provider', 'provider_reference', name=op.f('uq_payments_provider_provider_reference'))
    )
    op.create_index(op.f('ix_payments_invoice_id'), 'payments', ['invoice_id'], unique=False)
    op.create_index('ix_payments_tenant_created', 'payments', ['tenant_id', 'created_at'], unique=False)
    op.create_index(op.f('ix_payments_tenant_id'), 'payments', ['tenant_id'], unique=False)
    op.create_index('ix_employees_tenant_live', 'employees', ['tenant_id'], unique=False, postgresql_where=sa.text('archived_at IS NULL'))
    op.create_foreign_key(
        'fk_plans_current_version_id_plan_versions', 'plans', 'plan_versions', ['current_version_id'], ['id']
    )
    # Invoice numbers: INV-<year>-<sequence>, gap-tolerant and never reused.
    op.execute("CREATE SEQUENCE invoice_number_seq START 1")

    conn = op.get_bind()
    _seed_catalog(conn)
    _backfill_subscriptions(conn)
    # ### end Alembic commands ###


def downgrade() -> None:
    op.execute("DROP SEQUENCE IF EXISTS invoice_number_seq")
    op.drop_constraint('fk_plans_current_version_id_plan_versions', 'plans', type_='foreignkey')
    # Billing permissions are removed; roles keep their other permissions.
    op.execute(
        "DELETE FROM permissions WHERE code IN ('billing:read', 'billing:manage', 'platform:plans:manage', "
        "'platform:subscriptions:manage', 'platform:billing:read')"
    )
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_index('ix_employees_tenant_live', table_name='employees', postgresql_where=sa.text('archived_at IS NULL'))
    op.drop_index(op.f('ix_payments_tenant_id'), table_name='payments')
    op.drop_index('ix_payments_tenant_created', table_name='payments')
    op.drop_index(op.f('ix_payments_invoice_id'), table_name='payments')
    op.drop_table('payments')
    op.drop_index(op.f('ix_invoice_lines_invoice_id'), table_name='invoice_lines')
    op.drop_table('invoice_lines')
    op.drop_index('uq_subscription_items_live_category', table_name='subscription_items', postgresql_where=sa.text('ended_at IS NULL'))
    op.drop_index(op.f('ix_subscription_items_subscription_id'), table_name='subscription_items')
    op.drop_table('subscription_items')
    op.drop_index('uq_subscription_events_idempotency', table_name='subscription_events', postgresql_where=sa.text('idempotency_key IS NOT NULL'))
    op.drop_index(op.f('ix_subscription_events_tenant_id'), table_name='subscription_events')
    op.drop_index('ix_subscription_events_sub_created', table_name='subscription_events')
    op.drop_index('ix_subscription_events_created', table_name='subscription_events')
    op.drop_table('subscription_events')
    op.drop_index('ix_invoices_tenant_issued', table_name='invoices')
    op.drop_index(op.f('ix_invoices_tenant_id'), table_name='invoices')
    op.drop_table('invoices')
    op.drop_index(op.f('ix_subscriptions_tenant_id'), table_name='subscriptions')
    op.drop_index('ix_subscriptions_status', table_name='subscriptions')
    op.drop_index('ix_subscriptions_period_end', table_name='subscriptions')
    op.drop_table('subscriptions')
    op.drop_index(op.f('ix_plan_features_feature_id'), table_name='plan_features')
    op.drop_table('plan_features')
    op.drop_index(op.f('ix_usage_counters_tenant_id'), table_name='usage_counters')
    op.drop_table('usage_counters')
    op.drop_index(op.f('ix_tenant_entitlement_overrides_tenant_id'), table_name='tenant_entitlement_overrides')
    op.drop_table('tenant_entitlement_overrides')
    op.drop_index('uq_plan_versions_one_draft', table_name='plan_versions', postgresql_where=sa.text("status = 'draft'"))
    op.drop_index(op.f('ix_plan_versions_plan_id'), table_name='plan_versions')
    op.drop_table('plan_versions')
    op.drop_index(op.f('ix_billing_customers_tenant_id'), table_name='billing_customers')
    op.drop_table('billing_customers')
    op.drop_table('plans')
    op.drop_index('ix_payment_webhook_events_status', table_name='payment_webhook_events')
    op.drop_table('payment_webhook_events')
    op.drop_table('features')
    # ### end Alembic commands ###
