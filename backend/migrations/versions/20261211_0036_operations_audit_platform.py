"""operations, audit integrity and platform controls

Phase 15. Adds tamper evidence for the audit trail (insert-only hash-chained seals and purge
records; the application role loses UPDATE/DELETE/TRUNCATE on ``audit_logs``; retention removes
only whole sealed ranges through the ``audit_purge`` function), worker job runs, per-minute API
metrics, platform feature flags and incidents, company notification category settings, a
``suspended`` integration status (circuit breaker) and the Phase 15 permissions. Existing data
is unchanged.

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-11 10:00:00
"""

import runpy
from collections.abc import Sequence
from pathlib import Path

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

from app.db.rbac_sync import sync_catalogue

revision: str = "0036"
down_revision: str | None = "0035"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

APP_ROLE = "hrms_app"

# Frozen RBAC catalogue after this revision (generated from app.db.rbac_sync.current_catalogue()).
CATALOGUE = {
    "modules": {
        "advances:approve": "advances",
        "advances:disburse": "advances",
        "advances:manage": "advances",
        "advances:read:all": "advances",
        "advances:request:self": "advances",
        "ai:assistant:use": "ai",
        "ai:knowledge:manage": "ai",
        "ai:usage:read": "ai",
        "analytics:read": "analytics",
        "announcements:manage": "announcements",
        "assets:manage": "assets",
        "assets:read": "assets",
        "assets:read:self": "assets",
        "attendance:correct": "attendance",
        "attendance:manage": "attendance",
        "attendance:punch": "attendance",
        "attendance:read:all": "attendance",
        "attendance:read:team": "attendance",
        "attendance:verification:manage": "attendance",
        "attendance:verification:review": "attendance",
        "audit:export": "audit",
        "audit:manage": "audit",
        "audit:read": "audit",
        "billing:manage": "billing",
        "billing:read": "billing",
        "dashboard:org": "dashboard",
        "dashboard:team": "dashboard",
        "documents:manage": "documents",
        "documents:read": "documents",
        "documents:read:sensitive": "documents",
        "documents:upload": "documents",
        "documents:upload:self": "documents",
        "employees:create": "employees",
        "employees:delete": "employees",
        "employees:export": "employees",
        "employees:read:all": "employees",
        "employees:read:compensation": "employees",
        "employees:read:self": "employees",
        "employees:read:team": "employees",
        "employees:update": "employees",
        "employees:update:compensation": "employees",
        "employees:update:self": "employees",
        "engagement:manage": "engagement",
        "esignature:configure": "esignature",
        "esignature:send": "esignature",
        "expenses:approve": "expenses",
        "expenses:manage": "expenses",
        "expenses:read:all": "expenses",
        "expenses:reimburse": "expenses",
        "expenses:submit": "expenses",
        "headcount:approve": "headcount",
        "headcount:budget": "headcount",
        "headcount:manage": "headcount",
        "headcount:read": "headcount",
        "integrations:manage": "integrations",
        "learning:manage": "learning",
        "learning:read:all": "learning",
        "leave:approve": "leave",
        "leave:encashment:approve": "leave",
        "leave:encashment:manage": "leave",
        "leave:manage": "leave",
        "leave:read:all": "leave",
        "leave:request": "leave",
        "loans:approve": "loans",
        "loans:disburse": "loans",
        "loans:manage": "loans",
        "loans:read:all": "loans",
        "loans:request:self": "loans",
        "notifications:manage": "notifications",
        "offboarding:clearance": "offboarding",
        "offboarding:manage": "offboarding",
        "offboarding:read": "offboarding",
        "onboarding:manage": "onboarding",
        "onboarding:read": "onboarding",
        "operations:read": "operations",
        "org:departments:manage": "org",
        "org:locations:manage": "org",
        "org:read": "org",
        "org:settings:manage": "org",
        "org:teams:manage": "org",
        "overtime:approve": "overtime",
        "overtime:request": "overtime",
        "payroll:approve": "payroll",
        "payroll:arrears:approve": "payroll",
        "payroll:arrears:manage": "payroll",
        "payroll:compliance:approve": "payroll",
        "payroll:compliance:manage": "payroll",
        "payroll:configure": "payroll",
        "payroll:process": "payroll",
        "payroll:read": "payroll",
        "payroll:statutory:manage": "payroll",
        "payroll:statutory:read": "payroll",
        "payslips:read:all": "payslips",
        "payslips:read:self": "payslips",
        "performance:manage": "performance",
        "performance:read:all": "performance",
        "platform:audit:read": "platform",
        "platform:billing:read": "platform",
        "platform:flags:manage": "platform",
        "platform:incidents:manage": "platform",
        "platform:operations:read": "platform",
        "platform:plans:manage": "platform",
        "platform:subscriptions:manage": "platform",
        "platform:tenants:manage": "platform",
        "platform:tenants:read": "platform",
        "polls:manage": "polls",
        "polls:vote": "polls",
        "preboarding:manage": "preboarding",
        "preboarding:read": "preboarding",
        "profile:correction:request": "profile",
        "profile:correction:review": "profile",
        "projects:budget": "projects",
        "projects:create": "projects",
        "projects:read:all": "projects",
        "recognition:create": "recognition",
        "recognition:moderate": "recognition",
        "recruitment:approve": "recruitment",
        "recruitment:manage": "recruitment",
        "recruitment:notes": "recruitment",
        "recruitment:read": "recruitment",
        "recruitment:salary": "recruitment",
        "reminders:manage": "reminders",
        "reports:build": "reports",
        "reports:export": "reports",
        "reports:read": "reports",
        "reports:share": "reports",
        "roles:manage": "roles",
        "roles:read": "roles",
        "security:manage": "security",
        "settlement:approve": "settlement",
        "settlement:manage": "settlement",
        "settlement:policy:approve": "settlement",
        "settlement:policy:manage": "settlement",
        "settlement:read": "settlement",
        "settlement:review": "settlement",
        "shifts:manage": "shifts",
        "surveys:manage": "surveys",
        "surveys:respond": "surveys",
        "surveys:responses:read": "surveys",
        "tax:declarations:review": "tax",
        "tax:declare:self": "tax",
        "timeline:read": "timeline",
        "timeline:read:self": "timeline",
        "travel:approve": "travel",
        "travel:manage": "travel",
        "travel:read:all": "travel",
        "travel:request": "travel",
        "users:deactivate": "users",
        "users:invite": "users",
        "users:read": "users",
        "users:update": "users",
        "workflows:manage": "workflows",
    },
    "permissions": {
        "advances:approve": "Decide salary advance approval stages (own reporting line unless advances:read:all)",
        "advances:disburse": "Record confirmed salary advance disbursements",
        "advances:manage": "Manage advance types and record recoveries, reschedules and reversals",
        "advances:read:all": "View every employee's salary advances and recoveries",
        "advances:request:self": "Request salary advances and view one's own advances",
        "ai:assistant:use": "Use the AI assistant (answers and tools are limited to one's own permissions)",
        "ai:knowledge:manage": "Manage the policy documents the assistant may cite",
        "ai:usage:read": "View AI usage and cost figures for the company",
        "analytics:read": "View company-wide people analytics (aggregated)",
        "announcements:manage": "Write, publish and archive company announcements",
        "assets:manage": "Create assets, assign, transfer, return and retire them",
        "assets:read": "View all company assets, assignments and history",
        "assets:read:self": "View company assets assigned to oneself",
        "attendance:correct": "Approve or reject attendance corrections of employees the user can see",
        "attendance:manage": "Change attendance policies and recalculate attendance",
        "attendance:punch": "Clock in and out, view own attendance and request corrections",
        "attendance:read:all": "View attendance of every employee",
        "attendance:read:team": "View attendance of the user's reporting line",
        "attendance:verification:manage": "Configure selfie and location checks, work-location "
        "geofences and exemptions",
        "attendance:verification:review": "View attendance selfies and precise locations and review them",
        "audit:export": "Export the company audit trail (the export is itself audited)",
        "audit:manage": "Set audit retention and verify the integrity of the audit trail",
        "audit:read": "View the company audit trail",
        "billing:manage": "Change, pay for or cancel the company's subscription",
        "billing:read": "View the company's subscription, usage and invoices",
        "dashboard:org": "View company-wide workforce analytics",
        "dashboard:team": "View team analytics",
        "documents:manage": "Rename, review, archive documents and manage document categories",
        "documents:read": "View and download employee documents (non-sensitive categories)",
        "documents:read:sensitive": "View and download sensitive documents, e.g. identity papers",
        "documents:upload": "Upload documents for employees",
        "documents:upload:self": "Upload documents to one's own employee record",
        "employees:create": "Create employees",
        "employees:delete": "Archive employees",
        "employees:export": "Export the employee directory (fields the user may see)",
        "employees:read:all": "View every employee in the company",
        "employees:read:compensation": "View salary (CTC) of employees",
        "employees:read:self": "View the user's own employee record",
        "employees:read:team": "View employees in the user's reporting line",
        "employees:update": "Update employee records, including department, location and manager",
        "employees:update:compensation": "Change salary (CTC) of employees",
        "employees:update:self": "Update own contact details",
        "engagement:manage": "Manage engagement action plans and view engagement trends",
        "esignature:configure": "Configure the company's e-signature provider",
        "esignature:send": "Send employee documents for e-signature and follow their status",
        "expenses:approve": "Approve or reject expense claims of employees the user can see",
        "expenses:manage": "Manage expense categories and limits",
        "expenses:read:all": "View every employee's expense claims",
        "expenses:reimburse": "Record reimbursement of approved expense claims",
        "expenses:submit": "Submit expense claims with receipts",
        "headcount:approve": "Approve or reject headcount scenarios (never one the user submitted)",
        "headcount:budget": "See and edit budgets of planned positions",
        "headcount:manage": "Create and edit headcount scenarios and submit them for approval",
        "headcount:read": "View headcount plans and the planning dashboard",
        "integrations:manage": "Configure integrations, outbound webhooks and inbound webhook endpoints",
        "learning:manage": "Manage the course catalogue and assign training to anyone",
        "learning:read:all": "Read every employee's training records",
        "leave:approve": "Approve or reject leave of employees the user can see",
        "leave:encashment:approve": "Approve leave encashment policies and encashments (never one the user drafted)",
        "leave:encashment:manage": "Draft leave encashment policies and calculate encashments",
        "leave:manage": "Manage leave types and policies and adjust balances",
        "leave:read:all": "View leave requests and balances of every employee",
        "leave:request": "Request leave and view own balances",
        "loans:approve": "Decide loan approval stages (reporting line only, unless loans:read:all is held too)",
        "loans:disburse": "Record confirmed loan disbursements",
        "loans:manage": "Manage loan types and record repayments, restructures, closures and reversals",
        "loans:read:all": "View every employee's loans, schedules and repayments",
        "loans:request:self": "Apply for employee loans and view one's own loans",
        "notifications:manage": "Set company notification channels and e-mail wording per category",
        "offboarding:clearance": "Decide exit clearances for the departments the user's role is responsible for",
        "offboarding:manage": "Start, change and finalise offboarding, including exit reasons",
        "offboarding:read": "View offboarding checklists (without exit reasons)",
        "onboarding:manage": "Start, change and complete onboarding checklists",
        "onboarding:read": "View onboarding checklists",
        "operations:read": "View the operations dashboard (workflows, approvals, deliveries, jobs, API errors)",
        "org:departments:manage": "Create, change and deactivate departments and designations",
        "org:locations:manage": "Create, change and deactivate locations",
        "org:read": "View the company profile and organisation structure",
        "org:settings:manage": "Change the company profile, logo and settings",
        "org:teams:manage": "Create, change and deactivate teams and their members",
        "overtime:approve": "Approve or reject overtime of employees the user can see",
        "overtime:request": "Claim overtime",
        "payroll:approve": "Approve payroll runs (never one the user processed)",
        "payroll:arrears:approve": "Approve or reject salary arrears (never ones the user calculated)",
        "payroll:arrears:manage": "Create, calculate, validate and include salary arrears in payroll",
        "payroll:compliance:approve": "Approve or reject statutory rule versions (never one the "
        "user drafted or submitted)",
        "payroll:compliance:manage": "Draft and submit statutory rule versions (rates, ceilings, slabs)",
        "payroll:configure": "Change payroll settings, pay components and salary configurations",
        "payroll:process": "Create, calculate and submit payroll runs and record adjustments and payments",
        "payroll:read": "View payroll runs, salary configurations and payroll reports",
        "payroll:statutory:manage": "Change statutory profiles and reveal PAN, UAN and ESI numbers (audited)",
        "payroll:statutory:read": "View statutory profiles (identifiers masked), contributions and statutory reports",
        "payslips:read:all": "View and download every employee's payslips",
        "payslips:read:self": "View and download own payslips",
        "performance:manage": "Run performance cycles, calibrate ratings, manage improvement plans and skill needs",
        "performance:read:all": "Read every employee's goals, reviews, 360 feedback (with names) and improvement plans",
        "platform:audit:read": "View platform-level audit events",
        "platform:billing:read": "View subscriptions, invoices, payments and revenue",
        "platform:flags:manage": "Turn platform-wide feature switches on or off",
        "platform:incidents:manage": "Open, update and resolve platform incidents shown to companies",
        "platform:operations:read": "View platform operations: tenant health, jobs, deliveries, API metrics",
        "platform:plans:manage": "Create, publish and archive plans and their features",
        "platform:subscriptions:manage": "Change, cancel, suspend and override company subscriptions",
        "platform:tenants:manage": "Activate or deactivate companies",
        "platform:tenants:read": "View registered companies and platform statistics",
        "polls:manage": "Create, publish, close, archive and delete polls and see all results",
        "polls:vote": "Answer company polls one is in the audience of",
        "preboarding:manage": "Create pre-boarding records, invite candidates and complete joining",
        "preboarding:read": "View pre-boarding records (without HR notes unless managing)",
        "profile:correction:request": "Ask HR to correct official fields of one's employee record",
        "profile:correction:review": "Approve or reject profile correction requests (applies the change)",
        "projects:budget": "See and edit project budgets and effort costs",
        "projects:create": "Create projects",
        "projects:read:all": "View every project in the company (otherwise only projects one is a member of)",
        "recognition:create": "Recognise colleagues and report inappropriate posts",
        "recognition:moderate": "Hide, restore and remove recognition posts and manage categories",
        "recruitment:approve": "Approve job requisitions and offers",
        "recruitment:manage": "Create and edit requisitions and candidates, move applications, schedule interviews",
        "recruitment:notes": "Read and write private recruiter notes and all interview feedback",
        "recruitment:read": "View job requisitions, candidates and applications (contact details included)",
        "recruitment:salary": "See salary ranges of requisitions and offer amounts",
        "reminders:manage": "Configure automatic reminder rules",
        "reports:build": "Build custom reports from the fields one may see",
        "reports:export": "Export HR reports as CSV",
        "reports:read": "View HR reports",
        "reports:share": "Share custom reports with company roles",
        "roles:manage": "Create, change and deactivate custom roles",
        "roles:read": "View roles and their permissions",
        "security:manage": "Configure single sign-on and mobile OTP sign-in",
        "settlement:approve": "Finance and final approval of Full & Final settlements and gratuity",
        "settlement:manage": "Record exit details and draft and calculate Full & Final settlements, gratuity and items",
        "settlement:policy:approve": "Approve exit and settlement policies (never one the user drafted)",
        "settlement:policy:manage": "Draft exit and settlement policies (notice, clearance departments)",
        "settlement:read": "View exits, clearances and Full & Final settlements",
        "settlement:review": "HR review of Full & Final settlements (never one the user calculated)",
        "shifts:manage": "Manage shifts, shift assignments, work calendars and holidays",
        "surveys:manage": "Create, open, close and archive surveys and see aggregated results",
        "surveys:respond": "Answer surveys one is invited to",
        "surveys:responses:read": "Read individual answers of identifiable (non-anonymous) surveys",
        "tax:declarations:review": "Review, approve and reject employees' tax declarations and investment proofs",
        "tax:declare:self": "Submit one's own tax regime choice, declarations and investment proofs",
        "timeline:read": "View the timeline of employees the user can see",
        "timeline:read:self": "View one's own employee timeline",
        "travel:approve": "Approve or reject travel requests of employees the user can see",
        "travel:manage": "Mark approved trips completed",
        "travel:read:all": "View every travel request and approved travel budgets",
        "travel:request": "Submit and withdraw own travel requests",
        "users:deactivate": "Deactivate, reactivate and unlock users",
        "users:invite": "Invite users and run bulk imports",
        "users:read": "View company users and invitations",
        "users:update": "Change users' roles",
        "workflows:manage": "Create, publish, pause and retry workflows and see their runs",
    },
    "role_descriptions": {
        "company_admin": "Account owner: every company permission, including billing, roles and salaries.",
        "employee": "Own record, attendance, leave, overtime, payslips and expenses.",
        "finance": "Payroll approval, expense reimbursement and read-only billing.",
        "hr_admin": "People and organisation administration, users and invitations, salaries.",
        "hr_executive": "Day-to-day employee records without salaries.",
        "manager": "Their reporting line only, including leave, attendance, overtime and expense approvals.",
        "payroll_admin": "Payroll configuration and processing, salaries, attendance and leave (read).",
        "platform_owner": "ConnectHiveCRM platform administration. No access to company employee data.",
    },
    "roles": {
        "company_admin": (
            "Company Admin",
            [
                "expenses:read:all",
                "recruitment:notes",
                "profile:correction:review",
                "dashboard:org",
                "travel:read:all",
                "org:read",
                "loans:request:self",
                "operations:read",
                "audit:manage",
                "reports:share",
                "offboarding:manage",
                "assets:manage",
                "preboarding:manage",
                "ai:usage:read",
                "advances:disburse",
                "onboarding:read",
                "attendance:correct",
                "settlement:manage",
                "surveys:respond",
                "headcount:approve",
                "org:departments:manage",
                "analytics:read",
                "documents:upload:self",
                "payroll:statutory:read",
                "ai:knowledge:manage",
                "payroll:statutory:manage",
                "employees:read:all",
                "users:invite",
                "attendance:manage",
                "payroll:approve",
                "attendance:punch",
                "advances:manage",
                "engagement:manage",
                "documents:read:sensitive",
                "esignature:send",
                "travel:manage",
                "timeline:read",
                "users:read",
                "leave:encashment:approve",
                "expenses:manage",
                "settlement:policy:manage",
                "reports:read",
                "payroll:compliance:manage",
                "travel:request",
                "offboarding:read",
                "surveys:manage",
                "attendance:verification:review",
                "recruitment:approve",
                "leave:manage",
                "tax:declare:self",
                "overtime:approve",
                "payroll:process",
                "leave:approve",
                "learning:manage",
                "org:settings:manage",
                "billing:manage",
                "timeline:read:self",
                "roles:manage",
                "attendance:read:team",
                "users:update",
                "integrations:manage",
                "payroll:compliance:approve",
                "learning:read:all",
                "projects:read:all",
                "advances:read:all",
                "expenses:submit",
                "polls:manage",
                "shifts:manage",
                "employees:read:team",
                "advances:request:self",
                "loans:approve",
                "employees:create",
                "leave:request",
                "esignature:configure",
                "leave:encashment:manage",
                "settlement:review",
                "documents:read",
                "documents:upload",
                "expenses:approve",
                "reports:build",
                "performance:read:all",
                "payroll:arrears:manage",
                "recruitment:manage",
                "polls:vote",
                "payroll:read",
                "announcements:manage",
                "attendance:read:all",
                "onboarding:manage",
                "settlement:read",
                "settlement:policy:approve",
                "advances:approve",
                "security:manage",
                "reports:export",
                "assets:read",
                "recruitment:salary",
                "employees:update",
                "employees:delete",
                "overtime:request",
                "headcount:budget",
                "performance:manage",
                "employees:update:compensation",
                "workflows:manage",
                "users:deactivate",
                "dashboard:team",
                "offboarding:clearance",
                "payroll:configure",
                "expenses:reimburse",
                "payslips:read:self",
                "assets:read:self",
                "audit:read",
                "ai:assistant:use",
                "headcount:manage",
                "employees:update:self",
                "notifications:manage",
                "org:locations:manage",
                "employees:read:self",
                "recognition:create",
                "payroll:arrears:approve",
                "surveys:responses:read",
                "projects:create",
                "leave:read:all",
                "org:teams:manage",
                "loans:manage",
                "preboarding:read",
                "headcount:read",
                "settlement:approve",
                "employees:read:compensation",
                "recognition:moderate",
                "recruitment:read",
                "projects:budget",
                "audit:export",
                "payslips:read:all",
                "loans:read:all",
                "documents:manage",
                "roles:read",
                "attendance:verification:manage",
                "reminders:manage",
                "employees:export",
                "travel:approve",
                "billing:read",
                "profile:correction:request",
                "tax:declarations:review",
                "loans:disburse",
            ],
        ),
        "employee": (
            "Employee",
            [
                "timeline:read:self",
                "employees:update:self",
                "overtime:request",
                "employees:read:self",
                "recognition:create",
                "org:read",
                "documents:upload:self",
                "loans:request:self",
                "polls:vote",
                "travel:request",
                "payslips:read:self",
                "assets:read:self",
                "expenses:submit",
                "ai:assistant:use",
                "profile:correction:request",
                "advances:request:self",
                "tax:declare:self",
                "attendance:punch",
                "leave:request",
                "surveys:respond",
            ],
        ),
        "finance": (
            "Finance / Accounts",
            [
                "expenses:read:all",
                "employees:update:self",
                "expenses:approve",
                "leave:encashment:approve",
                "employees:read:self",
                "expenses:manage",
                "recognition:create",
                "payroll:arrears:approve",
                "travel:read:all",
                "org:read",
                "loans:request:self",
                "polls:vote",
                "payroll:read",
                "travel:request",
                "advances:disburse",
                "tax:declare:self",
                "headcount:read",
                "settlement:read",
                "settlement:policy:approve",
                "surveys:respond",
                "settlement:approve",
                "timeline:read:self",
                "headcount:approve",
                "projects:budget",
                "advances:approve",
                "overtime:request",
                "payslips:read:all",
                "loans:read:all",
                "headcount:budget",
                "payroll:compliance:approve",
                "documents:upload:self",
                "offboarding:clearance",
                "payroll:statutory:read",
                "expenses:reimburse",
                "projects:read:all",
                "payslips:read:self",
                "billing:read",
                "assets:read:self",
                "advances:read:all",
                "expenses:submit",
                "ai:assistant:use",
                "profile:correction:request",
                "advances:request:self",
                "payroll:approve",
                "attendance:punch",
                "loans:approve",
                "leave:request",
                "loans:disburse",
            ],
        ),
        "hr_admin": (
            "HR Admin",
            [
                "recruitment:notes",
                "documents:upload",
                "profile:correction:review",
                "expenses:approve",
                "reports:build",
                "dashboard:org",
                "performance:read:all",
                "travel:read:all",
                "org:read",
                "loans:request:self",
                "operations:read",
                "recruitment:manage",
                "polls:vote",
                "reports:share",
                "offboarding:manage",
                "assets:manage",
                "preboarding:manage",
                "announcements:manage",
                "attendance:read:all",
                "ai:usage:read",
                "onboarding:manage",
                "settlement:read",
                "settlement:manage",
                "onboarding:read",
                "surveys:respond",
                "attendance:correct",
                "org:departments:manage",
                "advances:approve",
                "reports:export",
                "assets:read",
                "recruitment:salary",
                "overtime:request",
                "employees:update",
                "employees:delete",
                "analytics:read",
                "performance:manage",
                "employees:update:compensation",
                "workflows:manage",
                "documents:upload:self",
                "users:deactivate",
                "dashboard:team",
                "offboarding:clearance",
                "ai:knowledge:manage",
                "employees:read:all",
                "users:invite",
                "attendance:manage",
                "payslips:read:self",
                "assets:read:self",
                "audit:read",
                "ai:assistant:use",
                "attendance:punch",
                "engagement:manage",
                "headcount:manage",
                "documents:read:sensitive",
                "esignature:send",
                "travel:manage",
                "employees:update:self",
                "notifications:manage",
                "timeline:read",
                "users:read",
                "org:locations:manage",
                "employees:read:self",
                "settlement:policy:manage",
                "recognition:create",
                "reports:read",
                "projects:create",
                "leave:read:all",
                "org:teams:manage",
                "travel:request",
                "attendance:verification:review",
                "surveys:manage",
                "offboarding:read",
                "recruitment:approve",
                "leave:manage",
                "tax:declare:self",
                "preboarding:read",
                "headcount:read",
                "overtime:approve",
                "learning:manage",
                "leave:approve",
                "timeline:read:self",
                "employees:read:compensation",
                "recognition:moderate",
                "recruitment:read",
                "attendance:read:team",
                "loans:read:all",
                "roles:read",
                "users:update",
                "documents:manage",
                "attendance:verification:manage",
                "reminders:manage",
                "employees:export",
                "learning:read:all",
                "travel:approve",
                "projects:read:all",
                "advances:read:all",
                "expenses:submit",
                "profile:correction:request",
                "polls:manage",
                "advances:request:self",
                "shifts:manage",
                "employees:read:team",
                "loans:approve",
                "employees:create",
                "leave:request",
                "leave:encashment:manage",
                "settlement:review",
                "documents:read",
            ],
        ),
        "hr_executive": (
            "HR Executive",
            [
                "timeline:read",
                "employees:update:self",
                "documents:upload",
                "recruitment:notes",
                "profile:correction:review",
                "employees:read:self",
                "reports:build",
                "recognition:create",
                "dashboard:org",
                "travel:read:all",
                "org:read",
                "reports:read",
                "loans:request:self",
                "recruitment:manage",
                "polls:vote",
                "projects:create",
                "leave:read:all",
                "travel:request",
                "assets:manage",
                "offboarding:read",
                "attendance:read:all",
                "preboarding:read",
                "tax:declare:self",
                "onboarding:manage",
                "learning:manage",
                "onboarding:read",
                "leave:approve",
                "attendance:correct",
                "surveys:respond",
                "settlement:read",
                "timeline:read:self",
                "recruitment:read",
                "assets:read",
                "attendance:read:team",
                "overtime:request",
                "employees:update",
                "documents:upload:self",
                "employees:export",
                "learning:read:all",
                "offboarding:clearance",
                "travel:approve",
                "employees:read:all",
                "payslips:read:self",
                "assets:read:self",
                "expenses:submit",
                "ai:assistant:use",
                "profile:correction:request",
                "advances:request:self",
                "attendance:punch",
                "employees:create",
                "leave:request",
                "documents:read",
            ],
        ),
        "manager": (
            "Manager",
            [
                "timeline:read",
                "employees:update:self",
                "expenses:approve",
                "employees:read:self",
                "recognition:create",
                "org:read",
                "loans:request:self",
                "polls:vote",
                "projects:create",
                "travel:request",
                "tax:declare:self",
                "overtime:approve",
                "leave:approve",
                "attendance:correct",
                "surveys:respond",
                "timeline:read:self",
                "advances:approve",
                "attendance:read:team",
                "overtime:request",
                "documents:upload:self",
                "dashboard:team",
                "offboarding:clearance",
                "travel:approve",
                "payslips:read:self",
                "assets:read:self",
                "expenses:submit",
                "ai:assistant:use",
                "profile:correction:request",
                "advances:request:self",
                "employees:read:team",
                "attendance:punch",
                "loans:approve",
                "leave:request",
            ],
        ),
        "payroll_admin": (
            "Payroll Admin",
            [
                "employees:update:self",
                "employees:read:self",
                "recognition:create",
                "dashboard:org",
                "org:read",
                "reports:read",
                "loans:request:self",
                "payroll:arrears:manage",
                "polls:vote",
                "payroll:compliance:manage",
                "leave:read:all",
                "payroll:read",
                "travel:request",
                "attendance:read:all",
                "loans:manage",
                "tax:declare:self",
                "payroll:process",
                "settlement:read",
                "settlement:manage",
                "surveys:respond",
                "timeline:read:self",
                "employees:read:compensation",
                "overtime:request",
                "payslips:read:all",
                "loans:read:all",
                "documents:upload:self",
                "offboarding:clearance",
                "payroll:statutory:read",
                "payroll:configure",
                "payroll:statutory:manage",
                "employees:read:all",
                "payslips:read:self",
                "advances:read:all",
                "assets:read:self",
                "expenses:submit",
                "ai:assistant:use",
                "profile:correction:request",
                "advances:request:self",
                "tax:declarations:review",
                "attendance:punch",
                "advances:manage",
                "leave:request",
                "leave:encashment:manage",
            ],
        ),
        "platform_owner": (
            "Platform Owner",
            [
                "platform:incidents:manage",
                "platform:flags:manage",
                "platform:tenants:manage",
                "platform:subscriptions:manage",
                "platform:billing:read",
                "platform:audit:read",
                "platform:plans:manage",
                "platform:tenants:read",
                "platform:operations:read",
            ],
        ),
    },
    "scopes": {
        "company_admin": "tenant",
        "employee": "tenant",
        "finance": "tenant",
        "hr_admin": "tenant",
        "hr_executive": "tenant",
        "manager": "tenant",
        "payroll_admin": "tenant",
        "platform_owner": "platform",
    },
}
PREVIOUS_CATALOGUE = runpy.run_path(str(Path(__file__).with_name("20261207_0035_loans_arrears_settlement.py")))[
    "CATALOGUE"
]

SYSTEM = "current_setting('app.scope', true) = 'system'"
PLATFORM = "current_setting('app.scope', true) = 'platform'"
TENANT = "tenant_id = nullif(current_setting('app.tenant_id', true), '')::uuid"
INSERT_ONLY = ("audit_logs", "audit_seals", "audit_purges")

PURGE_FUNCTION = """
CREATE FUNCTION audit_purge(p_scope text, p_through_seq integer, p_retention_days integer)
RETURNS integer
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = public, pg_temp
AS $$
DECLARE
    v_seal audit_seals%ROWTYPE;
    v_newest timestamptz;
    v_count integer;
    v_tenant uuid;
BEGIN
    IF p_retention_days IS NULL OR p_retention_days < 365 THEN
        RAISE EXCEPTION 'retention must be at least 365 days';
    END IF;
    SELECT * INTO v_seal FROM audit_seals WHERE scope = p_scope AND seq = p_through_seq;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'unknown seal';
    END IF;
    v_tenant := v_seal.tenant_id;
    IF p_scope <> 'platform' AND v_tenant IS NULL THEN
        RAISE EXCEPTION 'scope mismatch';
    END IF;
    -- The caller may only purge its own company's trail (or anything from system scope), and only
    -- with the retention period that company configured.
    IF coalesce(current_setting('app.scope', true), '') <> 'system' AND NOT (
        current_setting('app.scope', true) = 'tenant'
        AND v_tenant IS NOT NULL
        AND current_setting('app.tenant_id', true) = v_tenant::text
    ) THEN
        RAISE EXCEPTION 'not allowed in this scope';
    END IF;
    IF v_tenant IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM company_settings
         WHERE tenant_id = v_tenant AND key = 'audit_retention_days'
           AND (value ->> 'v') ~ '^[0-9]+$' AND (value ->> 'v')::integer = p_retention_days
    ) THEN
        RAISE EXCEPTION 'retention does not match the company setting';
    END IF;
    SELECT max(created_at) INTO v_newest FROM audit_logs
     WHERE id <= v_seal.to_id
       AND ((v_tenant IS NULL AND tenant_id IS NULL) OR tenant_id = v_tenant);
    IF v_newest IS NOT NULL AND v_newest >= now() - make_interval(days => p_retention_days) THEN
        RAISE EXCEPTION 'rows in this range are inside the retention period';
    END IF;
    DELETE FROM audit_logs
     WHERE id <= v_seal.to_id
       AND ((v_tenant IS NULL AND tenant_id IS NULL) OR tenant_id = v_tenant);
    GET DIAGNOSTICS v_count = ROW_COUNT;
    INSERT INTO audit_purges (tenant_id, scope, through_id, through_seq, row_count, retention_days)
    VALUES (v_tenant, p_scope, v_seal.to_id, v_seal.seq, v_count, p_retention_days);
    RETURN v_count;
END
$$
"""


def _check(table: str, name: str, expr: str) -> None:
    op.drop_constraint(op.f(f"ck_{table}_{name}"), table, type_="check")
    op.create_check_constraint(op.f(f"ck_{table}_{name}"), table, expr)


def upgrade() -> None:
    op.create_table(
        "audit_seals",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("scope", sa.String(length=36), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("from_id", sa.BigInteger(), nullable=False),
        sa.Column("to_id", sa.BigInteger(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("rows_digest", sa.String(length=64), nullable=False),
        sa.Column("prev_digest", sa.String(length=64), nullable=True),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("to_id > from_id", name=op.f("ck_audit_seals_range")),
        sa.CheckConstraint("row_count >= 0", name=op.f("ck_audit_seals_row_count")),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_audit_seals_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_seals")),
        sa.UniqueConstraint("scope", "seq", name=op.f("uq_audit_seals_scope_seq")),
    )
    op.create_index(op.f("ix_audit_seals_tenant_id"), "audit_seals", ["tenant_id"], unique=False)
    op.create_table(
        "audit_purges",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("scope", sa.String(length=36), nullable=False),
        sa.Column("through_id", sa.BigInteger(), nullable=False),
        sa.Column("through_seq", sa.Integer(), nullable=False),
        sa.Column("row_count", sa.Integer(), nullable=False),
        sa.Column("retention_days", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_audit_purges_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_purges")),
    )
    op.create_index(op.f("ix_audit_purges_tenant_id"), "audit_purges", ["tenant_id"], unique=False)
    op.create_table(
        "worker_job_runs",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("job", sa.String(length=40), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("ok", sa.Boolean(), nullable=False),
        sa.Column("processed", sa.Integer(), server_default="0", nullable=False),
        sa.Column("error", sa.String(length=120), nullable=True),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_worker_job_runs")),
    )
    op.create_index("ix_worker_job_runs_job_started", "worker_job_runs", ["job", "started_at"], unique=False)
    op.create_index(op.f("ix_worker_job_runs_started_at"), "worker_job_runs", ["started_at"], unique=False)
    op.create_table(
        "api_metrics",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("bucket", sa.DateTime(timezone=True), nullable=False),
        sa.Column("tenant_id", sa.Uuid(), nullable=True),
        sa.Column("scope", sa.String(length=36), nullable=False),
        sa.Column("method", sa.String(length=7), nullable=False),
        sa.Column("route", sa.String(length=200), nullable=False),
        sa.Column("status_class", sa.SmallInteger(), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.Column("total_ms", sa.BigInteger(), nullable=False),
        sa.Column("max_ms", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"], ["tenants.id"], name=op.f("fk_api_metrics_tenant_id_tenants"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_api_metrics")),
        sa.UniqueConstraint(
            "bucket",
            "scope",
            "method",
            "route",
            "status_class",
            name=op.f("uq_api_metrics_bucket_scope_method_route_status_class"),
        ),
    )
    op.create_index("ix_api_metrics_tenant_bucket", "api_metrics", ["tenant_id", "bucket"], unique=False)
    op.create_index("ix_api_metrics_bucket", "api_metrics", ["bucket"], unique=False)
    op.create_table(
        "platform_feature_flags",
        sa.Column("key", sa.String(length=60), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(length=300), nullable=False),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["updated_by"], ["users.id"], name=op.f("fk_platform_feature_flags_updated_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("key", name=op.f("pk_platform_feature_flags")),
    )
    op.create_table(
        "platform_incidents",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("severity", sa.String(length=10), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("components", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("public_message", sa.String(length=1000), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("severity IN ('minor', 'major', 'critical')", name=op.f("ck_platform_incidents_severity")),
        sa.CheckConstraint(
            "status IN ('investigating', 'identified', 'monitoring', 'resolved')",
            name=op.f("ck_platform_incidents_status"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by"], ["users.id"], name=op.f("fk_platform_incidents_created_by_users"), ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_incidents")),
    )
    op.create_index("ix_platform_incidents_status", "platform_incidents", ["status", "started_at"], unique=False)
    op.create_table(
        "platform_incident_updates",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("message", sa.String(length=1000), nullable=False),
        sa.Column("created_by", sa.Uuid(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["incident_id"],
            ["platform_incidents.id"],
            name=op.f("fk_platform_incident_updates_incident_id_platform_incidents"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by"],
            ["users.id"],
            name=op.f("fk_platform_incident_updates_created_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_platform_incident_updates")),
    )
    op.create_index(
        op.f("ix_platform_incident_updates_incident_id"), "platform_incident_updates", ["incident_id"], unique=False
    )
    op.create_table(
        "notification_category_settings",
        sa.Column("tenant_id", sa.Uuid(), nullable=False),
        sa.Column("category", sa.String(length=40), nullable=False),
        sa.Column("email_enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("push_enabled", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("email_subject", sa.String(length=200), nullable=True),
        sa.Column("email_intro", sa.String(length=1000), nullable=True),
        sa.Column("updated_by", sa.Uuid(), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(
            ["tenant_id"],
            ["tenants.id"],
            name=op.f("fk_notification_category_settings_tenant_id_tenants"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["updated_by"],
            ["users.id"],
            name=op.f("fk_notification_category_settings_updated_by_users"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("tenant_id", "category", name=op.f("pk_notification_category_settings")),
    )
    _check("integration_connections", "status", "status IN ('unverified', 'ok', 'failing', 'suspended')")

    # Row-level security. Seals and purges: a company sees its own; the platform scope sees only
    # platform rows (like audit_logs). API metrics: a company sees its own rows; the platform scope
    # reads every row (route names and counts only). Notification settings: company rows only.
    null_only = f"({SYSTEM}) OR ({TENANT}) OR (({PLATFORM}) AND tenant_id IS NULL)"
    for table in ("audit_seals", "audit_purges"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY rls_tenant ON {table} USING ({null_only}) WITH CHECK ({null_only})")
    metrics = f"({SYSTEM}) OR ({TENANT}) OR ({PLATFORM})"
    op.execute("ALTER TABLE api_metrics ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY rls_tenant ON api_metrics USING ({metrics}) WITH CHECK ({SYSTEM})")
    tenant_only = f"({SYSTEM}) OR ({TENANT})"
    op.execute("ALTER TABLE notification_category_settings ENABLE ROW LEVEL SECURITY")
    op.execute(
        f"CREATE POLICY rls_tenant ON notification_category_settings USING ({tenant_only}) WITH CHECK ({tenant_only})"
    )

    # Platform tables (no company column): flags and incidents are readable from any scope (companies
    # see incident notices; services check flags) but written only by the platform console or the
    # system; worker job runs are platform/system only.
    operator = f"({SYSTEM}) OR ({PLATFORM})"
    for table in ("platform_feature_flags", "platform_incidents", "platform_incident_updates"):
        op.execute(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY")
        op.execute(f"CREATE POLICY rls_read ON {table} FOR SELECT USING (true)")
        op.execute(f"CREATE POLICY rls_write ON {table} USING ({operator}) WITH CHECK ({operator})")
    op.execute("ALTER TABLE worker_job_runs ENABLE ROW LEVEL SECURITY")
    op.execute(f"CREATE POLICY rls_operator ON worker_job_runs USING ({operator}) WITH CHECK ({operator})")

    # Tamper resistance: the application may add audit rows, seals and purge records, never change
    # or remove them. Retention goes through audit_purge only.
    for table in INSERT_ONLY:
        op.execute(f"REVOKE UPDATE, DELETE, TRUNCATE ON {table} FROM {APP_ROLE}")
    op.execute(PURGE_FUNCTION)
    op.execute("REVOKE ALL ON FUNCTION audit_purge(text, integer, integer) FROM PUBLIC")
    op.execute(f"GRANT EXECUTE ON FUNCTION audit_purge(text, integer, integer) TO {APP_ROLE}")

    sync_catalogue(op.get_bind(), **CATALOGUE)


def downgrade() -> None:
    conn = op.get_bind()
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
    op.execute("DROP FUNCTION IF EXISTS audit_purge(text, integer, integer)")
    op.execute(f"GRANT UPDATE, DELETE ON audit_logs TO {APP_ROLE}")
    conn.execute(
        sa.text("UPDATE integration_connections SET status = 'failing', enabled = false WHERE status = 'suspended'")
    )
    _check("integration_connections", "status", "status IN ('unverified', 'ok', 'failing')")
    op.drop_table("notification_category_settings")
    op.drop_index(op.f("ix_platform_incident_updates_incident_id"), table_name="platform_incident_updates")
    op.drop_table("platform_incident_updates")
    op.drop_index("ix_platform_incidents_status", table_name="platform_incidents")
    op.drop_table("platform_incidents")
    op.drop_table("platform_feature_flags")
    op.drop_index("ix_api_metrics_bucket", table_name="api_metrics")
    op.drop_index("ix_api_metrics_tenant_bucket", table_name="api_metrics")
    op.drop_table("api_metrics")
    op.drop_index(op.f("ix_worker_job_runs_started_at"), table_name="worker_job_runs")
    op.drop_index("ix_worker_job_runs_job_started", table_name="worker_job_runs")
    op.drop_table("worker_job_runs")
    op.drop_index(op.f("ix_audit_purges_tenant_id"), table_name="audit_purges")
    op.drop_table("audit_purges")
    op.drop_index(op.f("ix_audit_seals_tenant_id"), table_name="audit_seals")
    op.drop_table("audit_seals")
