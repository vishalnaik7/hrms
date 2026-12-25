"""Role and permission catalogue.

This module is the source of truth for permissions and the *system* roles. Migrations
copy a frozen snapshot of it into ``roles``, ``permissions`` and ``role_permissions``
(a test checks the database matches); at runtime permissions are always read from the
database. Companies can also define their own *custom* roles (rows with a tenant id),
built only from tenant permissions.

Roles have a scope. Tenant roles are held through a ``tenant_memberships`` row and apply
only inside that company. Platform roles are held through ``platform_memberships`` and
grant platform-console permissions only: a Platform Owner sees no tenant's employee data.

Delegation rule (replaces a fixed "who may grant what" table): a user may assign,
change or create a role only if every permission in it is one they hold themselves, and
may only manage users whose current role they could assign. Nobody changes their own
role. This makes privilege escalation impossible by construction, for system and custom
roles alike.

Default policy: **Company Admin holds every tenant permission**, including salary
visibility. It is the account owner's role; companies that want separation of duties
create custom roles (e.g. an administrator without compensation access) and assign those.
Managers only see their reporting line; HR permissions are never implied by a role name.
"""

from enum import StrEnum


class RoleCode(StrEnum):
    # Tenant (system) roles
    COMPANY_ADMIN = "company_admin"
    HR_ADMIN = "hr_admin"
    HR_EXECUTIVE = "hr_executive"
    MANAGER = "manager"
    PAYROLL_ADMIN = "payroll_admin"
    FINANCE = "finance"
    EMPLOYEE = "employee"
    # Platform roles
    PLATFORM_OWNER = "platform_owner"


class Perm(StrEnum):
    EMPLOYEES_READ_ALL = "employees:read:all"
    EMPLOYEES_READ_TEAM = "employees:read:team"
    EMPLOYEES_READ_SELF = "employees:read:self"
    EMPLOYEES_CREATE = "employees:create"
    EMPLOYEES_UPDATE = "employees:update"
    EMPLOYEES_UPDATE_SELF = "employees:update:self"
    EMPLOYEES_DELETE = "employees:delete"
    EMPLOYEES_READ_COMPENSATION = "employees:read:compensation"
    EMPLOYEES_UPDATE_COMPENSATION = "employees:update:compensation"
    EMPLOYEES_EXPORT = "employees:export"
    DOCUMENTS_READ = "documents:read"
    DOCUMENTS_READ_SENSITIVE = "documents:read:sensitive"
    DOCUMENTS_UPLOAD = "documents:upload"
    DOCUMENTS_UPLOAD_SELF = "documents:upload:self"
    DOCUMENTS_MANAGE = "documents:manage"
    ONBOARDING_READ = "onboarding:read"
    ONBOARDING_MANAGE = "onboarding:manage"
    OFFBOARDING_READ = "offboarding:read"
    OFFBOARDING_MANAGE = "offboarding:manage"
    ANNOUNCEMENTS_MANAGE = "announcements:manage"
    REPORTS_READ = "reports:read"
    REPORTS_EXPORT = "reports:export"
    ATTENDANCE_PUNCH = "attendance:punch"
    ATTENDANCE_READ_ALL = "attendance:read:all"
    ATTENDANCE_READ_TEAM = "attendance:read:team"
    ATTENDANCE_CORRECT = "attendance:correct"
    ATTENDANCE_MANAGE = "attendance:manage"
    SHIFTS_MANAGE = "shifts:manage"
    LEAVE_REQUEST = "leave:request"
    LEAVE_READ_ALL = "leave:read:all"
    LEAVE_APPROVE = "leave:approve"
    LEAVE_MANAGE = "leave:manage"
    OVERTIME_REQUEST = "overtime:request"
    OVERTIME_APPROVE = "overtime:approve"
    PAYROLL_READ = "payroll:read"
    PAYROLL_CONFIGURE = "payroll:configure"
    PAYROLL_PROCESS = "payroll:process"
    PAYROLL_APPROVE = "payroll:approve"
    PAYSLIPS_READ_SELF = "payslips:read:self"
    PAYSLIPS_READ_ALL = "payslips:read:all"
    EXPENSES_SUBMIT = "expenses:submit"
    EXPENSES_APPROVE = "expenses:approve"
    EXPENSES_READ_ALL = "expenses:read:all"
    EXPENSES_REIMBURSE = "expenses:reimburse"
    EXPENSES_MANAGE = "expenses:manage"
    PROFILE_CORRECTION_REQUEST = "profile:correction:request"
    PROFILE_CORRECTION_REVIEW = "profile:correction:review"
    POLLS_VOTE = "polls:vote"
    POLLS_MANAGE = "polls:manage"
    RECOGNITION_CREATE = "recognition:create"
    RECOGNITION_MODERATE = "recognition:moderate"
    # Phase 7 (Strength plan).
    ESIGNATURE_SEND = "esignature:send"
    ESIGNATURE_CONFIGURE = "esignature:configure"
    TRAVEL_REQUEST = "travel:request"
    TRAVEL_APPROVE = "travel:approve"
    TRAVEL_READ_ALL = "travel:read:all"
    TRAVEL_MANAGE = "travel:manage"
    ASSETS_READ_SELF = "assets:read:self"
    ASSETS_READ = "assets:read"
    ASSETS_MANAGE = "assets:manage"
    ANALYTICS_READ = "analytics:read"
    TIMELINE_READ_SELF = "timeline:read:self"
    TIMELINE_READ = "timeline:read"
    SURVEYS_RESPOND = "surveys:respond"
    SURVEYS_MANAGE = "surveys:manage"
    SURVEYS_RESPONSES_READ = "surveys:responses:read"
    REMINDERS_MANAGE = "reminders:manage"
    ATTENDANCE_VERIFICATION_MANAGE = "attendance:verification:manage"
    ATTENDANCE_VERIFICATION_REVIEW = "attendance:verification:review"
    SECURITY_MANAGE = "security:manage"
    # Phase 8 (Growth plan).
    WORKFLOWS_MANAGE = "workflows:manage"
    REPORTS_BUILD = "reports:build"
    REPORTS_SHARE = "reports:share"
    HEADCOUNT_READ = "headcount:read"
    HEADCOUNT_MANAGE = "headcount:manage"
    HEADCOUNT_APPROVE = "headcount:approve"
    HEADCOUNT_BUDGET = "headcount:budget"
    PREBOARDING_READ = "preboarding:read"
    PREBOARDING_MANAGE = "preboarding:manage"
    # Phase 10: Recruitment, Project Management and the AI assistant.
    RECRUITMENT_READ = "recruitment:read"
    RECRUITMENT_MANAGE = "recruitment:manage"
    RECRUITMENT_APPROVE = "recruitment:approve"
    RECRUITMENT_NOTES = "recruitment:notes"
    RECRUITMENT_SALARY = "recruitment:salary"
    PROJECTS_READ_ALL = "projects:read:all"
    PROJECTS_CREATE = "projects:create"
    PROJECTS_BUDGET = "projects:budget"
    AI_ASSISTANT_USE = "ai:assistant:use"
    AI_KNOWLEDGE_MANAGE = "ai:knowledge:manage"
    AI_USAGE_READ = "ai:usage:read"
    # Phase 11.
    INTEGRATIONS_MANAGE = "integrations:manage"
    # Phase 14.
    PERFORMANCE_MANAGE = "performance:manage"
    PERFORMANCE_READ_ALL = "performance:read:all"
    LEARNING_MANAGE = "learning:manage"
    LEARNING_READ_ALL = "learning:read:all"
    ENGAGEMENT_MANAGE = "engagement:manage"
    # Phase 2 (statutory payroll).
    STATUTORY_READ = "payroll:statutory:read"
    STATUTORY_MANAGE = "payroll:statutory:manage"
    COMPLIANCE_MANAGE = "payroll:compliance:manage"
    COMPLIANCE_APPROVE = "payroll:compliance:approve"
    TAX_DECLARE_SELF = "tax:declare:self"
    TAX_REVIEW = "tax:declarations:review"
    # Phase 3 (loans, advances, arrears, exit and Full & Final settlement).
    LOANS_REQUEST_SELF = "loans:request:self"
    LOANS_READ_ALL = "loans:read:all"
    LOANS_APPROVE = "loans:approve"
    LOANS_DISBURSE = "loans:disburse"
    LOANS_MANAGE = "loans:manage"
    ADVANCES_REQUEST_SELF = "advances:request:self"
    ADVANCES_READ_ALL = "advances:read:all"
    ADVANCES_APPROVE = "advances:approve"
    ADVANCES_DISBURSE = "advances:disburse"
    ADVANCES_MANAGE = "advances:manage"
    ARREARS_MANAGE = "payroll:arrears:manage"
    ARREARS_APPROVE = "payroll:arrears:approve"
    EXIT_CLEARANCE = "offboarding:clearance"
    SETTLEMENT_READ = "settlement:read"
    SETTLEMENT_MANAGE = "settlement:manage"
    SETTLEMENT_REVIEW = "settlement:review"
    SETTLEMENT_APPROVE = "settlement:approve"
    SETTLEMENT_POLICY_MANAGE = "settlement:policy:manage"
    SETTLEMENT_POLICY_APPROVE = "settlement:policy:approve"
    LEAVE_ENCASH_MANAGE = "leave:encashment:manage"
    LEAVE_ENCASH_APPROVE = "leave:encashment:approve"
    ORG_READ = "org:read"
    ORG_DEPARTMENTS_MANAGE = "org:departments:manage"
    ORG_LOCATIONS_MANAGE = "org:locations:manage"
    ORG_TEAMS_MANAGE = "org:teams:manage"
    ORG_SETTINGS_MANAGE = "org:settings:manage"
    USERS_READ = "users:read"
    USERS_INVITE = "users:invite"
    USERS_UPDATE = "users:update"
    USERS_DEACTIVATE = "users:deactivate"
    ROLES_READ = "roles:read"
    ROLES_MANAGE = "roles:manage"
    AUDIT_READ = "audit:read"
    # Phase 15 (operations, audit integrity, notification settings, platform controls).
    AUDIT_EXPORT = "audit:export"
    AUDIT_MANAGE = "audit:manage"
    OPERATIONS_READ = "operations:read"
    NOTIFICATIONS_MANAGE = "notifications:manage"
    DASHBOARD_ORG = "dashboard:org"
    DASHBOARD_TEAM = "dashboard:team"
    BILLING_READ = "billing:read"
    BILLING_MANAGE = "billing:manage"
    PLATFORM_TENANTS_READ = "platform:tenants:read"
    PLATFORM_TENANTS_MANAGE = "platform:tenants:manage"
    PLATFORM_AUDIT_READ = "platform:audit:read"
    PLATFORM_PLANS_MANAGE = "platform:plans:manage"
    PLATFORM_SUBSCRIPTIONS_MANAGE = "platform:subscriptions:manage"
    PLATFORM_BILLING_READ = "platform:billing:read"
    PLATFORM_OPERATIONS_READ = "platform:operations:read"
    PLATFORM_FLAGS_MANAGE = "platform:flags:manage"
    PLATFORM_INCIDENTS_MANAGE = "platform:incidents:manage"
    # Phase 20: platform administrators' two-step verification resets and encryption key rotation.
    PLATFORM_SECURITY_MANAGE = "platform:security:manage"
    # Phase 17 (dated org changes and cost centres, privacy requests and legal holds).
    ORG_CHANGES_MANAGE = "org:changes:manage"
    PRIVACY_MANAGE = "privacy:manage"
    # Phase 18 (statutory validation, compensation cycles, timesheets, feedback, 1:1s, grievances).
    COMPLIANCE_VALIDATE = "payroll:compliance:validate"
    COMPENSATION_MANAGE = "compensation:manage"
    COMPENSATION_APPROVE = "compensation:approve"
    TIMESHEETS_SUBMIT = "timesheets:submit"
    TIMESHEETS_APPROVE = "timesheets:approve"
    TIMESHEETS_MANAGE = "timesheets:manage"
    FEEDBACK_GIVE = "feedback:give"
    ONE_ON_ONES_USE = "one_on_ones:use"
    GRIEVANCES_SUBMIT = "grievances:submit"
    GRIEVANCES_MANAGE = "grievances:manage"
    GRIEVANCES_CONFIDENTIAL = "grievances:confidential"
    # Phase 19 batch 1 (rosters and rotation, biometric devices).
    ROSTERS_MANAGE = "rosters:manage"
    ROSTERS_APPROVE = "rosters:approve"
    BIOMETRIC_MANAGE = "biometric:manage"
    # Phase 19 batch 2 (ATS connections, succession, 9-box potential).
    ATS_MANAGE = "ats:manage"
    SUCCESSION_MANAGE = "succession:manage"
    SUCCESSION_APPROVE = "succession:approve"
    TALENT_ASSESS = "talent:assess"
    TALENT_CALIBRATE = "talent:calibrate"
    # Phase 19 batch 3 (helpdesk, HR letters).
    HELPDESK_AGENT = "helpdesk:agent"
    HELPDESK_CONFIDENTIAL = "helpdesk:confidential"
    HELPDESK_MANAGE = "helpdesk:manage"
    LETTERS_MANAGE = "letters:manage"
    LETTERS_APPROVE = "letters:approve"


PERMISSION_DESCRIPTIONS: dict[Perm, str] = {
    Perm.EMPLOYEES_READ_ALL: "View every employee in the company",
    Perm.EMPLOYEES_READ_TEAM: "View employees in the user's reporting line",
    Perm.EMPLOYEES_READ_SELF: "View the user's own employee record",
    Perm.EMPLOYEES_CREATE: "Create employees",
    Perm.EMPLOYEES_UPDATE: "Update employee records, including department, location and manager",
    Perm.EMPLOYEES_UPDATE_SELF: "Update own contact details",
    Perm.EMPLOYEES_DELETE: "Archive employees",
    Perm.EMPLOYEES_READ_COMPENSATION: "View salary (CTC) of employees",
    Perm.EMPLOYEES_UPDATE_COMPENSATION: "Change salary (CTC) of employees",
    Perm.EMPLOYEES_EXPORT: "Export the employee directory (fields the user may see)",
    Perm.DOCUMENTS_READ: "View and download employee documents (non-sensitive categories)",
    Perm.DOCUMENTS_READ_SENSITIVE: "View and download sensitive documents, e.g. identity papers",
    Perm.DOCUMENTS_UPLOAD: "Upload documents for employees",
    Perm.DOCUMENTS_UPLOAD_SELF: "Upload documents to one's own employee record",
    Perm.DOCUMENTS_MANAGE: "Rename, review, archive documents and manage document categories",
    Perm.ONBOARDING_READ: "View onboarding checklists",
    Perm.ONBOARDING_MANAGE: "Start, change and complete onboarding checklists",
    Perm.OFFBOARDING_READ: "View offboarding checklists (without exit reasons)",
    Perm.OFFBOARDING_MANAGE: "Start, change and finalise offboarding, including exit reasons",
    Perm.ANNOUNCEMENTS_MANAGE: "Write, publish and archive company announcements",
    Perm.REPORTS_READ: "View HR reports",
    Perm.REPORTS_EXPORT: "Export HR reports as CSV",
    Perm.ATTENDANCE_PUNCH: "Clock in and out, view own attendance and request corrections",
    Perm.ATTENDANCE_READ_ALL: "View attendance of every employee",
    Perm.ATTENDANCE_READ_TEAM: "View attendance of the user's reporting line",
    Perm.ATTENDANCE_CORRECT: "Approve or reject attendance corrections of employees the user can see",
    Perm.ATTENDANCE_MANAGE: "Change attendance policies and recalculate attendance",
    Perm.SHIFTS_MANAGE: "Manage shifts, shift assignments, work calendars and holidays",
    Perm.LEAVE_REQUEST: "Request leave and view own balances",
    Perm.LEAVE_READ_ALL: "View leave requests and balances of every employee",
    Perm.LEAVE_APPROVE: "Approve or reject leave of employees the user can see",
    Perm.LEAVE_MANAGE: "Manage leave types and policies and adjust balances",
    Perm.OVERTIME_REQUEST: "Claim overtime",
    Perm.OVERTIME_APPROVE: "Approve or reject overtime of employees the user can see",
    Perm.PAYROLL_READ: "View payroll runs, salary configurations and payroll reports",
    Perm.PAYROLL_CONFIGURE: "Change payroll settings, pay components and salary configurations",
    Perm.PAYROLL_PROCESS: "Create, calculate and submit payroll runs and record adjustments and payments",
    Perm.PAYROLL_APPROVE: "Approve payroll runs (never one the user processed)",
    Perm.PAYSLIPS_READ_SELF: "View and download own payslips",
    Perm.PAYSLIPS_READ_ALL: "View and download every employee's payslips",
    Perm.EXPENSES_SUBMIT: "Submit expense claims with receipts",
    Perm.EXPENSES_APPROVE: "Approve or reject expense claims of employees the user can see",
    Perm.EXPENSES_READ_ALL: "View every employee's expense claims",
    Perm.EXPENSES_REIMBURSE: "Record reimbursement of approved expense claims",
    Perm.EXPENSES_MANAGE: "Manage expense categories and limits",
    Perm.PROFILE_CORRECTION_REQUEST: "Ask HR to correct official fields of one's employee record",
    Perm.PROFILE_CORRECTION_REVIEW: "Approve or reject profile correction requests (applies the change)",
    Perm.POLLS_VOTE: "Answer company polls one is in the audience of",
    Perm.POLLS_MANAGE: "Create, publish, close, archive and delete polls and see all results",
    Perm.RECOGNITION_CREATE: "Recognise colleagues and report inappropriate posts",
    Perm.RECOGNITION_MODERATE: "Hide, restore and remove recognition posts and manage categories",
    Perm.ESIGNATURE_SEND: "Send employee documents for e-signature and follow their status",
    Perm.ESIGNATURE_CONFIGURE: "Configure the company's e-signature provider",
    Perm.TRAVEL_REQUEST: "Submit and withdraw own travel requests",
    Perm.TRAVEL_APPROVE: "Approve or reject travel requests of employees the user can see",
    Perm.TRAVEL_READ_ALL: "View every travel request and approved travel budgets",
    Perm.TRAVEL_MANAGE: "Mark approved trips completed",
    Perm.ASSETS_READ_SELF: "View company assets assigned to oneself",
    Perm.ASSETS_READ: "View all company assets, assignments and history",
    Perm.ASSETS_MANAGE: "Create assets, assign, transfer, return and retire them",
    Perm.ANALYTICS_READ: "View company-wide people analytics (aggregated)",
    Perm.TIMELINE_READ_SELF: "View one's own employee timeline",
    Perm.TIMELINE_READ: "View the timeline of employees the user can see",
    Perm.SURVEYS_RESPOND: "Answer surveys one is invited to",
    Perm.SURVEYS_MANAGE: "Create, open, close and archive surveys and see aggregated results",
    Perm.SURVEYS_RESPONSES_READ: "Read individual answers of identifiable (non-anonymous) surveys",
    Perm.REMINDERS_MANAGE: "Configure automatic reminder rules",
    Perm.ATTENDANCE_VERIFICATION_MANAGE: "Configure selfie and location checks, work-location geofences and exemptions",
    Perm.ATTENDANCE_VERIFICATION_REVIEW: "View attendance selfies and precise locations and review them",
    Perm.SECURITY_MANAGE: "Configure single sign-on and mobile OTP sign-in",
    Perm.WORKFLOWS_MANAGE: "Create, publish, pause and retry workflows and see their runs",
    Perm.REPORTS_BUILD: "Build custom reports from the fields one may see",
    Perm.REPORTS_SHARE: "Share custom reports with company roles",
    Perm.HEADCOUNT_READ: "View headcount plans and the planning dashboard",
    Perm.HEADCOUNT_MANAGE: "Create and edit headcount scenarios and submit them for approval",
    Perm.HEADCOUNT_APPROVE: "Approve or reject headcount scenarios (never one the user submitted)",
    Perm.HEADCOUNT_BUDGET: "See and edit budgets of planned positions",
    Perm.PREBOARDING_READ: "View pre-boarding records (without HR notes unless managing)",
    Perm.RECRUITMENT_READ: "View job requisitions, candidates and applications (contact details included)",
    Perm.RECRUITMENT_MANAGE: "Create and edit requisitions and candidates, move applications, schedule interviews",
    Perm.RECRUITMENT_APPROVE: "Approve job requisitions and offers",
    Perm.RECRUITMENT_NOTES: "Read and write private recruiter notes and all interview feedback",
    Perm.RECRUITMENT_SALARY: "See salary ranges of requisitions and offer amounts",
    Perm.PROJECTS_READ_ALL: "View every project in the company (otherwise only projects one is a member of)",
    Perm.PROJECTS_CREATE: "Create projects",
    Perm.PROJECTS_BUDGET: "See and edit project budgets and effort costs",
    Perm.AI_ASSISTANT_USE: "Use the AI assistant (answers and tools are limited to one's own permissions)",
    Perm.AI_KNOWLEDGE_MANAGE: "Manage the policy documents the assistant may cite",
    Perm.AI_USAGE_READ: "View AI usage and cost figures for the company",
    Perm.INTEGRATIONS_MANAGE: "Configure integrations, outbound webhooks and inbound webhook endpoints",
    Perm.PERFORMANCE_MANAGE: "Run performance cycles, calibrate ratings, manage improvement plans and skill needs",
    Perm.PERFORMANCE_READ_ALL: "Read every employee's goals, reviews, 360 feedback (with names) and improvement plans",
    Perm.LEARNING_MANAGE: "Manage the course catalogue and assign training to anyone",
    Perm.LEARNING_READ_ALL: "Read every employee's training records",
    Perm.ENGAGEMENT_MANAGE: "Manage engagement action plans and view engagement trends",
    Perm.STATUTORY_READ: "View statutory profiles (identifiers masked), contributions and statutory reports",
    Perm.STATUTORY_MANAGE: "Change statutory profiles and reveal PAN, UAN and ESI numbers (audited)",
    Perm.COMPLIANCE_MANAGE: "Draft and submit statutory rule versions (rates, ceilings, slabs)",
    Perm.COMPLIANCE_APPROVE: "Approve or reject statutory rule versions (never one the user drafted or submitted)",
    Perm.TAX_DECLARE_SELF: "Submit one's own tax regime choice, declarations and investment proofs",
    Perm.TAX_REVIEW: "Review, approve and reject employees' tax declarations and investment proofs",
    Perm.LOANS_REQUEST_SELF: "Apply for employee loans and view one's own loans",
    Perm.LOANS_READ_ALL: "View every employee's loans, schedules and repayments",
    Perm.LOANS_APPROVE: "Decide loan approval stages (reporting line only, unless loans:read:all is held too)",
    Perm.LOANS_DISBURSE: "Record confirmed loan disbursements",
    Perm.LOANS_MANAGE: "Manage loan types and record repayments, restructures, closures and reversals",
    Perm.ADVANCES_REQUEST_SELF: "Request salary advances and view one's own advances",
    Perm.ADVANCES_READ_ALL: "View every employee's salary advances and recoveries",
    Perm.ADVANCES_APPROVE: "Decide salary advance approval stages (own reporting line unless advances:read:all)",
    Perm.ADVANCES_DISBURSE: "Record confirmed salary advance disbursements",
    Perm.ADVANCES_MANAGE: "Manage advance types and record recoveries, reschedules and reversals",
    Perm.ARREARS_MANAGE: "Create, calculate, validate and include salary arrears in payroll",
    Perm.ARREARS_APPROVE: "Approve or reject salary arrears (never ones the user calculated)",
    Perm.EXIT_CLEARANCE: "Decide exit clearances for the departments the user's role is responsible for",
    Perm.SETTLEMENT_READ: "View exits, clearances and Full & Final settlements",
    Perm.SETTLEMENT_MANAGE: "Record exit details and draft and calculate Full & Final settlements, gratuity and items",
    Perm.SETTLEMENT_REVIEW: "HR review of Full & Final settlements (never one the user calculated)",
    Perm.SETTLEMENT_APPROVE: "Finance and final approval of Full & Final settlements and gratuity",
    Perm.SETTLEMENT_POLICY_MANAGE: "Draft exit and settlement policies (notice, clearance departments)",
    Perm.SETTLEMENT_POLICY_APPROVE: "Approve exit and settlement policies (never one the user drafted)",
    Perm.LEAVE_ENCASH_MANAGE: "Draft leave encashment policies and calculate encashments",
    Perm.LEAVE_ENCASH_APPROVE: "Approve leave encashment policies and encashments (never one the user drafted)",
    Perm.PREBOARDING_MANAGE: "Create pre-boarding records, invite candidates and complete joining",
    Perm.ORG_READ: "View the company profile and organisation structure",
    Perm.ORG_DEPARTMENTS_MANAGE: "Create, change and deactivate departments and designations",
    Perm.ORG_LOCATIONS_MANAGE: "Create, change and deactivate locations",
    Perm.ORG_TEAMS_MANAGE: "Create, change and deactivate teams and their members",
    Perm.ORG_SETTINGS_MANAGE: "Change the company profile, logo and settings",
    Perm.USERS_READ: "View company users and invitations",
    Perm.USERS_INVITE: "Invite users and run bulk imports",
    Perm.USERS_UPDATE: "Change users' roles",
    Perm.USERS_DEACTIVATE: "Deactivate, reactivate and unlock users",
    Perm.ROLES_READ: "View roles and their permissions",
    Perm.ROLES_MANAGE: "Create, change and deactivate custom roles",
    Perm.AUDIT_READ: "View the company audit trail",
    Perm.AUDIT_EXPORT: "Export the company audit trail (the export is itself audited)",
    Perm.AUDIT_MANAGE: "Set audit retention and verify the integrity of the audit trail",
    Perm.OPERATIONS_READ: "View the operations dashboard (workflows, approvals, deliveries, jobs, API errors)",
    Perm.NOTIFICATIONS_MANAGE: "Set company notification channels and e-mail wording per category",
    Perm.DASHBOARD_ORG: "View company-wide workforce analytics",
    Perm.DASHBOARD_TEAM: "View team analytics",
    Perm.BILLING_READ: "View the company's subscription, usage and invoices",
    Perm.BILLING_MANAGE: "Change, pay for or cancel the company's subscription",
    Perm.PLATFORM_TENANTS_READ: "View registered companies and platform statistics",
    Perm.PLATFORM_TENANTS_MANAGE: "Activate or deactivate companies",
    Perm.PLATFORM_AUDIT_READ: "View platform-level audit events",
    Perm.PLATFORM_PLANS_MANAGE: "Create, publish and archive plans and their features",
    Perm.PLATFORM_SUBSCRIPTIONS_MANAGE: "Change, cancel, suspend and override company subscriptions",
    Perm.PLATFORM_BILLING_READ: "View subscriptions, invoices, payments and revenue",
    Perm.PLATFORM_OPERATIONS_READ: "View platform operations: tenant health, jobs, deliveries, API metrics",
    Perm.PLATFORM_FLAGS_MANAGE: "Turn platform-wide feature switches on or off",
    Perm.PLATFORM_INCIDENTS_MANAGE: "Open, update and resolve platform incidents shown to companies",
    Perm.PLATFORM_SECURITY_MANAGE: (
        "Reset platform administrators' two-step verification and run encryption key rotation"
    ),
    Perm.ORG_CHANGES_MANAGE: (
        "Schedule, bulk-apply and cancel dated transfers (department, location, manager) and manage cost centres"
    ),
    Perm.PRIVACY_MANAGE: "Track privacy requests and place or release legal holds on employee records",
    Perm.COMPLIANCE_VALIDATE: (
        "Record compliance-expert validation of approved statutory rules and switch calculated statutory "
        "payroll to production (never for a rule the user drafted or approved)"
    ),
    Perm.COMPENSATION_MANAGE: "Run compensation revision cycles and propose salary revisions",
    Perm.COMPENSATION_APPROVE: "Approve or reject salary revisions (never one the user proposed or their own)",
    Perm.TIMESHEETS_SUBMIT: "Fill in and submit one's own weekly timesheets",
    Perm.TIMESHEETS_APPROVE: "Approve or reject timesheets of the user's reporting line",
    Perm.TIMESHEETS_MANAGE: "View and decide every timesheet, reopen approved weeks and set the timesheet lock date",
    Perm.FEEDBACK_GIVE: "Give and request feedback and see feedback shared with oneself",
    Perm.ONE_ON_ONES_USE: "Schedule and hold 1:1 meetings with one's manager or reports",
    Perm.GRIEVANCES_SUBMIT: "Raise grievances and follow one's own cases",
    Perm.GRIEVANCES_MANAGE: "Handle grievance cases (assign, investigate, resolve) except confidential ones",
    Perm.GRIEVANCES_CONFIDENTIAL: "See and handle confidential grievance cases",
    Perm.ROSTERS_MANAGE: "Plan rosters, rotation patterns and groups, planning rules and overrides of published days",
    Perm.ROSTERS_APPROVE: "Approve or reject submitted rosters for the user's reporting line (never one's own)",
    Perm.BIOMETRIC_MANAGE: "Register biometric devices, map device user codes and reprocess device events",
    Perm.ATS_MANAGE: "Connect external applicant-tracking systems, map their jobs and reprocess imported events",
    Perm.SUCCESSION_MANAGE: "Define critical roles and nominate successors (confidential)",
    Perm.SUCCESSION_APPROVE: "Approve or reject successor nominations (never one's own nomination)",
    Perm.TALENT_ASSESS: "Assess the potential of employees in the user's reporting line for the 9-box grid",
    Perm.TALENT_CALIBRATE: "See the company 9-box grid, assess anyone's potential and calibrate assessments",
    Perm.HELPDESK_AGENT: "Work on employee helpdesk tickets (except confidential categories)",
    Perm.HELPDESK_CONFIDENTIAL: "See and work on helpdesk tickets in confidential categories",
    Perm.HELPDESK_MANAGE: "Configure helpdesk categories and their response and resolution targets",
    Perm.LETTERS_MANAGE: "Manage letter templates and prepare and issue HR letters",
    Perm.LETTERS_APPROVE: "Approve sensitive HR letters before they are issued (never one's own request)",
}

# Grouping shown in the role editor.
MODULE_LABELS: dict[str, str] = {
    "employees": "Employees",
    "documents": "Documents",
    "onboarding": "Onboarding",
    "offboarding": "Offboarding",
    "announcements": "Announcements",
    "reports": "Reports",
    "attendance": "Attendance",
    "shifts": "Shifts & calendars",
    "leave": "Leave",
    "overtime": "Overtime",
    "payroll": "Payroll",
    "payslips": "Payslips",
    "expenses": "Expenses",
    "loans": "Employee loans",
    "advances": "Salary advances",
    "settlement": "Full & Final settlement",
    "profile": "Profile self-service",
    "polls": "Polls",
    "recognition": "Recognition",
    "esignature": "E-signature",
    "travel": "Travel",
    "assets": "Assets",
    "analytics": "People analytics",
    "timeline": "Employee timeline",
    "surveys": "Surveys",
    "reminders": "Reminders",
    "security": "Sign-in security",
    "workflows": "Workflows",
    "headcount": "Headcount planning",
    "preboarding": "Pre-boarding",
    "recruitment": "Recruitment",
    "projects": "Projects",
    "ai": "AI assistant",
    "integrations": "Integrations",
    "performance": "Performance",
    "learning": "Learning",
    "engagement": "Engagement",
    "org": "Organisation",
    "privacy": "Privacy & legal hold",
    "compensation": "Compensation revisions",
    "timesheets": "Timesheets",
    "feedback": "Continuous feedback",
    "one_on_ones": "1:1 meetings",
    "grievances": "Grievances",
    "rosters": "Rosters & rotation",
    "biometric": "Biometric devices",
    "ats": "ATS connections",
    "succession": "Succession planning",
    "talent": "Talent reviews (9-box)",
    "helpdesk": "Employee helpdesk",
    "letters": "HR letters",
    "users": "Users",
    "roles": "Roles",
    "audit": "Audit",
    "operations": "Operations",
    "notifications": "Notifications",
    "dashboard": "Dashboards",
    "billing": "Billing",
    "platform": "Platform",
}


def permission_module(perm: Perm | str) -> str:
    return str(perm).split(":", 1)[0]


ROLE_NAMES: dict[RoleCode, str] = {
    RoleCode.COMPANY_ADMIN: "Company Admin",
    RoleCode.HR_ADMIN: "HR Admin",
    RoleCode.HR_EXECUTIVE: "HR Executive",
    RoleCode.MANAGER: "Manager",
    RoleCode.PAYROLL_ADMIN: "Payroll Admin",
    RoleCode.FINANCE: "Finance / Accounts",
    RoleCode.EMPLOYEE: "Employee",
    RoleCode.PLATFORM_OWNER: "Platform Owner",
}

ROLE_DESCRIPTIONS: dict[RoleCode, str] = {
    RoleCode.COMPANY_ADMIN: "Account owner: every company permission, including billing, roles and salaries.",
    RoleCode.HR_ADMIN: "People and organisation administration, users and invitations, salaries.",
    RoleCode.HR_EXECUTIVE: "Day-to-day employee records without salaries.",
    RoleCode.MANAGER: "Their reporting line only, including leave, attendance, overtime and expense approvals.",
    RoleCode.PAYROLL_ADMIN: "Payroll configuration and processing, salaries, attendance and leave (read).",
    RoleCode.FINANCE: "Payroll approval, expense reimbursement and read-only billing.",
    RoleCode.EMPLOYEE: "Own record, attendance, leave, overtime, payslips and expenses.",
    RoleCode.PLATFORM_OWNER: "ConnectHiveCRM platform administration. No access to company employee data.",
}

PLATFORM_ROLES: frozenset[RoleCode] = frozenset({RoleCode.PLATFORM_OWNER})
TENANT_ROLES: tuple[RoleCode, ...] = tuple(r for r in RoleCode if r not in PLATFORM_ROLES)

PLATFORM_PERMISSIONS: frozenset[Perm] = frozenset(p for p in Perm if p.value.startswith("platform:"))
TENANT_PERMISSIONS: frozenset[Perm] = frozenset(Perm) - PLATFORM_PERMISSIONS

_SELF = {
    Perm.AI_ASSISTANT_USE,
    Perm.EMPLOYEES_READ_SELF,
    Perm.EMPLOYEES_UPDATE_SELF,
    Perm.ORG_READ,
    Perm.DOCUMENTS_UPLOAD_SELF,
    # Time, leave, pay and expense self-service (Phase 5).
    Perm.ATTENDANCE_PUNCH,
    Perm.LEAVE_REQUEST,
    Perm.OVERTIME_REQUEST,
    Perm.PAYSLIPS_READ_SELF,
    Perm.EXPENSES_SUBMIT,
    # Employee self-service and experience (Phase 6).
    Perm.PROFILE_CORRECTION_REQUEST,
    Perm.POLLS_VOTE,
    Perm.RECOGNITION_CREATE,
    # Strength plan self-service (Phase 7).
    Perm.TRAVEL_REQUEST,
    Perm.ASSETS_READ_SELF,
    Perm.TIMELINE_READ_SELF,
    Perm.SURVEYS_RESPOND,
    # Statutory payroll self-service (Phase 2).
    Perm.TAX_DECLARE_SELF,
    # Loans and salary advances self-service (Phase 3).
    Perm.LOANS_REQUEST_SELF,
    Perm.ADVANCES_REQUEST_SELF,
    # Phase 18 self-service.
    Perm.TIMESHEETS_SUBMIT,
    Perm.FEEDBACK_GIVE,
    Perm.ONE_ON_ONES_USE,
    Perm.GRIEVANCES_SUBMIT,
}
# Approvals for a reporting line (Phase 5).
_TEAM_APPROVALS = {
    Perm.ATTENDANCE_READ_TEAM,
    Perm.ATTENDANCE_CORRECT,
    Perm.LEAVE_APPROVE,
    Perm.OVERTIME_APPROVE,
    Perm.EXPENSES_APPROVE,
    Perm.TRAVEL_APPROVE,
    Perm.TIMELINE_READ,
    # Phase 3: manager stages of loan/advance approvals and the manager's exit clearance.
    Perm.LOANS_APPROVE,
    Perm.ADVANCES_APPROVE,
    Perm.EXIT_CLEARANCE,
    # Phase 18: the reporting line's weekly timesheets.
    Perm.TIMESHEETS_APPROVE,
    # Phase 19: the reporting line's rosters.
    Perm.ROSTERS_APPROVE,
}
# Day-to-day HR operations (Phase 4).
_HR_OPS = {
    Perm.EMPLOYEES_EXPORT,
    Perm.DOCUMENTS_READ,
    Perm.DOCUMENTS_UPLOAD,
    Perm.ONBOARDING_READ,
    Perm.ONBOARDING_MANAGE,
    Perm.OFFBOARDING_READ,
    Perm.REPORTS_READ,
}

ROLE_PERMISSIONS: dict[RoleCode, frozenset[Perm]] = {
    RoleCode.COMPANY_ADMIN: TENANT_PERMISSIONS,
    RoleCode.HR_ADMIN: frozenset(
        _SELF
        | {
            Perm.EMPLOYEES_READ_ALL,
            # Implied by read:all, but held explicitly so HR Admin can grant the Manager role.
            Perm.EMPLOYEES_READ_TEAM,
            Perm.EMPLOYEES_CREATE,
            Perm.EMPLOYEES_UPDATE,
            Perm.EMPLOYEES_DELETE,
            Perm.EMPLOYEES_READ_COMPENSATION,
            Perm.EMPLOYEES_UPDATE_COMPENSATION,
            Perm.ORG_DEPARTMENTS_MANAGE,
            Perm.ORG_LOCATIONS_MANAGE,
            Perm.ORG_TEAMS_MANAGE,
            Perm.ORG_CHANGES_MANAGE,
            Perm.PRIVACY_MANAGE,
            Perm.USERS_READ,
            Perm.USERS_INVITE,
            Perm.USERS_UPDATE,
            Perm.USERS_DEACTIVATE,
            Perm.ROLES_READ,
            Perm.AUDIT_READ,
            Perm.OPERATIONS_READ,
            Perm.NOTIFICATIONS_MANAGE,
            Perm.DASHBOARD_ORG,
            Perm.DASHBOARD_TEAM,
            Perm.DOCUMENTS_READ_SENSITIVE,
            Perm.DOCUMENTS_MANAGE,
            Perm.OFFBOARDING_MANAGE,
            Perm.ANNOUNCEMENTS_MANAGE,
            Perm.REPORTS_EXPORT,
            Perm.ATTENDANCE_READ_ALL,
            Perm.ATTENDANCE_MANAGE,
            Perm.SHIFTS_MANAGE,
            Perm.LEAVE_READ_ALL,
            Perm.LEAVE_MANAGE,
            Perm.PROFILE_CORRECTION_REVIEW,
            Perm.POLLS_MANAGE,
            Perm.RECOGNITION_MODERATE,
            Perm.ESIGNATURE_SEND,
            Perm.TRAVEL_READ_ALL,
            Perm.TRAVEL_MANAGE,
            Perm.ASSETS_READ,
            Perm.ASSETS_MANAGE,
            Perm.ANALYTICS_READ,
            Perm.SURVEYS_MANAGE,
            Perm.REMINDERS_MANAGE,
            Perm.ATTENDANCE_VERIFICATION_MANAGE,
            Perm.ATTENDANCE_VERIFICATION_REVIEW,
            Perm.WORKFLOWS_MANAGE,
            Perm.REPORTS_BUILD,
            Perm.REPORTS_SHARE,
            Perm.HEADCOUNT_READ,
            Perm.HEADCOUNT_MANAGE,
            Perm.PREBOARDING_READ,
            Perm.PREBOARDING_MANAGE,
            Perm.RECRUITMENT_READ,
            Perm.RECRUITMENT_MANAGE,
            Perm.RECRUITMENT_APPROVE,
            Perm.RECRUITMENT_NOTES,
            Perm.RECRUITMENT_SALARY,
            Perm.PROJECTS_READ_ALL,
            Perm.PROJECTS_CREATE,
            Perm.AI_KNOWLEDGE_MANAGE,
            Perm.AI_USAGE_READ,
            Perm.PERFORMANCE_MANAGE,
            Perm.PERFORMANCE_READ_ALL,
            Perm.LEARNING_MANAGE,
            Perm.LEARNING_READ_ALL,
            Perm.ENGAGEMENT_MANAGE,
            Perm.LOANS_READ_ALL,
            Perm.ADVANCES_READ_ALL,
            Perm.SETTLEMENT_READ,
            Perm.SETTLEMENT_MANAGE,
            Perm.SETTLEMENT_REVIEW,
            Perm.SETTLEMENT_POLICY_MANAGE,
            Perm.LEAVE_ENCASH_MANAGE,
            Perm.COMPENSATION_MANAGE,
            Perm.TIMESHEETS_MANAGE,
            Perm.GRIEVANCES_MANAGE,
            Perm.ROSTERS_MANAGE,
            Perm.BIOMETRIC_MANAGE,
            Perm.ATS_MANAGE,
            Perm.SUCCESSION_MANAGE,
            Perm.SUCCESSION_APPROVE,
            Perm.TALENT_ASSESS,
            Perm.TALENT_CALIBRATE,
            Perm.HELPDESK_AGENT,
            Perm.HELPDESK_CONFIDENTIAL,
            Perm.HELPDESK_MANAGE,
            Perm.LETTERS_MANAGE,
            Perm.LETTERS_APPROVE,
        }
        | _HR_OPS
        | _TEAM_APPROVALS
    ),
    RoleCode.HR_EXECUTIVE: frozenset(
        _SELF
        | _HR_OPS
        | {
            Perm.EMPLOYEES_READ_ALL,
            Perm.EMPLOYEES_CREATE,
            Perm.EMPLOYEES_UPDATE,
            Perm.DASHBOARD_ORG,
            Perm.ATTENDANCE_READ_ALL,
            Perm.ATTENDANCE_READ_TEAM,
            Perm.ATTENDANCE_CORRECT,
            Perm.LEAVE_READ_ALL,
            Perm.LEAVE_APPROVE,
            Perm.PROFILE_CORRECTION_REVIEW,
            Perm.TRAVEL_READ_ALL,
            Perm.TRAVEL_APPROVE,
            Perm.TIMELINE_READ,
            Perm.ASSETS_READ,
            Perm.ASSETS_MANAGE,
            Perm.REPORTS_BUILD,
            Perm.PREBOARDING_READ,
            Perm.RECRUITMENT_READ,
            Perm.RECRUITMENT_MANAGE,
            Perm.RECRUITMENT_NOTES,
            Perm.LEARNING_MANAGE,
            Perm.LEARNING_READ_ALL,
            Perm.PROJECTS_CREATE,
            Perm.EXIT_CLEARANCE,
            Perm.SETTLEMENT_READ,
            Perm.HELPDESK_AGENT,
            Perm.LETTERS_MANAGE,
        }
    ),
    RoleCode.MANAGER: frozenset(
        _SELF
        | _TEAM_APPROVALS
        | {Perm.EMPLOYEES_READ_TEAM, Perm.DASHBOARD_TEAM, Perm.PROJECTS_CREATE, Perm.TALENT_ASSESS}
    ),
    # Prepares payroll; approval is a separate permission held by Finance (and Company Admin).
    RoleCode.PAYROLL_ADMIN: frozenset(
        _SELF
        | {
            Perm.EMPLOYEES_READ_ALL,
            Perm.EMPLOYEES_READ_COMPENSATION,
            Perm.DASHBOARD_ORG,
            Perm.REPORTS_READ,
            Perm.ATTENDANCE_READ_ALL,
            Perm.LEAVE_READ_ALL,
            Perm.PAYROLL_READ,
            Perm.PAYROLL_CONFIGURE,
            Perm.PAYROLL_PROCESS,
            Perm.PAYSLIPS_READ_ALL,
            Perm.STATUTORY_READ,
            Perm.STATUTORY_MANAGE,
            Perm.COMPLIANCE_MANAGE,
            Perm.TAX_REVIEW,
            Perm.LOANS_READ_ALL,
            Perm.LOANS_MANAGE,
            Perm.ADVANCES_READ_ALL,
            Perm.ADVANCES_MANAGE,
            Perm.ARREARS_MANAGE,
            Perm.EXIT_CLEARANCE,
            Perm.SETTLEMENT_READ,
            Perm.SETTLEMENT_MANAGE,
            Perm.LEAVE_ENCASH_MANAGE,
            Perm.COMPENSATION_MANAGE,
        }
    ),
    RoleCode.FINANCE: frozenset(
        _SELF
        | {
            Perm.BILLING_READ,
            Perm.PAYROLL_READ,
            Perm.PAYROLL_APPROVE,
            Perm.PAYSLIPS_READ_ALL,
            Perm.STATUTORY_READ,
            Perm.COMPLIANCE_APPROVE,
            Perm.EXPENSES_READ_ALL,
            Perm.EXPENSES_APPROVE,
            Perm.EXPENSES_REIMBURSE,
            Perm.EXPENSES_MANAGE,
            Perm.TRAVEL_READ_ALL,
            Perm.HEADCOUNT_READ,
            Perm.HEADCOUNT_APPROVE,
            Perm.HEADCOUNT_BUDGET,
            Perm.PROJECTS_READ_ALL,
            Perm.PROJECTS_BUDGET,
            Perm.LOANS_READ_ALL,
            Perm.LOANS_APPROVE,
            Perm.LOANS_DISBURSE,
            Perm.ADVANCES_READ_ALL,
            Perm.ADVANCES_APPROVE,
            Perm.ADVANCES_DISBURSE,
            Perm.ARREARS_APPROVE,
            Perm.EXIT_CLEARANCE,
            Perm.SETTLEMENT_READ,
            Perm.SETTLEMENT_APPROVE,
            Perm.SETTLEMENT_POLICY_APPROVE,
            Perm.LEAVE_ENCASH_APPROVE,
            Perm.COMPENSATION_APPROVE,
        }
    ),
    RoleCode.EMPLOYEE: frozenset(_SELF),
    RoleCode.PLATFORM_OWNER: PLATFORM_PERMISSIONS,
}


def role_scope(role: RoleCode) -> str:
    return "platform" if role in PLATFORM_ROLES else "tenant"


def can_delegate(holder_permissions: frozenset[str] | set[str], role_permissions: set[str] | frozenset[str]) -> bool:
    """A role may be granted only if all its permissions are tenant permissions the granter holds."""
    tenant = {p.value for p in TENANT_PERMISSIONS}
    return set(role_permissions) <= set(holder_permissions) and set(role_permissions) <= tenant
