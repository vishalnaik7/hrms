# ConnectHiveCRM — Current Capabilities (verified 13 Dec 2026)

Read-only audit of the repository after Phase 17. Statuses follow the rules in
`competitor-feature-audit.md` §1. Per-feature evidence is in `feature-audit-evidence.md`.

## 1. Repository at a glance

| Item | Count / fact |
|---|---|
| Backend routers (`backend/app/api/v1`) | 47 files, 789 route decorators |
| Services / models | 90 service modules, 29 model modules |
| Migrations | 39 (head `0039`); RLS policies on tenant tables (`rls_tenant`) |
| Permission catalogue | `app/core/permissions.py` (about 160 permissions); custom roles |
| Plan feature registry | `app/billing/features.py`; each feature declares `implemented` (e.g. `recruitment.ai_resume_screening` is **not** implemented) |
| Backend tests | 102 files, 1,107 test functions; the last full run had 1,393 collected cases, all passing (12 Dec 2026) |
| Frontend | React/Vite. About 130 routes in `src/routes/router.tsx` (tenant app + platform console); PWA (manifest, service worker, offline page) |
| Frontend tests | 38 vitest files (207 tests); 18 Playwright specs (70 tests, including mobile 375 px) |
| Docs | 80 Markdown files across Phases 1–17 |

**Not run in this audit:** the test suites. They were last run on 12 Dec 2026, and nothing has
changed since, because this audit is read-only.

## 2. Implemented modules

| Module | Main routes | Notes |
|---|---|---|
| Core HR and organisation | `/employees`, `/org/*`, `/org/changes`, `/org/cost-centers`, `/documents`, `/company/imports` | Hierarchy with cycle checks; dated and bulk transfers; scanned documents |
| Onboarding / preboarding / offboarding | `/preboarding`, `/preboarding-portal`, checklists, `/checklist-templates`, `/exits`, `/clearances` | Candidate portal; conditional templates; no-dues clearance |
| Attendance and time | `/attendance`, `/shifts`, `/calendars`, `/overtime`, `/attendance/verification` | Geofence and selfie checks (no face matching, by design) |
| Leave | `/leave/*`, `/leave/encashment` | Ledger balances; accrual; carry-forward; sandwich rule |
| Payroll and statutory | `/payroll/*`, `/payslips`, `/payroll/statutory`, `/tax-declarations`, `/compliance` | Rules are four-eyes-approved data; India only |
| Settlements | `/loans`, `/advances`, `/payroll/arrears`, `/settlements`, gratuity | F&F lifecycle; compliance caveats |
| Expenses, travel, assets | `/expenses`, `/travel`, `/assets` | Nothing is booked or paid out automatically |
| Recruitment | `/recruitment/*` (47 routes) | Requisitions → offers → preboarding; deterministic resume parsing and matching |
| Performance, learning, engagement | `/goals`, `/performance/*`, `/learning/*`, `/engagement/*`, `/surveys`, polls, recognition | OKRs, calibration, PIP, skills gap |
| Projects | `/projects`, `/tasks` | Tasks, dependencies, time logs, workload |
| Workflows | `/workflows/*`, approvals | Builder, branching, SLA, escalation, delegation, versions, insights |
| Analytics and reports | `/analytics`, `/enterprise-dashboard`, `/reports`, `/reports/library`, `/report-builder` | Definitions and suppression; scheduled runs; CSV, XLSX and PDF |
| Notifications | `/notifications`, announcements, `/me/push`, reminders, digests | Web push; e-mail and SMS adapters |
| AI | `/assistant/*` | Governance complete; provider calls blocked |
| Security and SaaS | `/auth`, `/company/security` (OIDC/SAML, OTP), `/platform/*`, billing, `/privacy/*`, audit | RLS multi-tenancy; plans and entitlements; platform console |
| Integrations | `/integrations`, webhooks, e-signature, SMS webhook, calendar feed | Generic signed webhook; vendor connectors not claimed |

## 3. Complete features (96)

| Category | Feature | Keka | Darwinbox | Evidence |
|---|---|---|---|---|
| Core HR | Employee database | VERIFIED | VERIFIED | api/v1/employees.py (12 routes); trigram search index; tests/test_employees.py, test_tenant_isolation.py |
| Core HR | Employee profiles | VERIFIED | VERIFIED | employees + people.py (emergency contacts, masked bank with audited reveal); /employees/:id; test_employee_profiles.py, test_people.py |
| Core HR | Employee lifecycle | VERIFIED | VERIFIED | preboarding → onboarding → status changes → offboarding/exit (checklists, preboarding, settlement routers); test_preboarding.py, test_checklists.py, test_phase3_settlement.py |
| Core HR | Organisation structure | VERIFIED | VERIFIED | api/v1/org.py departments (parent, cycle check), locations, teams, /org/chart; test_org_structure.py |
| Core HR | Department management | VERIFIED | VERIFIED | /org/departments CRUD + archive; /admin/departments |
| Core HR | Designations and job levels | VERIFIED | VERIFIED | /org/designations (level); skill requirements per designation (limitation: No job architecture/grade bands with pay ranges) |
| Core HR | Reporting hierarchy | VERIFIED | VERIFIED | employees.manager_id; manager_chain_contains cycle prevention; org chart |
| Core HR | Cost centres | VERIFIED | VERIFIED | Phase 17: models/governance.CostCenter, /org/cost-centers, department mapping; test_phase17_org.py (limitation: Not yet used in payroll journals (no GL export)) |
| Core HR | Employee transfers | VERIFIED | VERIFIED | Phase 17: /org/changes (dated, bulk, worker-applied, cancel, history); test_phase17_org.py |
| Core HR | Employee documents | VERIFIED | VERIFIED | api/v1/documents.py, scanned uploads (ClamAV), categories, expiry reminders; test_documents.py, test_scanning.py |
| Core HR | Employee history | VERIFIED | VERIFIED | /org/employees/{id}/assignments, /employees/{id}/activity, /me/timeline; test_timeline.py |
| Attendance & workforce | Attendance tracking | VERIFIED | VERIFIED | api/v1/attendance.py (41 routes): clock-in/out, daily summaries, finalisation job; test_attendance.py, test_time_concurrency.py |
| Attendance & workforce | Shift management | VERIFIED | VERIFIED | /shifts templates + employee/team assignments (schedule_service) |
| Attendance & workforce | Geofencing | VERIFIED | NOT FOUND IN PUBLIC SOURCES | api/v1/verification.py geofences + location check; feature attendance.geofencing; test_verification.py (limitation: Check at punch only; no continuous tracking) |
| Attendance & workforce | Attendance regularisation | VERIFIED | VERIFIED | /attendance/corrections with review, cancel, history |
| Attendance & workforce | Overtime | VERIFIED | VERIFIED | /overtime eligibility, claims, approval, supersede; payroll link; test_overtime_expenses.py |
| Attendance & workforce | Holiday calendars | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | /calendars + holidays, location/employee assignment, ICS feed |
| Leave | Leave policies | VERIFIED | VERIFIED | /leave/types + policies (half-day, sandwich rule, negative balance); test_leave.py |
| Leave | Leave balances | VERIFIED | VERIFIED | Ledger-based balances (/leave/balances, /leave/ledger, adjust) |
| Leave | Leave approval workflows | VERIFIED | VERIFIED | /leave/requests/{id}/decision + workflow engine events; history |
| Leave | Leave encashment | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | /leave/encashment (approve, reverse) — Phase 3; test_phase3_engines.py (limitation: Company policy, not a statutory claim) |
| Leave | Leave carry-forward | VERIFIED | NOT FOUND IN PUBLIC SOURCES | carry_forward_max + expiry months, ledger rows |
| Leave | Team leave calendar | VERIFIED | NOT FOUND IN PUBLIC SOURCES | /leave/calendar; ICS calendar feed shows 'on leave' only |
| Payroll & compensation | Payroll processing | VERIFIED | VERIFIED | api/v1/payroll.py: periods, runs, calculate, submit, approve, payments recorded; test_payroll.py (limitation: Payments are recorded, never sent) |
| Payroll & compensation | Salary structures | VERIFIED | VERIFIED | Effective-dated salary configurations per employee |
| Payroll & compensation | Salary components | VERIFIED | VERIFIED | /payroll/components |
| Payroll & compensation | Payroll approval | VERIFIED | VERIFIED | submit → approve (different person), history |
| Payroll & compensation | Payslips | VERIFIED | VERIFIED | /payslips + PDF (payslip_pdf.py) |
| Payroll & compensation | Reimbursements | VERIFIED | VERIFIED | Expense claims → reimburse (recorded); test_overtime_expenses.py |
| Recruitment (ATS) | Job requisitions | NOT FOUND IN PUBLIC SOURCES | VERIFIED | /recruitment/requisitions with approval actions, history, pipeline; test_recruitment.py |
| Recruitment (ATS) | Candidate database | VERIFIED | VERIFIED | /recruitment/candidates (dedupe/merge, documents, notes, retention) |
| Recruitment (ATS) | Resume parsing | NOT FOUND IN PUBLIC SOURCES | VERIFIED | integrations/resume_parser.py (deterministic, excerpts, scanned files); test_screening.py (limitation: Not AI; no OCR of scanned images) |
| Recruitment (ATS) | Interview feedback | VERIFIED | VERIFIED | Scorecard feedback with revisions |
| Recruitment (ATS) | Offer management | VERIFIED | VERIFIED | Offers with approval actions, candidate response, handoff to preboarding (limitation: Offer letters are not generated) |
| Onboarding & offboarding | Preboarding | VERIFIED | VERIFIED | /preboarding + candidate portal (session, tasks, uploads); test_preboarding.py |
| Onboarding & offboarding | Digital onboarding | VERIFIED | VERIFIED | Checklists, templates by conditions, /my-onboarding; test_checklists.py, test_templates.py |
| Onboarding & offboarding | Document collection | VERIFIED | VERIFIED | Preboarding/onboarding uploads (scanned) |
| Onboarding & offboarding | Task assignment | VERIFIED | VERIFIED | Checklist tasks with owners and due dates |
| Onboarding & offboarding | Asset handover | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Asset assign/return + offboarding asset tasks (/assets/offboarding/{id}/tasks) |
| Onboarding & offboarding | Clearance workflows | VERIFIED | NOT FOUND IN PUBLIC SOURCES | /clearances by department with automatic checks (assets, loans, claims) |
| Performance & talent | Performance reviews | VERIFIED | VERIFIED | api/v1/performance.py cycles, self/manager reviews, acknowledge; test_performance.py |
| Performance & talent | Goals and OKRs | VERIFIED | VERIFIED | Goals with weights, key results, parent cascade (models/performance.py) |
| Performance & talent | Skill matrices | VERIFIED | VERIFIED | /employees/{id}/skills, /skills-gap, designation requirements |
| Performance & talent | Performance calibration | VERIFIED | VERIFIED | /performance/cycles/{id}/calibration, /reviews/{id}/calibrate |
| Performance & talent | PIP | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | /performance/plans with actions |
| Learning & development | Course management | VERIFIED | UNVERIFIED | /learning/courses (formats online/classroom/external/video) |
| Learning & development | Certifications | NOT FOUND IN PUBLIC SOURCES | UNVERIFIED | Certificate number + expiry on completion; certificate upload |
| Learning & development | Training assignments | VERIFIED | UNVERIFIED | HR/manager assignment, overdue reporting; test_learning_engagement.py |
| Learning & development | Skill-gap analysis | VERIFIED | VERIFIED | /employees/{id}/skills-gap; completion raises skill levels |
| Learning & development | Learning analytics | VERIFIED | VERIFIED | /learning/dashboard + enterprise dashboard learning section |
| Engagement & experience | Employee self-service | VERIFIED | VERIFIED | api/v1/me.py (profile, corrections, onboarding, preferences, push); test_self_service.py |
| Engagement & experience | Announcements | VERIFIED | VERIFIED | notifications.announcements (audience by dept/location, publish, archive) |
| Engagement & experience | Polls | VERIFIED | VERIFIED | experience.polls (anonymous or named; test_experience.py) |
| Engagement & experience | Praise and recognition | VERIFIED | VERIFIED | recognition_service (categories, moderation, limits) (limitation: No points or rewards) |
| Engagement & experience | Surveys | VERIFIED | VERIFIED | api/v1/surveys.py (exit, pulse, engagement; min group size); test_surveys.py |
| Engagement & experience | Employee experience surveys (eNPS/engagement) | VERIFIED | UNVERIFIED | engagement trend, department scores, action plans (engagement_service) |
| Expense, travel & assets | Expense claims | VERIFIED | VERIFIED | api/v1/expenses.py claims, items, receipts, decision, reimburse; test_overtime_expenses.py |
| Expense, travel & assets | Travel requests | VERIFIED | VERIFIED | api/v1/travel.py (submit, attachments); test_travel.py |
| Expense, travel & assets | Travel approvals | VERIFIED | VERIFIED | review/approve/reject/complete |
| Expense, travel & assets | Corporate assets | VERIFIED | NOT FOUND IN PUBLIC SOURCES | api/v1/assets.py register, categories, export; test_assets.py |
| Expense, travel & assets | Asset allocation | VERIFIED | NOT FOUND IN PUBLIC SOURCES | /assets/{id}/assign, transfer |
| Expense, travel & assets | Asset return | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | /assets/{id}/return |
| Projects & time | Project allocation | VERIFIED | NOT FOUND IN PUBLIC SOURCES | /projects members, workload; test_projects.py |
| Projects & time | Task management | VERIFIED | NOT FOUND IN PUBLIC SOURCES | /tasks with dependencies, comments, attachments |
| Automation & workflow | Approval workflows | VERIFIED | VERIFIED | workflow_service (sequential/parallel approvals); test_workflows.py |
| Automation & workflow | Workflow builder | VERIFIED | VERIFIED | /workflows editor, versions, templates |
| Automation & workflow | Conditional rules | VERIFIED | VERIFIED | Conditions and branching; test_workflow_branching.py |
| Automation & workflow | Scheduled triggers | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | schedule.weekly / schedule.monthly events (workflow_catalog.py) |
| Automation & workflow | SLA management | VERIFIED | VERIFIED | /workflows/sla, Phase 17 bottlenecks |
| Automation & workflow | Escalations | VERIFIED | VERIFIED | Escalation/expiry on approval steps; test_workflow_controls.py |
| Automation & workflow | Delegation | VERIFIED | NOT FOUND IN PUBLIC SOURCES | Delegate decisions (Phase 14) |
| Automation & workflow | Notifications | VERIFIED | VERIFIED | In-app centre, digests, web push, preferences; test_notification_center.py, test_push.py (limitation: SMTP/SMS live delivery blocked) |
| Automation & workflow | Webhooks | VERIFIED | VERIFIED | Signed outbound webhooks (X-CHCRM-Signature); test_webhooks.py |
| Analytics & reporting | Headcount reports | VERIFIED | VERIFIED | analytics headcount trend + breakdown; test_analytics.py |
| Analytics & reporting | Attrition analytics | VERIFIED | VERIFIED | Phase 17 attrition section; test_phase17_analytics.py |
| Analytics & reporting | Retention analytics | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Phase 17 cohort retention |
| Analytics & reporting | Attendance analytics | VERIFIED | VERIFIED | analytics attendance + overtime sections |
| Analytics & reporting | Payroll analytics | NOT FOUND IN PUBLIC SOURCES | VERIFIED | Enterprise dashboard payroll section; payroll summary library report |
| Analytics & reporting | Performance analytics | VERIFIED | VERIFIED | Enterprise dashboard performance section; calibration distribution |
| Analytics & reporting | Workforce planning | NOT FOUND IN PUBLIC SOURCES | VERIFIED | /headcount scenarios, positions, approvals, fills; test_headcount.py |
| Analytics & reporting | Custom reports | NOT FOUND IN PUBLIC SOURCES | VERIFIED | /report-builder (validated preview, sharing); test_report_builder.py |
| Analytics & reporting | Scheduled reports | VERIFIED | VERIFIED | Report-library schedules (idempotent runs); test_reports_phase11.py |
| Analytics & reporting | Exportable dashboards | NOT FOUND IN PUBLIC SOURCES | VERIFIED | Enterprise dashboard CSV; CSV/XLSX/PDF report exports |
| AI & intelligent HR | Resume matching | VERIFIED | VERIFIED | Deterministic evidence match (screening_service.match) (limitation: Not AI; no ranking by design) |
| AI & intelligent HR | AI governance and human approvals | VERIFIED | VERIFIED | ai_governance_service (opt-in, quotas, versioned config, logs); test_ai_governance.py |
| SaaS & enterprise admin | Multi-tenancy | NOT FOUND IN PUBLIC SOURCES | VERIFIED | Postgres RLS (hrms_app NOBYPASSRLS) + tenant filters; test_rls.py, test_tenant_isolation.py |
| SaaS & enterprise admin | Tenant provisioning | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Self-registration + e-mail verification; test_registration.py |
| SaaS & enterprise admin | Tenant configuration | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Company profile/settings, branding, domains; test_company_profile.py, test_domains.py |
| SaaS & enterprise admin | Subscription plans | VERIFIED | NOT FOUND IN PUBLIC SOURCES | Plans, add-ons, catalogue; test_plans.py, test_subscriptions.py |
| SaaS & enterprise admin | Feature entitlements | VERIFIED | NOT FOUND IN PUBLIC SOURCES | billing/entitlements.py + overrides; test_entitlements.py |
| SaaS & enterprise admin | Platform administration | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Platform console (tenants, plans, flags, incidents, usage); test_platform.py |
| SaaS & enterprise admin | Role-based access | VERIFIED | VERIFIED | 162-permission catalogue, custom roles; test_permissions.py, test_roles.py |
| SaaS & enterprise admin | Audit logs | VERIFIED | VERIFIED | Hash-chained, sealed, exportable (Phase 15); test_phase15_operations.py |
| SaaS & enterprise admin | Data retention | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Retention jobs (verification, audit, recruitment) + legal-hold exception |
| SaaS & enterprise admin | Privacy management | VERIFIED | VERIFIED | Phase 17 privacy requests, legal holds, classification, access history |
| SaaS & enterprise admin | Webhook management | VERIFIED | VERIFIED | /integrations connections, delivery log, retries; test_integrations.py |

## 4. Partial features (37)

The last column is the main limitation that keeps each feature from being complete.

| Category | Feature | Keka | Darwinbox | Main limitation |
|---|---|---|---|---|
| Core HR | Bulk employee operations | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | No bulk field update, bulk letters or bulk status change UI |
| Attendance & workforce | Selfie attendance | VERIFIED | NOT FOUND IN PUBLIC SOURCES | Deliberately no face matching (models/verification.py docstring) |
| Attendance & workforce | Timesheets | VERIFIED | VERIFIED | No timesheet submission/approval, no payroll feed |
| Attendance & workforce | Workforce scheduling | VERIFIED | VERIFIED | No demand-based or rule-based auto-scheduling |
| Leave | Accrual rules | VERIFIED | NOT FOUND IN PUBLIC SOURCES | Leave year fixed to Jan–Dec; no tenure-based or pro-rata rules found |
| Payroll & compensation | Provident Fund (PF) | VERIFIED | VERIFIED | Facts marked 'unconfirmed'; ECR/challan formats not validated; compliance sign-off pending |
| Payroll & compensation | ESI | VERIFIED | VERIFIED | Same as PF |
| Payroll & compensation | Professional tax | VERIFIED | VERIFIED | Other states absent |
| Payroll & compensation | Gratuity | VERIFIED | NOT FOUND IN PUBLIC SOURCES | Template pending validation; calculation 'unavailable' until approved |
| Payroll & compensation | Bonus | VERIFIED | VERIFIED | No bonus plans or Payment of Bonus Act calculation |
| Payroll & compensation | Full and final settlement | VERIFIED | NOT FOUND IN PUBLIC SOURCES | Tax exemptions/perquisites not calculated; not compliance-validated |
| Payroll & compensation | Compensation revisions | VERIFIED | VERIFIED | No revision cycle, merit matrix, budgets or letters |
| Payroll & compensation | Payroll integrations | VERIFIED | VERIFIED | No accounting/bank connectors, no GL journal |
| Recruitment (ATS) | Candidate screening | VERIFIED | VERIFIED | No ranking/scoring by design; feature recruitment.ai_resume_screening not implemented |
| Recruitment (ATS) | Interview scheduling | VERIFIED | VERIFIED | No calendar availability sync or candidate self-scheduling |
| Recruitment (ATS) | Candidate communication | NOT FOUND IN PUBLIC SOURCES | VERIFIED | No candidate e-mail templates or communication log |
| Recruitment (ATS) | Recruitment analytics | VERIFIED | VERIFIED | No time-to-hire, source effectiveness or funnel conversion reports |
| Onboarding & offboarding | Employee induction | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | No induction programme or sessions |
| Onboarding & offboarding | Exit interviews | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | No exit-interview scheduling or record |
| Performance & talent | Continuous feedback | VERIFIED | VERIFIED | No anytime feedback, no 1:1s |
| Performance & talent | 360-degree reviews | VERIFIED | VERIFIED | No reviewer rules/weightage; anonymity not verified |
| Performance & talent | Competency management | VERIFIED | VERIFIED | No competency library or competency ratings in reviews |
| Performance & talent | Promotion workflows | VERIFIED | VERIFIED | No promotion process, budgets or letters |
| Learning & development | LMS | VERIFIED | UNVERIFIED | No content hosting or player; courses link out |
| Learning & development | Video learning | VERIFIED | UNVERIFIED | No video hosting or progress tracking |
| Learning & development | Offline / classroom learning | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | No session scheduling or attendance |
| Engagement & experience | Employee social feed | VERIFIED | VERIFIED | No general posts, groups or comments |
| Engagement & experience | Mobile employee experience | VERIFIED | VERIFIED | No native iOS/Android app; native UI quality needs manual review |
| Expense, travel & assets | Expense policies | VERIFIED | VERIFIED | No grade/location policies or budgets |
| Expense, travel & assets | Asset maintenance | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | No schedules, vendors or costs |
| Expense, travel & assets | Inventory management | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | No consumables/stock |
| Projects & time | Project timesheets | VERIFIED | VERIFIED | No approval or billing |
| Projects & time | Resource planning | VERIFIED | NOT FOUND IN PUBLIC SOURCES | No capacity planning |
| Automation & workflow | Integration automation | VERIFIED | VERIFIED | Slack live blocked; no vendor connectors |
| SaaS & enterprise admin | Usage metering | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Storage/API limits shown, not enforced |
| SaaS & enterprise admin | API integrations | VERIFIED | VERIFIED | No third-party API keys/OAuth clients or public API docs |
| SaaS & enterprise admin | Enterprise security | VERIFIED | VERIFIED | No MFA, no SOC 2/ISO, no external pentest |

## 5. Blocked features (13)

These are implemented or designed in code, but they cannot be called working without credentials, infrastructure or a compliance sign-off.

| Category | Feature | Keka | Darwinbox | Blocker |
|---|---|---|---|---|
| Payroll & compensation | Income-tax calculation | VERIFIED | VERIFIED | No income-tax rule shipped (official sources unreachable); needs compliance sign-off |
| Payroll & compensation | TDS | VERIFIED | VERIFIED | Blocked on approved income-tax rules |
| Recruitment (ATS) | AI recruitment assistance | VERIFIED | VERIFIED | AI_PROVIDER=none |
| Onboarding & offboarding | E-signatures | VERIFIED | VERIFIED | Only the 'simulated' provider is configured |
| Engagement & experience | HR chatbot | VERIFIED | VERIFIED | No AI provider; labelled fallbacks only |
| AI & intelligent HR | HR policy assistant | VERIFIED | VERIFIED | No provider; passages-only fallback |
| AI & intelligent HR | AI employee support (actions) | VERIFIED | VERIFIED | No provider |
| AI & intelligent HR | Interview assistance | VERIFIED | VERIFIED | No provider |
| AI & intelligent HR | AI workforce insights | VERIFIED | VERIFIED | No provider; deterministic analytics exist separately |
| AI & intelligent HR | AI workflow assistance | NOT FOUND IN PUBLIC SOURCES | VERIFIED | No provider |
| SaaS & enterprise admin | Billing | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Live test-mode verification never run (no keys/tunnel) |
| SaaS & enterprise admin | Single sign-on | VERIFIED | VERIFIED | No real IdP tested |
| Additional competitor capabilities | Data residency choice | VERIFIED | NOT FOUND IN PUBLIC SOURCES | No production hosting exists |

## 6. Cross-cutting limitations

* **No live external services:**
  * AI provider, Razorpay live verification, SMTP, SMS, Slack, S3, IdP and Sentry are BLOCKED;
  * e-signature uses a simulator.
* **No staging or production environment.** Capacity figures come from a laptop only.
* **Statutory payroll** is engineering-complete, but not compliance-approved:
  * there are no income-tax rules;
  * PT covers Maharashtra only;
  * filing formats are not validated.
* **No native mobile apps.** The web app is responsive and installable as a PWA. Its UX quality
  on devices needs manual review.
* **No frontend lint configuration.** There is no ESLint config.
