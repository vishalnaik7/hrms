"""Central feature registry.

Every sellable capability has a stable machine-readable key. Plans grant features by
key; the entitlement engine checks them. Registering a feature does **not** mean its
module exists: ``implemented`` is declared here, in code, because only shipping code can
make a module real. Migrations and ``sync_features`` copy this registry into the
``features`` table; the platform console can map features to plans but cannot mark a
feature implemented.
"""

from dataclasses import dataclass


@dataclass(frozen=True)
class FeatureDef:
    key: str
    name: str
    category: str
    description: str
    implemented: bool = False


FEATURES: tuple[FeatureDef, ...] = (
    # Built in Phase 1 / Foundation work.
    FeatureDef(
        "core.employee_directory",
        "Employee directory",
        "core",
        "Employee records, search, profiles and reporting lines",
        implemented=True,
    ),
    FeatureDef(
        "core.org_structure",
        "Organisation structure",
        "core",
        "Departments, locations, teams, designations and reporting lines",
        implemented=True,
    ),
    # Catalogue entries for modules planned in later phases.
    # Phase 4 Foundation modules.
    FeatureDef(
        "core.employee_documents",
        "Employee documents",
        "core",
        "Employee document storage, categories and review",
        implemented=True,
    ),
    FeatureDef(
        "core.onboarding", "Onboarding", "core", "New-joiner checklists, owners and due dates", implemented=True
    ),
    FeatureDef(
        "core.offboarding", "Offboarding", "core", "Exit checklists and explicit finalisation", implemented=True
    ),
    FeatureDef("core.notifications", "Notifications", "core", "In-app notification inbox", implemented=True),
    FeatureDef(
        "core.announcements",
        "Announcements",
        "core",
        "Company announcements to all or part of the company",
        implemented=True,
    ),
    FeatureDef(
        "core.basic_hr_reports",
        "HR reports",
        "core",
        "Headcount, structure, onboarding, offboarding and document reports",
        implemented=True,
    ),
    # Phase 5: time, leave, payroll and expenses.
    FeatureDef(
        "attendance.time_tracking",
        "Attendance",
        "attendance",
        "Clock in/out, daily attendance, policies and corrections",
        implemented=True,
    ),
    FeatureDef(
        "attendance.leave_management",
        "Leave management",
        "attendance",
        "Leave types, policies, balances, requests and approvals",
        implemented=True,
    ),
    FeatureDef(
        "attendance.shift_management",
        "Shifts and calendars",
        "attendance",
        "Shift templates, assignments, work calendars and holidays",
        implemented=True,
    ),
    FeatureDef(
        "attendance.overtime",
        "Overtime",
        "attendance",
        "Overtime eligibility, claims and approvals",
        implemented=True,
    ),
    FeatureDef(
        "attendance.geofencing",
        "Geofenced attendance",
        "attendance",
        "Location check at clock-in against company work-location geofences",
        implemented=True,
    ),
    FeatureDef(
        "payroll.payroll_processing",
        "Payroll processing",
        "payroll",
        "Pay components, salaries, payroll runs, approvals and payslips",
        implemented=True,
    ),
    # Phase 2: statutory payroll (PF, ESI, PT, LWF, TDS from approved rule versions), declarations and proofs.
    FeatureDef(
        "payroll.tax_management",
        "Tax management",
        "payroll",
        "Employee tax declarations and statements",
        implemented=True,
    ),
    FeatureDef(
        "expenses.expense_management",
        "Expense management",
        "expenses",
        "Expense claims, receipts, approvals and reimbursement records",
        implemented=True,
    ),
    # Phase 6: employee self-service and experience. Attendance, leave, payslip, expense and
    # document self-service use the module features above.
    FeatureDef(
        "ess.profile_self_service",
        "Profile corrections",
        "ess",
        "Employees request corrections to official profile fields; HR approves",
        implemented=True,
    ),
    FeatureDef(
        "ess.notification_preferences",
        "Notification preferences",
        "ess",
        "Per-category in-app and e-mail notification choices",
        implemented=True,
    ),
    FeatureDef(
        "ess.company_polls", "Company polls", "ess", "Named or anonymous polls for the company", implemented=True
    ),
    FeatureDef(
        "ess.employee_recognition",
        "Recognition",
        "ess",
        "Colleague recognition feed with reporting and moderation",
        implemented=True,
    ),
    FeatureDef(
        "analytics.people_analytics",
        "People analytics",
        "analytics",
        "Aggregated headcount, movement, tenure, leave, attendance and asset analytics",
        implemented=True,
    ),
    # Phase 7: Strength plan. Integrations (e-signature provider, SMS, identity provider) are
    # operational only once configured; the features gate the modules, not the integrations.
    FeatureDef(
        "strength.advanced_onboarding",
        "Onboarding templates",
        "strength",
        "Versioned onboarding/offboarding templates, conditional tasks and progress dashboards",
        implemented=True,
    ),
    FeatureDef(
        "strength.esignature",
        "E-signature",
        "strength",
        "Send employee documents for signature through a configured provider",
        implemented=True,
    ),
    FeatureDef("strength.travel_desk", "Travel desk", "strength", "Travel requests and approvals", implemented=True),
    FeatureDef(
        "strength.asset_tracking",
        "Asset tracking",
        "strength",
        "Company assets, assignments, transfers and returns",
        implemented=True,
    ),
    FeatureDef(
        "strength.employee_timeline",
        "Employee timeline",
        "strength",
        "One timeline of an employee's recorded events",
        implemented=True,
    ),
    FeatureDef("strength.exit_surveys", "Exit surveys", "strength", "Exit surveys for offboarding", implemented=True),
    FeatureDef(
        "strength.advanced_reports",
        "Advanced reports",
        "strength",
        "Report library with filters, saved reports, schedules and run history",
        implemented=True,
    ),
    FeatureDef(
        "strength.advanced_notifications",
        "Reminder rules",
        "strength",
        "Configurable reminders for tasks, approvals, documents, assets and surveys",
        implemented=True,
    ),
    FeatureDef(
        "strength.selfie_attendance",
        "Selfie clock-in",
        "strength",
        "Photo with clock-in for manual review (no face recognition)",
        implemented=True,
    ),
    FeatureDef("strength.sso", "Single sign-on", "strength", "OpenID Connect sign-in", implemented=True),
    FeatureDef(
        "strength.mobile_otp",
        "Mobile OTP",
        "strength",
        "Mobile number verification and sign-in with an SMS code",
        implemented=True,
    ),
    FeatureDef(
        "strength.employee_pulse", "Pulse surveys", "strength", "Short recurring pulse surveys", implemented=True
    ),
    FeatureDef(
        "strength.employee_surveys",
        "Employee surveys",
        "strength",
        "Engagement surveys with anonymous or named responses",
        implemented=True,
    ),
    FeatureDef(
        "workflows.workflow_automation",
        "Workflow automation",
        "workflows",
        "Event-driven workflows with conditions, safe actions and approval steps",
        implemented=True,
    ),
    # Phase 8: Growth plan.
    FeatureDef(
        "growth.custom_report_builder",
        "Custom report builder",
        "growth",
        "Reports built from a permission-aware field catalog, with charts, sharing and exports",
        implemented=True,
    ),
    FeatureDef(
        "growth.headcount_planning",
        "Headcount planning",
        "growth",
        "Planning scenarios, positions, forecasts and approvals",
        implemented=True,
    ),
    FeatureDef(
        "growth.advanced_preboarding",
        "Pre-boarding",
        "growth",
        "Pre-boarding checklists, candidate portal invitations and joining transition",
        implemented=True,
    ),
    # Phase 14.
    FeatureDef(
        "performance.goal_management",
        "Goal management",
        "performance",
        "Goals and OKRs with key results and alignment",
        implemented=True,
    ),
    FeatureDef(
        "performance.performance_reviews",
        "Performance reviews",
        "performance",
        "Review cycles, self and manager assessments, 360 feedback, calibration and improvement plans",
        implemented=True,
    ),
    FeatureDef(
        "learning.training_management",
        "Learning and development",
        "learning",
        "Course catalogue, enrolments and assignments, completions, certificates and skills gaps",
        implemented=True,
    ),
    # Phase 10.
    FeatureDef(
        "recruitment.candidate_management",
        "Candidate management",
        "recruitment",
        "Requisitions with approval, candidates, application pipeline, interviews, feedback and offers",
        implemented=True,
    ),
    FeatureDef(
        "recruitment.ai_resume_screening", "AI resume screening", "recruitment", "AI-assisted candidate screening"
    ),
    FeatureDef(
        "projects.project_management",
        "Project management",
        "projects",
        "Projects, members, milestones, tasks with dependencies, boards, comments, time entries and reports",
        implemented=True,
    ),
    FeatureDef("projects.resource_planning", "Resource planning", "projects", "Allocation and capacity planning"),
    FeatureDef("projects.revenue_forecasting", "Revenue forecasting", "projects", "Project billing and forecasts"),
    FeatureDef(
        "ai.hr_assistant",
        "AI HR assistant",
        "ai",
        "Assistant tools limited to the user's own permissions, with confirmation for drafts and actions",
        implemented=True,
    ),
    FeatureDef(
        "ai.policy_assistant",
        "AI policy assistant",
        "ai",
        "Policy search with citations; generated answers when the company enables an AI provider",
        implemented=True,
    ),
    FeatureDef("ai.document_processing", "AI document processing", "ai", "Extract data from uploaded documents"),
)

FEATURES_BY_KEY: dict[str, FeatureDef] = {f.key: f for f in FEATURES}
IMPLEMENTED_FEATURES: frozenset[str] = frozenset(f.key for f in FEATURES if f.implemented)

# Feature keys used directly by route guards (kept as constants to avoid typos).
EMPLOYEE_DIRECTORY = "core.employee_directory"
RECRUITMENT = "recruitment.candidate_management"
RESUME_SCREENING = "recruitment.ai_resume_screening"
PROJECTS = "projects.project_management"
AI_POLICY = "ai.policy_assistant"
AI_ASSISTANT = "ai.hr_assistant"
AI_DOCUMENTS = "ai.document_processing"
ORG_STRUCTURE = "core.org_structure"
EMPLOYEE_DOCUMENTS = "core.employee_documents"
ONBOARDING = "core.onboarding"
OFFBOARDING = "core.offboarding"
NOTIFICATIONS = "core.notifications"
ANNOUNCEMENTS = "core.announcements"
HR_REPORTS = "core.basic_hr_reports"
TIME_TRACKING = "attendance.time_tracking"
LEAVE = "attendance.leave_management"
SHIFTS = "attendance.shift_management"
OVERTIME = "attendance.overtime"
PAYROLL = "payroll.payroll_processing"
TAX_MANAGEMENT = "payroll.tax_management"
EXPENSES = "expenses.expense_management"
PROFILE_CORRECTIONS = "ess.profile_self_service"
NOTIFICATION_PREFERENCES = "ess.notification_preferences"
POLLS = "ess.company_polls"
RECOGNITION = "ess.employee_recognition"
GEOFENCING = "attendance.geofencing"
PEOPLE_ANALYTICS = "analytics.people_analytics"
ONBOARDING_TEMPLATES = "strength.advanced_onboarding"
ESIGNATURE = "strength.esignature"
TRAVEL = "strength.travel_desk"
ASSETS = "strength.asset_tracking"
TIMELINE = "strength.employee_timeline"
EXIT_SURVEYS = "strength.exit_surveys"
ADVANCED_REPORTS = "strength.advanced_reports"
PERF_GOALS = "performance.goal_management"
PERF_REVIEWS = "performance.performance_reviews"
LEARNING = "learning.training_management"
REMINDER_RULES = "strength.advanced_notifications"
SELFIE_ATTENDANCE = "strength.selfie_attendance"
SSO = "strength.sso"
MOBILE_OTP = "strength.mobile_otp"
PULSE_SURVEYS = "strength.employee_pulse"
EMPLOYEE_SURVEYS = "strength.employee_surveys"
WORKFLOWS = "workflows.workflow_automation"
REPORT_BUILDER = "growth.custom_report_builder"
HEADCOUNT = "growth.headcount_planning"
PREBOARDING = "growth.advanced_preboarding"


# Plan-level limits a plan version can set, and what each one counts.
LIMIT_KEYS: dict[str, str] = {
    "employees": "Employee records that are not archived",
    "admins": "Active or invited Company Admins",
    "users": "Active or invited users (a pending invitation holds a seat)",
    "storage_mb": "Stored documents, in MB (enforced when the documents module ships)",
    "api_requests_monthly": "API requests per calendar month (enforced when the public API ships)",
}

# Permissions (any one of them) a user needs to use an implemented feature; used for the
# permission step of an entitlement decision. Routes still declare their own exact
# permissions with require(...).
FEATURE_PERMISSIONS: dict[str, tuple[str, ...]] = {
    EMPLOYEE_DIRECTORY: ("employees:read:all", "employees:read:team", "employees:read:self"),
    ORG_STRUCTURE: ("org:read",),
    EMPLOYEE_DOCUMENTS: ("documents:read", "documents:upload", "documents:upload:self"),
    ONBOARDING: ("onboarding:read",),
    OFFBOARDING: ("offboarding:read",),
    ANNOUNCEMENTS: ("org:read",),
    HR_REPORTS: ("reports:read",),
    TIME_TRACKING: ("attendance:punch", "attendance:read:all", "attendance:read:team"),
    LEAVE: ("leave:request", "leave:read:all", "leave:approve", "leave:manage"),
    SHIFTS: ("shifts:manage", "attendance:read:all", "attendance:read:team", "attendance:punch"),
    OVERTIME: ("overtime:request", "overtime:approve"),
    PAYROLL: ("payroll:read", "payslips:read:self", "payslips:read:all"),
    EXPENSES: ("expenses:submit", "expenses:approve", "expenses:read:all", "expenses:reimburse"),
    PROFILE_CORRECTIONS: ("profile:correction:request", "profile:correction:review"),
    POLLS: ("polls:vote", "polls:manage"),
    RECOGNITION: ("recognition:create", "recognition:moderate"),
    GEOFENCING: ("attendance:punch", "attendance:verification:manage", "attendance:verification:review"),
    PEOPLE_ANALYTICS: ("analytics:read",),
    ONBOARDING_TEMPLATES: ("onboarding:manage", "offboarding:manage"),
    ESIGNATURE: ("esignature:send", "esignature:configure"),
    TRAVEL: ("travel:request", "travel:approve", "travel:read:all"),
    ASSETS: ("assets:read:self", "assets:read", "assets:manage"),
    TIMELINE: ("timeline:read:self", "timeline:read"),
    EXIT_SURVEYS: ("surveys:respond", "surveys:manage"),
    ADVANCED_REPORTS: ("reports:read",),
    REMINDER_RULES: ("reminders:manage",),
    SELFIE_ATTENDANCE: ("attendance:punch", "attendance:verification:manage", "attendance:verification:review"),
    SSO: ("security:manage",),
    MOBILE_OTP: ("security:manage", "employees:read:self"),
    PULSE_SURVEYS: ("surveys:respond", "surveys:manage"),
    EMPLOYEE_SURVEYS: ("surveys:respond", "surveys:manage"),
    WORKFLOWS: ("workflows:manage",),
    REPORT_BUILDER: ("reports:build",),
    HEADCOUNT: ("headcount:read", "headcount:manage", "headcount:approve"),
    PREBOARDING: ("preboarding:read", "preboarding:manage"),
}
