"""performance learning engagement

Phase 14. Performance management (cycles, goals/OKRs with key results, reviews with self and manager
assessments, 360 feedback, review history, improvement plans and check-ins, employee skills and
designation skill requirements), learning (courses, enrolments) and engagement action plans, all with
row-level security; approval delegations and reminder/on-behalf columns for workflow approvals.
Marks the performance features implemented, registers ``learning.training_management`` (granted
wherever performance reviews are), and adds the Phase 14 permissions to the RBAC catalogue.

Revision ID: 0032
Revises: 0031
Create Date: 2026-11-01 12:23:59.882747
"""
from collections.abc import Sequence

import runpy
import uuid
from pathlib import Path

import sqlalchemy as sa
from alembic import op

from app.db.rbac_sync import sync_catalogue
from sqlalchemy.dialects import postgresql

revision: str = '0032'
down_revision: str | None = '0031'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# Frozen RBAC catalogue after this revision (generated from app.db.rbac_sync.current_catalogue()).
CATALOGUE = {'modules': {'ai:assistant:use': 'ai',
             'ai:knowledge:manage': 'ai',
             'ai:usage:read': 'ai',
             'analytics:read': 'analytics',
             'announcements:manage': 'announcements',
             'assets:manage': 'assets',
             'assets:read': 'assets',
             'assets:read:self': 'assets',
             'attendance:correct': 'attendance',
             'attendance:manage': 'attendance',
             'attendance:punch': 'attendance',
             'attendance:read:all': 'attendance',
             'attendance:read:team': 'attendance',
             'attendance:verification:manage': 'attendance',
             'attendance:verification:review': 'attendance',
             'audit:read': 'audit',
             'billing:manage': 'billing',
             'billing:read': 'billing',
             'dashboard:org': 'dashboard',
             'dashboard:team': 'dashboard',
             'documents:manage': 'documents',
             'documents:read': 'documents',
             'documents:read:sensitive': 'documents',
             'documents:upload': 'documents',
             'documents:upload:self': 'documents',
             'employees:create': 'employees',
             'employees:delete': 'employees',
             'employees:export': 'employees',
             'employees:read:all': 'employees',
             'employees:read:compensation': 'employees',
             'employees:read:self': 'employees',
             'employees:read:team': 'employees',
             'employees:update': 'employees',
             'employees:update:compensation': 'employees',
             'employees:update:self': 'employees',
             'engagement:manage': 'engagement',
             'esignature:configure': 'esignature',
             'esignature:send': 'esignature',
             'expenses:approve': 'expenses',
             'expenses:manage': 'expenses',
             'expenses:read:all': 'expenses',
             'expenses:reimburse': 'expenses',
             'expenses:submit': 'expenses',
             'headcount:approve': 'headcount',
             'headcount:budget': 'headcount',
             'headcount:manage': 'headcount',
             'headcount:read': 'headcount',
             'integrations:manage': 'integrations',
             'learning:manage': 'learning',
             'learning:read:all': 'learning',
             'leave:approve': 'leave',
             'leave:manage': 'leave',
             'leave:read:all': 'leave',
             'leave:request': 'leave',
             'offboarding:manage': 'offboarding',
             'offboarding:read': 'offboarding',
             'onboarding:manage': 'onboarding',
             'onboarding:read': 'onboarding',
             'org:departments:manage': 'org',
             'org:locations:manage': 'org',
             'org:read': 'org',
             'org:settings:manage': 'org',
             'org:teams:manage': 'org',
             'overtime:approve': 'overtime',
             'overtime:request': 'overtime',
             'payroll:approve': 'payroll',
             'payroll:configure': 'payroll',
             'payroll:process': 'payroll',
             'payroll:read': 'payroll',
             'payslips:read:all': 'payslips',
             'payslips:read:self': 'payslips',
             'performance:manage': 'performance',
             'performance:read:all': 'performance',
             'platform:audit:read': 'platform',
             'platform:billing:read': 'platform',
             'platform:plans:manage': 'platform',
             'platform:subscriptions:manage': 'platform',
             'platform:tenants:manage': 'platform',
             'platform:tenants:read': 'platform',
             'polls:manage': 'polls',
             'polls:vote': 'polls',
             'preboarding:manage': 'preboarding',
             'preboarding:read': 'preboarding',
             'profile:correction:request': 'profile',
             'profile:correction:review': 'profile',
             'projects:budget': 'projects',
             'projects:create': 'projects',
             'projects:read:all': 'projects',
             'recognition:create': 'recognition',
             'recognition:moderate': 'recognition',
             'recruitment:approve': 'recruitment',
             'recruitment:manage': 'recruitment',
             'recruitment:notes': 'recruitment',
             'recruitment:read': 'recruitment',
             'recruitment:salary': 'recruitment',
             'reminders:manage': 'reminders',
             'reports:build': 'reports',
             'reports:export': 'reports',
             'reports:read': 'reports',
             'reports:share': 'reports',
             'roles:manage': 'roles',
             'roles:read': 'roles',
             'security:manage': 'security',
             'shifts:manage': 'shifts',
             'surveys:manage': 'surveys',
             'surveys:respond': 'surveys',
             'surveys:responses:read': 'surveys',
             'timeline:read': 'timeline',
             'timeline:read:self': 'timeline',
             'travel:approve': 'travel',
             'travel:manage': 'travel',
             'travel:read:all': 'travel',
             'travel:request': 'travel',
             'users:deactivate': 'users',
             'users:invite': 'users',
             'users:read': 'users',
             'users:update': 'users',
             'workflows:manage': 'workflows'},
 'permissions': {'ai:assistant:use': "Use the AI assistant (answers and tools are limited to one's "
                                     'own permissions)',
                 'ai:knowledge:manage': 'Manage the policy documents the assistant may cite',
                 'ai:usage:read': 'View AI usage and cost figures for the company',
                 'analytics:read': 'View company-wide people analytics (aggregated)',
                 'announcements:manage': 'Write, publish and archive company announcements',
                 'assets:manage': 'Create assets, assign, transfer, return and retire them',
                 'assets:read': 'View all company assets, assignments and history',
                 'assets:read:self': 'View company assets assigned to oneself',
                 'attendance:correct': 'Approve or reject attendance corrections of employees the '
                                       'user can see',
                 'attendance:manage': 'Change attendance policies and recalculate attendance',
                 'attendance:punch': 'Clock in and out, view own attendance and request '
                                     'corrections',
                 'attendance:read:all': 'View attendance of every employee',
                 'attendance:read:team': "View attendance of the user's reporting line",
                 'attendance:verification:manage': 'Configure selfie and location checks, '
                                                   'work-location geofences and exemptions',
                 'attendance:verification:review': 'View attendance selfies and precise locations '
                                                   'and review them',
                 'audit:read': 'View the company audit trail',
                 'billing:manage': "Change, pay for or cancel the company's subscription",
                 'billing:read': "View the company's subscription, usage and invoices",
                 'dashboard:org': 'View company-wide workforce analytics',
                 'dashboard:team': 'View team analytics',
                 'documents:manage': 'Rename, review, archive documents and manage document '
                                     'categories',
                 'documents:read': 'View and download employee documents (non-sensitive '
                                   'categories)',
                 'documents:read:sensitive': 'View and download sensitive documents, e.g. identity '
                                             'papers',
                 'documents:upload': 'Upload documents for employees',
                 'documents:upload:self': "Upload documents to one's own employee record",
                 'employees:create': 'Create employees',
                 'employees:delete': 'Archive employees',
                 'employees:export': 'Export the employee directory (fields the user may see)',
                 'employees:read:all': 'View every employee in the company',
                 'employees:read:compensation': 'View salary (CTC) of employees',
                 'employees:read:self': "View the user's own employee record",
                 'employees:read:team': "View employees in the user's reporting line",
                 'employees:update': 'Update employee records, including department, location and '
                                     'manager',
                 'employees:update:compensation': 'Change salary (CTC) of employees',
                 'employees:update:self': 'Update own contact details',
                 'engagement:manage': 'Manage engagement action plans and view engagement trends',
                 'esignature:configure': "Configure the company's e-signature provider",
                 'esignature:send': 'Send employee documents for e-signature and follow their '
                                    'status',
                 'expenses:approve': 'Approve or reject expense claims of employees the user can '
                                     'see',
                 'expenses:manage': 'Manage expense categories and limits',
                 'expenses:read:all': "View every employee's expense claims",
                 'expenses:reimburse': 'Record reimbursement of approved expense claims',
                 'expenses:submit': 'Submit expense claims with receipts',
                 'headcount:approve': 'Approve or reject headcount scenarios (never one the user '
                                      'submitted)',
                 'headcount:budget': 'See and edit budgets of planned positions',
                 'headcount:manage': 'Create and edit headcount scenarios and submit them for '
                                     'approval',
                 'headcount:read': 'View headcount plans and the planning dashboard',
                 'integrations:manage': 'Configure integrations, outbound webhooks and inbound '
                                        'webhook endpoints',
                 'learning:manage': 'Manage the course catalogue and assign training to anyone',
                 'learning:read:all': "Read every employee's training records",
                 'leave:approve': 'Approve or reject leave of employees the user can see',
                 'leave:manage': 'Manage leave types and policies and adjust balances',
                 'leave:read:all': 'View leave requests and balances of every employee',
                 'leave:request': 'Request leave and view own balances',
                 'offboarding:manage': 'Start, change and finalise offboarding, including exit '
                                       'reasons',
                 'offboarding:read': 'View offboarding checklists (without exit reasons)',
                 'onboarding:manage': 'Start, change and complete onboarding checklists',
                 'onboarding:read': 'View onboarding checklists',
                 'org:departments:manage': 'Create, change and deactivate departments and '
                                           'designations',
                 'org:locations:manage': 'Create, change and deactivate locations',
                 'org:read': 'View the company profile and organisation structure',
                 'org:settings:manage': 'Change the company profile, logo and settings',
                 'org:teams:manage': 'Create, change and deactivate teams and their members',
                 'overtime:approve': 'Approve or reject overtime of employees the user can see',
                 'overtime:request': 'Claim overtime',
                 'payroll:approve': 'Approve payroll runs (never one the user processed)',
                 'payroll:configure': 'Change payroll settings, pay components and salary '
                                      'configurations',
                 'payroll:process': 'Create, calculate and submit payroll runs and record '
                                    'adjustments and payments',
                 'payroll:read': 'View payroll runs, salary configurations and payroll reports',
                 'payslips:read:all': "View and download every employee's payslips",
                 'payslips:read:self': 'View and download own payslips',
                 'performance:manage': 'Run performance cycles, calibrate ratings, manage '
                                       'improvement plans and skill needs',
                 'performance:read:all': "Read every employee's goals, reviews, 360 feedback (with "
                                         'names) and improvement plans',
                 'platform:audit:read': 'View platform-level audit events',
                 'platform:billing:read': 'View subscriptions, invoices, payments and revenue',
                 'platform:plans:manage': 'Create, publish and archive plans and their features',
                 'platform:subscriptions:manage': 'Change, cancel, suspend and override company '
                                                  'subscriptions',
                 'platform:tenants:manage': 'Activate or deactivate companies',
                 'platform:tenants:read': 'View registered companies and platform statistics',
                 'polls:manage': 'Create, publish, close, archive and delete polls and see all '
                                 'results',
                 'polls:vote': 'Answer company polls one is in the audience of',
                 'preboarding:manage': 'Create pre-boarding records, invite candidates and '
                                       'complete joining',
                 'preboarding:read': 'View pre-boarding records (without HR notes unless managing)',
                 'profile:correction:request': "Ask HR to correct official fields of one's "
                                               'employee record',
                 'profile:correction:review': 'Approve or reject profile correction requests '
                                              '(applies the change)',
                 'projects:budget': 'See and edit project budgets and effort costs',
                 'projects:create': 'Create projects',
                 'projects:read:all': 'View every project in the company (otherwise only projects '
                                      'one is a member of)',
                 'recognition:create': 'Recognise colleagues and report inappropriate posts',
                 'recognition:moderate': 'Hide, restore and remove recognition posts and manage '
                                         'categories',
                 'recruitment:approve': 'Approve job requisitions and offers',
                 'recruitment:manage': 'Create and edit requisitions and candidates, move '
                                       'applications, schedule interviews',
                 'recruitment:notes': 'Read and write private recruiter notes and all interview '
                                      'feedback',
                 'recruitment:read': 'View job requisitions, candidates and applications (contact '
                                     'details included)',
                 'recruitment:salary': 'See salary ranges of requisitions and offer amounts',
                 'reminders:manage': 'Configure automatic reminder rules',
                 'reports:build': 'Build custom reports from the fields one may see',
                 'reports:export': 'Export HR reports as CSV',
                 'reports:read': 'View HR reports',
                 'reports:share': 'Share custom reports with company roles',
                 'roles:manage': 'Create, change and deactivate custom roles',
                 'roles:read': 'View roles and their permissions',
                 'security:manage': 'Configure single sign-on and mobile OTP sign-in',
                 'shifts:manage': 'Manage shifts, shift assignments, work calendars and holidays',
                 'surveys:manage': 'Create, open, close and archive surveys and see aggregated '
                                   'results',
                 'surveys:respond': 'Answer surveys one is invited to',
                 'surveys:responses:read': 'Read individual answers of identifiable '
                                           '(non-anonymous) surveys',
                 'timeline:read': 'View the timeline of employees the user can see',
                 'timeline:read:self': "View one's own employee timeline",
                 'travel:approve': 'Approve or reject travel requests of employees the user can '
                                   'see',
                 'travel:manage': 'Mark approved trips completed',
                 'travel:read:all': 'View every travel request and approved travel budgets',
                 'travel:request': 'Submit and withdraw own travel requests',
                 'users:deactivate': 'Deactivate, reactivate and unlock users',
                 'users:invite': 'Invite users and run bulk imports',
                 'users:read': 'View company users and invitations',
                 'users:update': "Change users' roles",
                 'workflows:manage': 'Create, publish, pause and retry workflows and see their '
                                     'runs'},
 'role_descriptions': {'company_admin': 'Account owner: every company permission, including '
                                        'billing, roles and salaries.',
                       'employee': 'Own record, attendance, leave, overtime, payslips and '
                                   'expenses.',
                       'finance': 'Payroll approval, expense reimbursement and read-only billing.',
                       'hr_admin': 'People and organisation administration, users and invitations, '
                                   'salaries.',
                       'hr_executive': 'Day-to-day employee records without salaries.',
                       'manager': 'Their reporting line only, including leave, attendance, '
                                  'overtime and expense approvals.',
                       'payroll_admin': 'Payroll configuration and processing, salaries, '
                                        'attendance and leave (read).',
                       'platform_owner': 'ConnectHiveCRM platform administration. No access to '
                                         'company employee data.'},
 'roles': {'company_admin': ('Company Admin',
                             ['expenses:read:all',
                              'recognition:create',
                              'esignature:send',
                              'documents:upload:self',
                              'headcount:budget',
                              'employees:update:self',
                              'ai:usage:read',
                              'recruitment:approve',
                              'payslips:read:all',
                              'expenses:approve',
                              'preboarding:read',
                              'roles:manage',
                              'payroll:approve',
                              'offboarding:manage',
                              'esignature:configure',
                              'recognition:moderate',
                              'org:teams:manage',
                              'reports:read',
                              'timeline:read',
                              'performance:read:all',
                              'workflows:manage',
                              'attendance:manage',
                              'employees:update',
                              'recruitment:notes',
                              'integrations:manage',
                              'expenses:submit',
                              'leave:request',
                              'expenses:manage',
                              'users:update',
                              'payroll:read',
                              'org:locations:manage',
                              'attendance:correct',
                              'ai:knowledge:manage',
                              'attendance:read:team',
                              'assets:manage',
                              'leave:approve',
                              'users:deactivate',
                              'learning:read:all',
                              'billing:manage',
                              'employees:update:compensation',
                              'profile:correction:review',
                              'billing:read',
                              'polls:vote',
                              'employees:create',
                              'dashboard:team',
                              'org:settings:manage',
                              'headcount:read',
                              'assets:read',
                              'performance:manage',
                              'leave:manage',
                              'users:read',
                              'recruitment:salary',
                              'surveys:responses:read',
                              'employees:read:self',
                              'attendance:verification:review',
                              'recruitment:read',
                              'overtime:request',
                              'audit:read',
                              'profile:correction:request',
                              'expenses:reimburse',
                              'offboarding:read',
                              'analytics:read',
                              'onboarding:manage',
                              'documents:read',
                              'travel:manage',
                              'payslips:read:self',
                              'employees:read:all',
                              'payroll:process',
                              'employees:read:team',
                              'shifts:manage',
                              'roles:read',
                              'projects:create',
                              'employees:delete',
                              'preboarding:manage',
                              'payroll:configure',
                              'headcount:approve',
                              'learning:manage',
                              'travel:request',
                              'reports:build',
                              'reports:share',
                              'dashboard:org',
                              'org:departments:manage',
                              'security:manage',
                              'recruitment:manage',
                              'reminders:manage',
                              'engagement:manage',
                              'ai:assistant:use',
                              'travel:read:all',
                              'reports:export',
                              'onboarding:read',
                              'surveys:respond',
                              'documents:upload',
                              'attendance:verification:manage',
                              'announcements:manage',
                              'overtime:approve',
                              'attendance:read:all',
                              'employees:read:compensation',
                              'employees:export',
                              'projects:budget',
                              'leave:read:all',
                              'timeline:read:self',
                              'travel:approve',
                              'assets:read:self',
                              'attendance:punch',
                              'polls:manage',
                              'surveys:manage',
                              'headcount:manage',
                              'projects:read:all',
                              'documents:manage',
                              'org:read',
                              'users:invite',
                              'documents:read:sensitive']),
           'employee': ('Employee',
                        ['profile:correction:request',
                         'recognition:create',
                         'org:read',
                         'documents:upload:self',
                         'employees:update:self',
                         'payslips:read:self',
                         'timeline:read:self',
                         'assets:read:self',
                         'attendance:punch',
                         'polls:vote',
                         'travel:request',
                         'leave:request',
                         'employees:read:self',
                         'overtime:request',
                         'ai:assistant:use',
                         'surveys:respond',
                         'expenses:submit']),
           'finance': ('Finance / Accounts',
                       ['profile:correction:request',
                        'recognition:create',
                        'org:read',
                        'expenses:read:all',
                        'expenses:reimburse',
                        'documents:upload:self',
                        'headcount:budget',
                        'employees:update:self',
                        'travel:read:all',
                        'payslips:read:self',
                        'projects:budget',
                        'payslips:read:all',
                        'expenses:approve',
                        'timeline:read:self',
                        'assets:read:self',
                        'billing:read',
                        'payroll:read',
                        'attendance:punch',
                        'payroll:approve',
                        'polls:vote',
                        'headcount:approve',
                        'headcount:read',
                        'travel:request',
                        'leave:request',
                        'employees:read:self',
                        'projects:read:all',
                        'overtime:request',
                        'ai:assistant:use',
                        'surveys:respond',
                        'expenses:submit',
                        'expenses:manage']),
           'hr_admin': ('HR Admin',
                        ['recognition:create',
                         'esignature:send',
                         'documents:upload:self',
                         'employees:update:self',
                         'ai:usage:read',
                         'recruitment:approve',
                         'expenses:approve',
                         'preboarding:read',
                         'offboarding:manage',
                         'recognition:moderate',
                         'org:teams:manage',
                         'reports:read',
                         'timeline:read',
                         'performance:read:all',
                         'workflows:manage',
                         'attendance:manage',
                         'employees:update',
                         'recruitment:notes',
                         'leave:request',
                         'expenses:submit',
                         'users:update',
                         'ai:knowledge:manage',
                         'org:locations:manage',
                         'attendance:correct',
                         'attendance:read:team',
                         'assets:manage',
                         'leave:approve',
                         'users:deactivate',
                         'learning:read:all',
                         'employees:update:compensation',
                         'profile:correction:review',
                         'polls:vote',
                         'employees:create',
                         'dashboard:team',
                         'headcount:read',
                         'users:read',
                         'leave:manage',
                         'assets:read',
                         'recruitment:salary',
                         'performance:manage',
                         'employees:read:self',
                         'attendance:verification:review',
                         'recruitment:read',
                         'overtime:request',
                         'audit:read',
                         'profile:correction:request',
                         'offboarding:read',
                         'analytics:read',
                         'onboarding:manage',
                         'documents:read',
                         'travel:manage',
                         'payslips:read:self',
                         'employees:read:all',
                         'roles:read',
                         'employees:read:team',
                         'shifts:manage',
                         'projects:create',
                         'employees:delete',
                         'preboarding:manage',
                         'learning:manage',
                         'travel:request',
                         'reports:build',
                         'reports:share',
                         'dashboard:org',
                         'org:departments:manage',
                         'recruitment:manage',
                         'reminders:manage',
                         'engagement:manage',
                         'ai:assistant:use',
                         'surveys:respond',
                         'travel:read:all',
                         'reports:export',
                         'documents:upload',
                         'onboarding:read',
                         'attendance:verification:manage',
                         'announcements:manage',
                         'employees:read:compensation',
                         'attendance:read:all',
                         'overtime:approve',
                         'employees:export',
                         'leave:read:all',
                         'timeline:read:self',
                         'assets:read:self',
                         'travel:approve',
                         'attendance:punch',
                         'polls:manage',
                         'surveys:manage',
                         'headcount:manage',
                         'documents:manage',
                         'projects:read:all',
                         'org:read',
                         'users:invite',
                         'documents:read:sensitive']),
           'hr_executive': ('HR Executive',
                            ['profile:correction:request',
                             'recognition:create',
                             'documents:upload:self',
                             'offboarding:read',
                             'employees:update:self',
                             'onboarding:manage',
                             'documents:read',
                             'payslips:read:self',
                             'employees:read:all',
                             'preboarding:read',
                             'projects:create',
                             'reports:read',
                             'timeline:read',
                             'learning:manage',
                             'travel:request',
                             'reports:build',
                             'dashboard:org',
                             'employees:update',
                             'recruitment:manage',
                             'recruitment:notes',
                             'documents:upload',
                             'ai:assistant:use',
                             'surveys:respond',
                             'onboarding:read',
                             'leave:request',
                             'expenses:submit',
                             'travel:read:all',
                             'attendance:correct',
                             'attendance:read:team',
                             'assets:manage',
                             'leave:approve',
                             'attendance:read:all',
                             'employees:export',
                             'learning:read:all',
                             'leave:read:all',
                             'timeline:read:self',
                             'assets:read:self',
                             'profile:correction:review',
                             'travel:approve',
                             'attendance:punch',
                             'polls:vote',
                             'employees:create',
                             'assets:read',
                             'employees:read:self',
                             'recruitment:read',
                             'org:read',
                             'overtime:request']),
           'manager': ('Manager',
                       ['profile:correction:request',
                        'attendance:read:team',
                        'recognition:create',
                        'org:read',
                        'leave:approve',
                        'documents:upload:self',
                        'overtime:approve',
                        'employees:update:self',
                        'payslips:read:self',
                        'expenses:approve',
                        'employees:read:team',
                        'timeline:read:self',
                        'assets:read:self',
                        'travel:approve',
                        'projects:create',
                        'attendance:punch',
                        'polls:vote',
                        'timeline:read',
                        'dashboard:team',
                        'travel:request',
                        'leave:request',
                        'employees:read:self',
                        'overtime:request',
                        'ai:assistant:use',
                        'surveys:respond',
                        'expenses:submit',
                        'attendance:correct']),
           'payroll_admin': ('Payroll Admin',
                             ['profile:correction:request',
                              'recognition:create',
                              'org:read',
                              'documents:upload:self',
                              'employees:read:compensation',
                              'attendance:read:all',
                              'employees:update:self',
                              'payslips:read:self',
                              'employees:read:all',
                              'leave:read:all',
                              'payroll:process',
                              'payslips:read:all',
                              'timeline:read:self',
                              'assets:read:self',
                              'attendance:punch',
                              'polls:vote',
                              'reports:read',
                              'payroll:configure',
                              'travel:request',
                              'leave:request',
                              'dashboard:org',
                              'employees:read:self',
                              'overtime:request',
                              'ai:assistant:use',
                              'surveys:respond',
                              'expenses:submit',
                              'payroll:read']),
           'platform_owner': ('Platform Owner',
                              ['platform:audit:read',
                               'platform:tenants:manage',
                               'platform:plans:manage',
                               'platform:subscriptions:manage',
                               'platform:tenants:read',
                               'platform:billing:read'])},
 'scopes': {'company_admin': 'tenant',
            'employee': 'tenant',
            'finance': 'tenant',
            'hr_admin': 'tenant',
            'hr_executive': 'tenant',
            'manager': 'tenant',
            'payroll_admin': 'tenant',
            'platform_owner': 'platform'}}

PREVIOUS_CATALOGUE = runpy.run_path(str(Path(__file__).with_name("20261030_0030_integration_framework.py")))["CATALOGUE"]
TABLES = (
    "performance_cycles",
    "goals",
    "goal_key_results",
    "performance_reviews",
    "review_feedback",
    "performance_review_events",
    "improvement_plans",
    "improvement_plan_checkins",
    "employee_skills",
    "skill_requirements",
    "courses",
    "course_enrolments",
    "engagement_action_plans",
    "approval_delegations",
)
PERFORMANCE = ("performance.goal_management", "performance.performance_reviews")
LEARNING = ("learning.training_management", "Learning and development", "learning", "Course catalogue, enrolments and assignments, completions, certificates and skills gaps")


def upgrade() -> None:
    # ### commands auto generated by Alembic - please adjust! ###
    op.create_table('approval_delegations',
    sa.Column('delegator_user_id', sa.Uuid(), nullable=False),
    sa.Column('delegate_user_id', sa.Uuid(), nullable=False),
    sa.Column('starts_on', sa.Date(), nullable=False),
    sa.Column('ends_on', sa.Date(), nullable=False),
    sa.Column('reason', sa.String(length=300), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('revoked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('delegate_user_id <> delegator_user_id', name=op.f('ck_approval_delegations_distinct_users')),
    sa.CheckConstraint('ends_on >= starts_on', name=op.f('ck_approval_delegations_period')),
    sa.ForeignKeyConstraint(['delegate_user_id'], ['users.id'], name=op.f('fk_approval_delegations_delegate_user_id_users'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['delegator_user_id'], ['users.id'], name=op.f('fk_approval_delegations_delegator_user_id_users'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_approval_delegations_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_approval_delegations'))
    )
    op.create_index('ix_approval_delegations_active', 'approval_delegations', ['tenant_id', 'delegate_user_id', 'starts_on', 'ends_on'], unique=False)
    op.create_index(op.f('ix_approval_delegations_tenant_id'), 'approval_delegations', ['tenant_id'], unique=False)
    op.create_table('courses',
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('category', sa.String(length=60), nullable=True),
    sa.Column('format', sa.String(length=10), nullable=False),
    sa.Column('duration_hours', sa.Numeric(precision=6, scale=1), nullable=True),
    sa.Column('provider', sa.String(length=120), nullable=True),
    sa.Column('url', sa.String(length=500), nullable=True),
    sa.Column('skills', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='draft', nullable=False),
    sa.Column('certificate_validity_months', sa.SmallInteger(), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("format IN ('online', 'classroom', 'external', 'video')", name=op.f('ck_courses_format')),
    sa.CheckConstraint("status IN ('draft', 'published', 'archived')", name=op.f('ck_courses_status')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_courses_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_courses_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_courses'))
    )
    op.create_index('ix_courses_catalogue', 'courses', ['tenant_id', 'status', 'title'], unique=False)
    op.create_index(op.f('ix_courses_tenant_id'), 'courses', ['tenant_id'], unique=False)
    op.create_table('performance_cycles',
    sa.Column('name', sa.String(length=120), nullable=False),
    sa.Column('kind', sa.String(length=10), nullable=False),
    sa.Column('period_start', sa.Date(), nullable=False),
    sa.Column('period_end', sa.Date(), nullable=False),
    sa.Column('self_review_due', sa.Date(), nullable=True),
    sa.Column('manager_review_due', sa.Date(), nullable=True),
    sa.Column('status', sa.String(length=12), server_default='draft', nullable=False),
    sa.Column('competencies', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('department_ids', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("kind IN ('quarterly', 'annual', 'custom')", name=op.f('ck_performance_cycles_kind')),
    sa.CheckConstraint("status IN ('draft', 'active', 'calibration', 'closed')", name=op.f('ck_performance_cycles_status')),
    sa.CheckConstraint('period_end >= period_start', name=op.f('ck_performance_cycles_period')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_performance_cycles_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_performance_cycles_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_performance_cycles'))
    )
    op.create_index(op.f('ix_performance_cycles_tenant_id'), 'performance_cycles', ['tenant_id'], unique=False)
    op.create_table('engagement_action_plans',
    sa.Column('survey_id', sa.Uuid(), nullable=True),
    sa.Column('department_id', sa.Uuid(), nullable=True),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('finding', sa.Text(), nullable=False),
    sa.Column('actions', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('status', sa.String(length=12), server_default='open', nullable=False),
    sa.Column('owner_user_id', sa.Uuid(), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('open', 'in_progress', 'done', 'cancelled')", name=op.f('ck_engagement_action_plans_status')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_engagement_action_plans_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['department_id'], ['departments.id'], name=op.f('fk_engagement_action_plans_department_id_departments'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['owner_user_id'], ['users.id'], name=op.f('fk_engagement_action_plans_owner_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['survey_id'], ['surveys.id'], name=op.f('fk_engagement_action_plans_survey_id_surveys'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_engagement_action_plans_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_engagement_action_plans'))
    )
    op.create_index(op.f('ix_engagement_action_plans_tenant_id'), 'engagement_action_plans', ['tenant_id'], unique=False)
    op.create_table('skill_requirements',
    sa.Column('designation_id', sa.Uuid(), nullable=False),
    sa.Column('skill', sa.String(length=80), nullable=False),
    sa.Column('required_level', sa.SmallInteger(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('required_level BETWEEN 1 AND 5', name=op.f('ck_skill_requirements_level')),
    sa.ForeignKeyConstraint(['designation_id'], ['designations.id'], name=op.f('fk_skill_requirements_designation_id_designations'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_skill_requirements_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_skill_requirements')),
    sa.UniqueConstraint('designation_id', 'skill', name=op.f('uq_skill_requirements_designation_id_skill'))
    )
    op.create_index(op.f('ix_skill_requirements_tenant_id'), 'skill_requirements', ['tenant_id'], unique=False)
    op.create_table('course_enrolments',
    sa.Column('course_id', sa.Uuid(), nullable=False),
    sa.Column('employee_id', sa.Uuid(), nullable=False),
    sa.Column('source', sa.String(length=8), nullable=False),
    sa.Column('assigned_by', sa.Uuid(), nullable=True),
    sa.Column('due_date', sa.Date(), nullable=True),
    sa.Column('status', sa.String(length=12), server_default='enrolled', nullable=False),
    sa.Column('progress', sa.SmallInteger(), server_default='0', nullable=False),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('score', sa.Numeric(precision=5, scale=2), nullable=True),
    sa.Column('certificate_number', sa.String(length=40), nullable=True),
    sa.Column('certificate_expires_on', sa.Date(), nullable=True),
    sa.Column('certificate_file_id', sa.Uuid(), nullable=True),
    sa.Column('verified_by', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("source IN ('self', 'assigned')", name=op.f('ck_course_enrolments_source')),
    sa.CheckConstraint("status IN ('enrolled', 'in_progress', 'completed', 'cancelled')", name=op.f('ck_course_enrolments_status')),
    sa.CheckConstraint('progress BETWEEN 0 AND 100', name=op.f('ck_course_enrolments_progress')),
    sa.ForeignKeyConstraint(['assigned_by'], ['users.id'], name=op.f('fk_course_enrolments_assigned_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['certificate_file_id'], ['stored_files.id'], name=op.f('fk_course_enrolments_certificate_file_id_stored_files'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['course_id'], ['courses.id'], name=op.f('fk_course_enrolments_course_id_courses'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['employee_id'], ['employees.id'], name=op.f('fk_course_enrolments_employee_id_employees'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_course_enrolments_tenant_id_tenants'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['verified_by'], ['users.id'], name=op.f('fk_course_enrolments_verified_by_users'), ondelete='SET NULL'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_course_enrolments')),
    sa.UniqueConstraint('certificate_number', name=op.f('uq_course_enrolments_certificate_number'))
    )
    op.create_index(op.f('ix_course_enrolments_course_id'), 'course_enrolments', ['course_id'], unique=False)
    op.create_index('ix_course_enrolments_due', 'course_enrolments', ['tenant_id', 'status', 'due_date'], unique=False)
    op.create_index('ix_course_enrolments_employee', 'course_enrolments', ['tenant_id', 'employee_id', 'status'], unique=False)
    op.create_index(op.f('ix_course_enrolments_tenant_id'), 'course_enrolments', ['tenant_id'], unique=False)
    op.create_index('uq_course_enrolments_open', 'course_enrolments', ['course_id', 'employee_id'], unique=True, postgresql_where=sa.text("status IN ('enrolled', 'in_progress')"))
    op.create_table('employee_skills',
    sa.Column('employee_id', sa.Uuid(), nullable=False),
    sa.Column('skill', sa.String(length=80), nullable=False),
    sa.Column('level', sa.SmallInteger(), nullable=False),
    sa.Column('source', sa.String(length=12), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("source IN ('assessment', 'course', 'manual')", name=op.f('ck_employee_skills_source')),
    sa.CheckConstraint('level BETWEEN 1 AND 5', name=op.f('ck_employee_skills_level')),
    sa.ForeignKeyConstraint(['employee_id'], ['employees.id'], name=op.f('fk_employee_skills_employee_id_employees'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_employee_skills_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_employee_skills')),
    sa.UniqueConstraint('employee_id', 'skill', name=op.f('uq_employee_skills_employee_id_skill'))
    )
    op.create_index(op.f('ix_employee_skills_employee_id'), 'employee_skills', ['employee_id'], unique=False)
    op.create_index(op.f('ix_employee_skills_tenant_id'), 'employee_skills', ['tenant_id'], unique=False)
    op.create_table('goals',
    sa.Column('employee_id', sa.Uuid(), nullable=False),
    sa.Column('cycle_id', sa.Uuid(), nullable=True),
    sa.Column('parent_goal_id', sa.Uuid(), nullable=True),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('description', sa.Text(), nullable=False),
    sa.Column('weight', sa.SmallInteger(), server_default='0', nullable=False),
    sa.Column('status', sa.String(length=10), server_default='active', nullable=False),
    sa.Column('progress', sa.SmallInteger(), server_default='0', nullable=False),
    sa.Column('due_date', sa.Date(), nullable=True),
    sa.Column('completed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('draft', 'active', 'completed', 'cancelled')", name=op.f('ck_goals_status')),
    sa.CheckConstraint('progress BETWEEN 0 AND 100', name=op.f('ck_goals_progress')),
    sa.CheckConstraint('weight BETWEEN 0 AND 100', name=op.f('ck_goals_weight')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_goals_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['cycle_id'], ['performance_cycles.id'], name=op.f('fk_goals_cycle_id_performance_cycles'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['employee_id'], ['employees.id'], name=op.f('fk_goals_employee_id_employees'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['parent_goal_id'], ['goals.id'], name=op.f('fk_goals_parent_goal_id_goals'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_goals_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_goals'))
    )
    op.create_index(op.f('ix_goals_cycle_id'), 'goals', ['cycle_id'], unique=False)
    op.create_index('ix_goals_employee', 'goals', ['tenant_id', 'employee_id', 'status'], unique=False)
    op.create_index(op.f('ix_goals_tenant_id'), 'goals', ['tenant_id'], unique=False)
    op.create_table('performance_reviews',
    sa.Column('cycle_id', sa.Uuid(), nullable=False),
    sa.Column('employee_id', sa.Uuid(), nullable=False),
    sa.Column('manager_employee_id', sa.Uuid(), nullable=True),
    sa.Column('status', sa.String(length=16), server_default='self_review', nullable=False),
    sa.Column('self_assessment', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('self_submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('manager_assessment', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('manager_rating', sa.SmallInteger(), nullable=True),
    sa.Column('manager_submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('final_rating', sa.SmallInteger(), nullable=True),
    sa.Column('calibration_note', sa.String(length=1000), nullable=True),
    sa.Column('calibrated_by', sa.Uuid(), nullable=True),
    sa.Column('calibrated_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('acknowledged_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('version', sa.Integer(), server_default='1', nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('self_review', 'manager_review', 'calibration', 'completed')", name=op.f('ck_performance_reviews_status')),
    sa.CheckConstraint('final_rating IS NULL OR final_rating BETWEEN 1 AND 5', name=op.f('ck_performance_reviews_final_rating')),
    sa.CheckConstraint('manager_rating IS NULL OR manager_rating BETWEEN 1 AND 5', name=op.f('ck_performance_reviews_manager_rating')),
    sa.ForeignKeyConstraint(['calibrated_by'], ['users.id'], name=op.f('fk_performance_reviews_calibrated_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['cycle_id'], ['performance_cycles.id'], name=op.f('fk_performance_reviews_cycle_id_performance_cycles'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['employee_id'], ['employees.id'], name=op.f('fk_performance_reviews_employee_id_employees'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['manager_employee_id'], ['employees.id'], name=op.f('fk_performance_reviews_manager_employee_id_employees'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_performance_reviews_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_performance_reviews')),
    sa.UniqueConstraint('cycle_id', 'employee_id', name=op.f('uq_performance_reviews_cycle_id_employee_id'))
    )
    op.create_index('ix_performance_reviews_manager', 'performance_reviews', ['tenant_id', 'manager_employee_id'], unique=False)
    op.create_index(op.f('ix_performance_reviews_tenant_id'), 'performance_reviews', ['tenant_id'], unique=False)
    op.create_table('goal_key_results',
    sa.Column('goal_id', sa.Uuid(), nullable=False),
    sa.Column('title', sa.String(length=200), nullable=False),
    sa.Column('start_value', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('target_value', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('current_value', sa.Numeric(precision=14, scale=2), nullable=False),
    sa.Column('unit', sa.String(length=20), nullable=True),
    sa.Column('position', sa.SmallInteger(), nullable=False),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint('target_value <> start_value', name=op.f('ck_goal_key_results_target')),
    sa.ForeignKeyConstraint(['goal_id'], ['goals.id'], name=op.f('fk_goal_key_results_goal_id_goals'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_goal_key_results_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_goal_key_results'))
    )
    op.create_index(op.f('ix_goal_key_results_goal_id'), 'goal_key_results', ['goal_id'], unique=False)
    op.create_index(op.f('ix_goal_key_results_tenant_id'), 'goal_key_results', ['tenant_id'], unique=False)
    op.create_table('improvement_plans',
    sa.Column('employee_id', sa.Uuid(), nullable=False),
    sa.Column('review_id', sa.Uuid(), nullable=True),
    sa.Column('owner_user_id', sa.Uuid(), nullable=True),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('objectives', postgresql.JSONB(astext_type=sa.Text()), nullable=False),
    sa.Column('start_date', sa.Date(), nullable=False),
    sa.Column('end_date', sa.Date(), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='draft', nullable=False),
    sa.Column('outcome_note', sa.Text(), nullable=True),
    sa.Column('employee_acknowledged_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("status IN ('draft', 'active', 'extended', 'succeeded', 'not_met', 'cancelled')", name=op.f('ck_improvement_plans_status')),
    sa.CheckConstraint('end_date >= start_date', name=op.f('ck_improvement_plans_period')),
    sa.ForeignKeyConstraint(['created_by'], ['users.id'], name=op.f('fk_improvement_plans_created_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['employee_id'], ['employees.id'], name=op.f('fk_improvement_plans_employee_id_employees'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['owner_user_id'], ['users.id'], name=op.f('fk_improvement_plans_owner_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['review_id'], ['performance_reviews.id'], name=op.f('fk_improvement_plans_review_id_performance_reviews'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_improvement_plans_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_improvement_plans'))
    )
    op.create_index('ix_improvement_plans_employee', 'improvement_plans', ['tenant_id', 'employee_id'], unique=False)
    op.create_index(op.f('ix_improvement_plans_tenant_id'), 'improvement_plans', ['tenant_id'], unique=False)
    op.create_table('performance_review_events',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('review_id', sa.Uuid(), nullable=False),
    sa.Column('actor_user_id', sa.Uuid(), nullable=True),
    sa.Column('action', sa.String(length=40), nullable=False),
    sa.Column('from_status', sa.String(length=16), nullable=True),
    sa.Column('to_status', sa.String(length=16), nullable=True),
    sa.Column('note', sa.String(length=1000), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['actor_user_id'], ['users.id'], name=op.f('fk_performance_review_events_actor_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['review_id'], ['performance_reviews.id'], name=op.f('fk_performance_review_events_review_id_performance_reviews'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_performance_review_events_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_performance_review_events'))
    )
    op.create_index(op.f('ix_performance_review_events_review_id'), 'performance_review_events', ['review_id'], unique=False)
    op.create_index(op.f('ix_performance_review_events_tenant_id'), 'performance_review_events', ['tenant_id'], unique=False)
    op.create_table('review_feedback',
    sa.Column('review_id', sa.Uuid(), nullable=False),
    sa.Column('reviewer_user_id', sa.Uuid(), nullable=False),
    sa.Column('relationship', sa.String(length=14), nullable=False),
    sa.Column('status', sa.String(length=10), server_default='requested', nullable=False),
    sa.Column('ratings', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('comments', sa.Text(), nullable=True),
    sa.Column('requested_by', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('submitted_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('id', sa.Uuid(), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.CheckConstraint("relationship IN ('peer', 'direct_report', 'manager', 'other')", name=op.f('ck_review_feedback_relationship')),
    sa.CheckConstraint("status IN ('requested', 'submitted', 'declined')", name=op.f('ck_review_feedback_status')),
    sa.ForeignKeyConstraint(['requested_by'], ['users.id'], name=op.f('fk_review_feedback_requested_by_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['review_id'], ['performance_reviews.id'], name=op.f('fk_review_feedback_review_id_performance_reviews'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['reviewer_user_id'], ['users.id'], name=op.f('fk_review_feedback_reviewer_user_id_users'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_review_feedback_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_review_feedback')),
    sa.UniqueConstraint('review_id', 'reviewer_user_id', name=op.f('uq_review_feedback_review_id_reviewer_user_id'))
    )
    op.create_index(op.f('ix_review_feedback_review_id'), 'review_feedback', ['review_id'], unique=False)
    op.create_index('ix_review_feedback_reviewer', 'review_feedback', ['tenant_id', 'reviewer_user_id', 'status'], unique=False)
    op.create_index(op.f('ix_review_feedback_tenant_id'), 'review_feedback', ['tenant_id'], unique=False)
    op.create_table('improvement_plan_checkins',
    sa.Column('id', sa.BigInteger(), autoincrement=True, nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('plan_id', sa.Uuid(), nullable=False),
    sa.Column('author_user_id', sa.Uuid(), nullable=True),
    sa.Column('note', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.ForeignKeyConstraint(['author_user_id'], ['users.id'], name=op.f('fk_improvement_plan_checkins_author_user_id_users'), ondelete='SET NULL'),
    sa.ForeignKeyConstraint(['plan_id'], ['improvement_plans.id'], name=op.f('fk_improvement_plan_checkins_plan_id_improvement_plans'), ondelete='CASCADE'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name=op.f('fk_improvement_plan_checkins_tenant_id_tenants'), ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_improvement_plan_checkins'))
    )
    op.create_index(op.f('ix_improvement_plan_checkins_plan_id'), 'improvement_plan_checkins', ['plan_id'], unique=False)
    op.create_index(op.f('ix_improvement_plan_checkins_tenant_id'), 'improvement_plan_checkins', ['tenant_id'], unique=False)
    op.add_column('workflow_approvals', sa.Column('decided_on_behalf_of', sa.Uuid(), nullable=True))
    op.add_column('workflow_approvals', sa.Column('reminded_at', sa.DateTime(timezone=True), nullable=True))
    op.create_foreign_key(op.f('fk_workflow_approvals_decided_on_behalf_of_users'), 'workflow_approvals', 'users', ['decided_on_behalf_of'], ['id'], ondelete='SET NULL')
    # ### end Alembic commands ###
    expr = (
        "(current_setting('app.scope', true) = 'system') "
        "OR (tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid)"
    )
    for table in TABLES:
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY rls_tenant ON {table} USING ({expr}) WITH CHECK ({expr})")
    conn = op.get_bind()
    sync_catalogue(conn, **CATALOGUE)
    conn.execute(sa.text("UPDATE features SET implemented = true WHERE key = ANY(:k)"), {"k": list(PERFORMANCE)})
    key, name, category, description = LEARNING
    conn.execute(
        sa.text(
            "INSERT INTO features (id, key, name, category, description, status, implemented) "
            "VALUES (:id, :key, :name, :category, :description, 'active', true) ON CONFLICT (key) DO NOTHING"
        ),
        {"id": uuid.uuid4(), "key": key, "name": name, "category": category, "description": description},
    )
    conn.execute(
        sa.text(
            "INSERT INTO plan_features (plan_version_id, feature_id) "
            "SELECT pf.plan_version_id, f.id FROM plan_features pf "
            "JOIN features base ON base.id = pf.feature_id AND base.key = 'performance.performance_reviews' "
            "CROSS JOIN features f WHERE f.key = :key ON CONFLICT DO NOTHING"
        ),
        {"key": key},
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        sa.text("DELETE FROM plan_features WHERE feature_id IN (SELECT id FROM features WHERE key = :k)"),
        {"k": LEARNING[0]},
    )
    conn.execute(sa.text("DELETE FROM tenant_entitlement_overrides WHERE feature_id IN (SELECT id FROM features WHERE key = :k)"), {"k": LEARNING[0]})
    conn.execute(sa.text("DELETE FROM features WHERE key = :k"), {"k": LEARNING[0]})
    conn.execute(sa.text("UPDATE features SET implemented = false WHERE key = ANY(:k)"), {"k": list(PERFORMANCE)})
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
    # ### commands auto generated by Alembic - please adjust! ###
    op.drop_constraint(op.f('fk_workflow_approvals_decided_on_behalf_of_users'), 'workflow_approvals', type_='foreignkey')
    op.drop_column('workflow_approvals', 'reminded_at')
    op.drop_column('workflow_approvals', 'decided_on_behalf_of')
    op.drop_index(op.f('ix_improvement_plan_checkins_tenant_id'), table_name='improvement_plan_checkins')
    op.drop_index(op.f('ix_improvement_plan_checkins_plan_id'), table_name='improvement_plan_checkins')
    op.drop_table('improvement_plan_checkins')
    op.drop_index(op.f('ix_review_feedback_tenant_id'), table_name='review_feedback')
    op.drop_index('ix_review_feedback_reviewer', table_name='review_feedback')
    op.drop_index(op.f('ix_review_feedback_review_id'), table_name='review_feedback')
    op.drop_table('review_feedback')
    op.drop_index(op.f('ix_performance_review_events_tenant_id'), table_name='performance_review_events')
    op.drop_index(op.f('ix_performance_review_events_review_id'), table_name='performance_review_events')
    op.drop_table('performance_review_events')
    op.drop_index(op.f('ix_improvement_plans_tenant_id'), table_name='improvement_plans')
    op.drop_index('ix_improvement_plans_employee', table_name='improvement_plans')
    op.drop_table('improvement_plans')
    op.drop_index(op.f('ix_goal_key_results_tenant_id'), table_name='goal_key_results')
    op.drop_index(op.f('ix_goal_key_results_goal_id'), table_name='goal_key_results')
    op.drop_table('goal_key_results')
    op.drop_index(op.f('ix_performance_reviews_tenant_id'), table_name='performance_reviews')
    op.drop_index('ix_performance_reviews_manager', table_name='performance_reviews')
    op.drop_table('performance_reviews')
    op.drop_index(op.f('ix_goals_tenant_id'), table_name='goals')
    op.drop_index('ix_goals_employee', table_name='goals')
    op.drop_index(op.f('ix_goals_cycle_id'), table_name='goals')
    op.drop_table('goals')
    op.drop_index(op.f('ix_employee_skills_tenant_id'), table_name='employee_skills')
    op.drop_index(op.f('ix_employee_skills_employee_id'), table_name='employee_skills')
    op.drop_table('employee_skills')
    op.drop_index('uq_course_enrolments_open', table_name='course_enrolments', postgresql_where=sa.text("status IN ('enrolled', 'in_progress')"))
    op.drop_index(op.f('ix_course_enrolments_tenant_id'), table_name='course_enrolments')
    op.drop_index('ix_course_enrolments_employee', table_name='course_enrolments')
    op.drop_index('ix_course_enrolments_due', table_name='course_enrolments')
    op.drop_index(op.f('ix_course_enrolments_course_id'), table_name='course_enrolments')
    op.drop_table('course_enrolments')
    op.drop_index(op.f('ix_skill_requirements_tenant_id'), table_name='skill_requirements')
    op.drop_table('skill_requirements')
    op.drop_index(op.f('ix_engagement_action_plans_tenant_id'), table_name='engagement_action_plans')
    op.drop_table('engagement_action_plans')
    op.drop_index(op.f('ix_performance_cycles_tenant_id'), table_name='performance_cycles')
    op.drop_table('performance_cycles')
    op.drop_index(op.f('ix_courses_tenant_id'), table_name='courses')
    op.drop_index('ix_courses_catalogue', table_name='courses')
    op.drop_table('courses')
    op.drop_index(op.f('ix_approval_delegations_tenant_id'), table_name='approval_delegations')
    op.drop_index('ix_approval_delegations_active', table_name='approval_delegations')
    op.drop_table('approval_delegations')
    # ### end Alembic commands ###
