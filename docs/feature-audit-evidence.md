# Feature Audit Evidence

Audit date: 13 December 2026 · Competitor research date: 12–13 December 2026.
This is the evidence log behind `competitor-feature-audit.md`.

## 1. Scope and method

**Scope.** The whole local repository `c:\Users\Vishal\Dev\HRMS`:

* `backend/app`: API, services, models, billing, statutory, integrations, workers;
* `backend/migrations` (Alembic, head 0039) and `backend/tests`;
* `frontend/src`: routes, features, API client, permissions;
* `frontend/e2e`;
* `docs/`.

It is not a git repository, so there is no commit history to cite.

**How each feature was verified:**

1. Locate the API route, the service and the model in code. A table or screen alone was not
   enough.
2. Check that a permission gate exists (`require_permission`) and that the tables are
   tenant-scoped under Postgres RLS (`hrms_app` NOBYPASSRLS).
3. Check that the frontend calls the endpoint. No placeholder screens were counted.
4. Check test coverage in `backend/tests`, vitest and Playwright.
5. Check the integrations: anything that needs a provider credential, and only works in
   simulated or console mode, is **BLOCKED**, not COMPLETE.
6. Check the AI features: the AI gateway is off without a provider key, and deterministic
   fallbacks are not counted as AI.

**Tests used as evidence.** These are the last full runs on 12 December 2026, on dev and test
databases only:

| Suite | Result |
|---|---|
| Backend (pytest) | 1393/1393 passed |
| Frontend (vitest) | 207/207 passed |
| End-to-end (Playwright) | 70/70 passed |

`tsc`, the build, `ruff` and `mypy` were clean. No tests were re-run in this audit, because no
code changed. No destructive database operation was needed.

**Not verified by this audit:**

* visual and UX quality (manual review needed);
* real-device mobile behaviour;
* live behaviour of external providers (no credentials);
* staging and production;
* load at production scale;
* any competitor capability behind a login, demo or help centre.

## 2. Repository inventory

| Item | Count |
|---|---|
| API router modules (`backend/app/api/v1`) | 39 files with `@router` routes (558 module-level decorators) + additional routers wired in `main`/sub-modules; 789 route decorators in total |
| Services | 90 |
| Model modules | 29 |
| Alembic migrations | 39 (head 0039) |
| Permissions | ≈160 |
| Backend test files / test functions / collected cases | 102 / 1,107 / 1,393 |
| Frontend routes | ≈130 |
| Vitest files / tests | 38 / 207 |
| Playwright specs / tests | 18 / 70 |
| Docs | ≈80 (before this audit) |

### Route decorators per router file (`@router.*`, module level)

| Router | Routes | Router | Routes | Router | Routes |
|---|---:|---|---:|---|---:|
| billing | 50 | recruitment | 47 | performance | 38 |
| payroll | 26 | assistant | 21 | workflows | 21 |
| leave | 19 | org | 19 | users | 19 |
| assets | 17 | attendance | 17 | expenses | 17 |
| headcount | 16 | me | 16 | surveys | 16 |
| verification | 16 | projects | 14 | auth | 13 |
| operations | 13 | report_builder | 13 | travel | 13 |
| employees | 12 | integrations | 11 | preboarding | 11 |
| report_library | 11 | reports | 11 | documents | 10 |
| imports | 9 | company | 8 | esignature | 7 |
| platform | 7 | domains | 5 | dashboard | 4 |
| health | 3 | enterprise_dashboard | 2 | reminders | 2 |
| timeline | 2 | analytics | 1 | sms | 1 |

## 3. Key evidence for the classification rules

| Rule | Evidence |
|---|---|
| Plan features not implemented are not counted | `app/billing/features.py` `implemented` flag; e.g. `recruitment.ai_resume_screening` is `implemented=False` |
| Statutory rules need validation | `app/statutory/templates.py`: 5 templates (PF ×2, ESI, PT-Maharashtra, gratuity), each with listed unconfirmed facts; four-eyes approval; no income-tax templates |
| Deterministic tools are not AI | `app/integrations/resume_parser.py` (rule-based); `screening_service.match` shows evidence only, no ranking |
| Simulated providers are BLOCKED | e-signature `simulated` provider; Slack/SMTP/SMS console/log modes; Razorpay test keys absent; OIDC tested only against a mock IdP |
| Selfie is not biometric | verification stores the photo; no face matching; geofence checked at punch only |
| Mobile is a PWA | `frontend/public/manifest.webmanifest`, `sw.js`, `offline.html`; web push; no native project |

## 4. Feature-by-feature evidence

### A. Core HR

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Employee database | COMPLETE | api/v1/employees.py (12 routes); trigram search index; tests/test_employees.py, test_tenant_isolation.py | — |
| Employee profiles | COMPLETE | employees + people.py (emergency contacts, masked bank with audited reveal); /employees/:id; test_employee_profiles.py, test_people.py | — |
| Employee lifecycle | COMPLETE | preboarding → onboarding → status changes → offboarding/exit (checklists, preboarding, settlement routers); test_preboarding.py, test_checklists.py, test_phase3_settlement.py | — |
| Organisation structure | COMPLETE | api/v1/org.py departments (parent, cycle check), locations, teams, /org/chart; test_org_structure.py | — |
| Department management | COMPLETE | /org/departments CRUD + archive; /admin/departments | — |
| Designations and job levels | COMPLETE | /org/designations (level); skill requirements per designation | No job architecture/grade bands with pay ranges |
| Reporting hierarchy | COMPLETE | employees.manager_id; manager_chain_contains cycle prevention; org chart | — |
| Cost centres | COMPLETE | Phase 17: models/governance.CostCenter, /org/cost-centers, department mapping; test_phase17_org.py | Not yet used in payroll journals (no GL export) |
| Employee transfers | COMPLETE | Phase 17: /org/changes (dated, bulk, worker-applied, cancel, history); test_phase17_org.py | — |
| Employee documents | COMPLETE | api/v1/documents.py, scanned uploads (ClamAV), categories, expiry reminders; test_documents.py, test_scanning.py | — |
| Employee history | COMPLETE | /org/employees/{id}/assignments, /employees/{id}/activity, /me/timeline; test_timeline.py | — |
| Bulk employee operations | PARTIAL | CSV import (/company/imports), bulk org changes (Phase 17), bulk application moves | No bulk field update, bulk letters or bulk status change UI |

### B. Attendance & workforce

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Attendance tracking | COMPLETE | api/v1/attendance.py (41 routes): clock-in/out, daily summaries, finalisation job; test_attendance.py, test_time_concurrency.py | — |
| Shift management | COMPLETE | /shifts templates + employee/team assignments (schedule_service) | — |
| Roster planning | MISSING | No roster board, open-shift fill or swap requests | — |
| Shift rotation | MISSING | No rotation patterns (keyword sweep: none) | — |
| Geofencing | COMPLETE | api/v1/verification.py geofences + location check; feature attendance.geofencing; test_verification.py | Check at punch only; no continuous tracking |
| Selfie attendance | PARTIAL | Selfie capture, review queue, consent and retention (verification_service) | Deliberately no face matching (models/verification.py docstring) |
| Biometric device integration | MISSING | No device connector (keyword sweep) | — |
| Attendance regularisation | COMPLETE | /attendance/corrections with review, cancel, history | — |
| Overtime | COMPLETE | /overtime eligibility, claims, approval, supersede; payroll link; test_overtime_expenses.py | — |
| Timesheets | PARTIAL | Per-task time logs in projects (/tasks/{id}/time) | No timesheet submission/approval, no payroll feed |
| Holiday calendars | COMPLETE | /calendars + holidays, location/employee assignment, ICS feed | — |
| Workforce scheduling | PARTIAL | Per-day schedule resolution (calendar → shift → policy default) | No demand-based or rule-based auto-scheduling |

### C. Leave

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Leave policies | COMPLETE | /leave/types + policies (half-day, sandwich rule, negative balance); test_leave.py | — |
| Leave balances | COMPLETE | Ledger-based balances (/leave/balances, /leave/ledger, adjust) | — |
| Accrual rules | PARTIAL | accrual_frequency annual/monthly + worker job | Leave year fixed to Jan–Dec; no tenure-based or pro-rata rules found |
| Leave approval workflows | COMPLETE | /leave/requests/{id}/decision + workflow engine events; history | — |
| Compensatory off | MISSING | No comp-off model or rule (keyword sweep) | — |
| Leave encashment | COMPLETE | /leave/encashment (approve, reverse) — Phase 3; test_phase3_engines.py | Company policy, not a statutory claim |
| Leave carry-forward | COMPLETE | carry_forward_max + expiry months, ledger rows | — |
| Team leave calendar | COMPLETE | /leave/calendar; ICS calendar feed shows 'on leave' only | — |

### D. Payroll & compensation

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Payroll processing | COMPLETE | api/v1/payroll.py: periods, runs, calculate, submit, approve, payments recorded; test_payroll.py | Payments are recorded, never sent |
| Salary structures | COMPLETE | Effective-dated salary configurations per employee | — |
| Salary components | COMPLETE | /payroll/components | — |
| Payroll approval | COMPLETE | submit → approve (different person), history | — |
| Payslips | COMPLETE | /payslips + PDF (payslip_pdf.py) | — |
| Income-tax calculation | BLOCKED | Engine app/statutory/income_tax.py + projections exist | No income-tax rule shipped (official sources unreachable); needs compliance sign-off |
| Provident Fund (PF) | PARTIAL | app/statutory/pf.py + official-source templates imported as drafts, four-eyes approval | Facts marked 'unconfirmed'; ECR/challan formats not validated; compliance sign-off pending |
| ESI | PARTIAL | app/statutory/esi.py + template (draft, four-eyes) | Same as PF |
| Professional tax | PARTIAL | app/statutory/pt.py; template for Maharashtra only | Other states absent |
| TDS | BLOCKED | TDS depends on the income-tax rule above | Blocked on approved income-tax rules |
| Gratuity | PARTIAL | Gratuity calculation + template (draft) — settlement.py /gratuity | Template pending validation; calculation 'unavailable' until approved |
| Bonus | PARTIAL | One-off payroll adjustments (bonus as earning) | No bonus plans or Payment of Bonus Act calculation |
| Full and final settlement | PARTIAL | /settlements full lifecycle (calculate, HR review, finance approval, statement); test_phase3_settlement.py | Tax exemptions/perquisites not calculated; not compliance-validated |
| Reimbursements | COMPLETE | Expense claims → reimburse (recorded); test_overtime_expenses.py | — |
| Compensation revisions | PARTIAL | New effective-dated salary configuration + arrears (/payroll/arrears) | No revision cycle, merit matrix, budgets or letters |
| Payroll integrations | PARTIAL | Payroll CSV export; signed outbound webhooks | No accounting/bank connectors, no GL journal |

### E. Recruitment (ATS)

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Job requisitions | COMPLETE | /recruitment/requisitions with approval actions, history, pipeline; test_recruitment.py | — |
| Job posting to job boards | MISSING | No job-board integration | — |
| Career portal | MISSING | No public careers page (only a 'salary_public' flag and a classification row mention it) | — |
| Candidate database | COMPLETE | /recruitment/candidates (dedupe/merge, documents, notes, retention) | — |
| Resume parsing | COMPLETE | integrations/resume_parser.py (deterministic, excerpts, scanned files); test_screening.py | Not AI; no OCR of scanned images |
| Candidate screening | PARTIAL | screening_service.match: evidence vs requisition skills | No ranking/scoring by design; feature recruitment.ai_resume_screening not implemented |
| Interview scheduling | PARTIAL | Interviews, reschedule, status, .ics file; test_hiring.py | No calendar availability sync or candidate self-scheduling |
| Interview feedback | COMPLETE | Scorecard feedback with revisions | — |
| Offer management | COMPLETE | Offers with approval actions, candidate response, handoff to preboarding | Offer letters are not generated |
| Candidate communication | PARTIAL | Preboarding portal invitation e-mail | No candidate e-mail templates or communication log |
| Recruitment analytics | PARTIAL | Enterprise dashboard recruitment section (stages, offers, hires) | No time-to-hire, source effectiveness or funnel conversion reports |
| ATS integrations | MISSING | Only the generic signed webhook (integrations/hub.py) | — |
| AI recruitment assistance | BLOCKED | AI drafts (JD, interview questions) with labelled template fallback — assistant_drafts.py | AI_PROVIDER=none |

### F. Onboarding & offboarding

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Preboarding | COMPLETE | /preboarding + candidate portal (session, tasks, uploads); test_preboarding.py | — |
| Digital onboarding | COMPLETE | Checklists, templates by conditions, /my-onboarding; test_checklists.py, test_templates.py | — |
| Document collection | COMPLETE | Preboarding/onboarding uploads (scanned) | — |
| E-signatures | BLOCKED | api/v1/esignature.py + provider interface; test_esignature.py | Only the 'simulated' provider is configured |
| Task assignment | COMPLETE | Checklist tasks with owners and due dates | — |
| Employee induction | PARTIAL | Onboarding tasks + policy acknowledgements + course assignment | No induction programme or sessions |
| Asset handover | COMPLETE | Asset assign/return + offboarding asset tasks (/assets/offboarding/{id}/tasks) | — |
| Exit interviews | PARTIAL | Exit surveys (survey_service, feature strength.exit_surveys) | No exit-interview scheduling or record |
| Clearance workflows | COMPLETE | /clearances by department with automatic checks (assets, loans, claims) | — |

### G. Performance & talent

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Performance reviews | COMPLETE | api/v1/performance.py cycles, self/manager reviews, acknowledge; test_performance.py | — |
| Goals and OKRs | COMPLETE | Goals with weights, key results, parent cascade (models/performance.py) | — |
| Continuous feedback | PARTIAL | Feedback requests tied to a review | No anytime feedback, no 1:1s |
| 360-degree reviews | PARTIAL | Peer feedback requests on a review | No reviewer rules/weightage; anonymity not verified |
| Competency management | PARTIAL | Skill requirements per designation | No competency library or competency ratings in reviews |
| Skill matrices | COMPLETE | /employees/{id}/skills, /skills-gap, designation requirements | — |
| Performance calibration | COMPLETE | /performance/cycles/{id}/calibration, /reviews/{id}/calibrate | — |
| PIP | COMPLETE | /performance/plans with actions | — |
| Career development (paths, IDP) | MISSING | No career paths or development plans | — |
| Succession planning | MISSING | None (keyword sweep) | — |
| Talent assessments (9-box, potential) | MISSING | None | — |
| Promotion workflows | PARTIAL | Designation change via org change/employee update + workflow events | No promotion process, budgets or letters |

### H. Learning & development

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| LMS | PARTIAL | Course catalogue + enrolments (learning_service) | No content hosting or player; courses link out |
| Course management | COMPLETE | /learning/courses (formats online/classroom/external/video) | — |
| Learning paths | MISSING | None | — |
| Learning assessments / quizzes | MISSING | None | — |
| Certifications | COMPLETE | Certificate number + expiry on completion; certificate upload | — |
| Training assignments | COMPLETE | HR/manager assignment, overdue reporting; test_learning_engagement.py | — |
| Skill-gap analysis | COMPLETE | /employees/{id}/skills-gap; completion raises skill levels | — |
| Learning analytics | COMPLETE | /learning/dashboard + enterprise dashboard learning section | — |
| AI tutor | MISSING | None | — |
| Video learning | PARTIAL | Course format 'video' with a URL | No video hosting or progress tracking |
| Offline / classroom learning | PARTIAL | Course format 'classroom'; progress recorded by HR | No session scheduling or attendance |

### I. Engagement & experience

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Employee self-service | COMPLETE | api/v1/me.py (profile, corrections, onboarding, preferences, push); test_self_service.py | — |
| Employee social feed | PARTIAL | Recognition wall only (experience.py recognition, moderation) | No general posts, groups or comments |
| Announcements | COMPLETE | notifications.announcements (audience by dept/location, publish, archive) | — |
| Polls | COMPLETE | experience.polls (anonymous or named; test_experience.py) | — |
| Praise and recognition | COMPLETE | recognition_service (categories, moderation, limits) | No points or rewards |
| Surveys | COMPLETE | api/v1/surveys.py (exit, pulse, engagement; min group size); test_surveys.py | — |
| Grievances | MISSING | None | — |
| Employee helpdesk (tickets) | MISSING | None (keyword sweep) | — |
| HR chatbot | BLOCKED | Assistant (policy RAG + tools with confirmation); api/v1/assistant.py; test_assistant*.py | No AI provider; labelled fallbacks only |
| Employee experience surveys (eNPS/engagement) | COMPLETE | engagement trend, department scores, action plans (engagement_service) | — |
| Mobile employee experience | PARTIAL | Responsive web + PWA (manifest, sw.js, offline page) + web push; E2E mobile 375 px | No native iOS/Android app; native UI quality needs manual review |

### J. Expense, travel & assets

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Expense claims | COMPLETE | api/v1/expenses.py claims, items, receipts, decision, reimburse; test_overtime_expenses.py | — |
| Expense policies | PARTIAL | Per-category max amount and receipt threshold | No grade/location policies or budgets |
| Travel requests | COMPLETE | api/v1/travel.py (submit, attachments); test_travel.py | — |
| Travel approvals | COMPLETE | review/approve/reject/complete | — |
| Travel booking integrations | MISSING | Nothing is booked (by design) | — |
| Corporate assets | COMPLETE | api/v1/assets.py register, categories, export; test_assets.py | — |
| Asset allocation | COMPLETE | /assets/{id}/assign, transfer | — |
| Asset return | COMPLETE | /assets/{id}/return | — |
| Asset maintenance | PARTIAL | Status 'in_maintenance' only | No schedules, vendors or costs |
| Inventory management | PARTIAL | Asset register + summary | No consumables/stock |

### K. Projects & time

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Project allocation | COMPLETE | /projects members, workload; test_projects.py | — |
| Task management | COMPLETE | /tasks with dependencies, comments, attachments | — |
| Project timesheets | PARTIAL | Time logs per task | No approval or billing |
| Resource planning | PARTIAL | Workload + approved-leave availability | No capacity planning |
| Billable hours | MISSING | None | — |
| Project cost analysis | MISSING | None (no rates or budgets) | — |
| Utilisation analytics | MISSING | None | — |

### L. Automation & workflow

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Approval workflows | COMPLETE | workflow_service (sequential/parallel approvals); test_workflows.py | — |
| Workflow builder | COMPLETE | /workflows editor, versions, templates | — |
| Conditional rules | COMPLETE | Conditions and branching; test_workflow_branching.py | — |
| Scheduled triggers | COMPLETE | schedule.weekly / schedule.monthly events (workflow_catalog.py) | — |
| SLA management | COMPLETE | /workflows/sla, Phase 17 bottlenecks | — |
| Escalations | COMPLETE | Escalation/expiry on approval steps; test_workflow_controls.py | — |
| Delegation | COMPLETE | Delegate decisions (Phase 14) | — |
| Notifications | COMPLETE | In-app centre, digests, web push, preferences; test_notification_center.py, test_push.py | SMTP/SMS live delivery blocked |
| Webhooks | COMPLETE | Signed outbound webhooks (X-CHCRM-Signature); test_webhooks.py | — |
| Integration automation | PARTIAL | Webhook + Slack adapters, inbound adapters, delivery log | Slack live blocked; no vendor connectors |

### M. Analytics & reporting

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Headcount reports | COMPLETE | analytics headcount trend + breakdown; test_analytics.py | — |
| Attrition analytics | COMPLETE | Phase 17 attrition section; test_phase17_analytics.py | — |
| Retention analytics | COMPLETE | Phase 17 cohort retention | — |
| Attendance analytics | COMPLETE | analytics attendance + overtime sections | — |
| Payroll analytics | COMPLETE | Enterprise dashboard payroll section; payroll summary library report | — |
| Performance analytics | COMPLETE | Enterprise dashboard performance section; calibration distribution | — |
| Workforce planning | COMPLETE | /headcount scenarios, positions, approvals, fills; test_headcount.py | — |
| Custom reports | COMPLETE | /report-builder (validated preview, sharing); test_report_builder.py | — |
| Scheduled reports | COMPLETE | Report-library schedules (idempotent runs); test_reports_phase11.py | — |
| Exportable dashboards | COMPLETE | Enterprise dashboard CSV; CSV/XLSX/PDF report exports | — |

### N. AI & intelligent HR

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| HR policy assistant | BLOCKED | Postgres FTS retrieval + citations (knowledge_service, assistant_service) | No provider; passages-only fallback |
| AI employee support (actions) | BLOCKED | Allow-listed tools with user confirmation (assistant_tools.py) | No provider |
| Resume matching | COMPLETE | Deterministic evidence match (screening_service.match) | Not AI; no ranking by design |
| Interview assistance | BLOCKED | AI interview-question drafts with template fallback | No provider |
| AI learning assistant | MISSING | None | — |
| AI workforce insights | BLOCKED | AI dashboard summary draft (assistant_drafts.py) | No provider; deterministic analytics exist separately |
| Natural-language analytics | MISSING | None | — |
| Predictive analytics | MISSING | None | — |
| AI workflow assistance | BLOCKED | AI ops classification/approval summaries (ai_operations_service.py) | No provider |
| AI governance and human approvals | COMPLETE | ai_governance_service (opt-in, quotas, versioned config, logs); test_ai_governance.py | — |

### O. SaaS & enterprise admin

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Multi-tenancy | COMPLETE | Postgres RLS (hrms_app NOBYPASSRLS) + tenant filters; test_rls.py, test_tenant_isolation.py | — |
| Tenant provisioning | COMPLETE | Self-registration + e-mail verification; test_registration.py | — |
| Tenant configuration | COMPLETE | Company profile/settings, branding, domains; test_company_profile.py, test_domains.py | — |
| Subscription plans | COMPLETE | Plans, add-ons, catalogue; test_plans.py, test_subscriptions.py | — |
| Feature entitlements | COMPLETE | billing/entitlements.py + overrides; test_entitlements.py | — |
| Usage metering | PARTIAL | billing/usage.py (Phase 17 measured storage/API, warnings) | Storage/API limits shown, not enforced |
| Billing | BLOCKED | Mock simulator + Razorpay test-mode code; test_razorpay*.py | Live test-mode verification never run (no keys/tunnel) |
| Platform administration | COMPLETE | Platform console (tenants, plans, flags, incidents, usage); test_platform.py | — |
| Role-based access | COMPLETE | 162-permission catalogue, custom roles; test_permissions.py, test_roles.py | — |
| Single sign-on | BLOCKED | OIDC + SAML implemented (integrations/oidc.py, saml.py); test_saml.py, test_sso_otp.py | No real IdP tested |
| Audit logs | COMPLETE | Hash-chained, sealed, exportable (Phase 15); test_phase15_operations.py | — |
| Data retention | COMPLETE | Retention jobs (verification, audit, recruitment) + legal-hold exception | — |
| Privacy management | COMPLETE | Phase 17 privacy requests, legal holds, classification, access history | — |
| API integrations | PARTIAL | REST /api/v1 + developer guide | No third-party API keys/OAuth clients or public API docs |
| Webhook management | COMPLETE | /integrations connections, delivery log, retries; test_integrations.py | — |
| Enterprise security | PARTIAL | RLS, encrypted sensitive fields, rate limits, safe_http, scans | No MFA, no SOC 2/ISO, no external pentest |

### P. Additional competitor capabilities

| Feature | Status | Repository evidence | Limitation |
|---|---|---|---|
| Multi-factor authentication | MISSING | None (mobile OTP sign-in is an alternative login, not MFA) | — |
| SCIM user provisioning | MISSING | None | — |
| Native mobile apps | MISSING | PWA only | — |
| HR letter generation | MISSING | Letter categories for uploads only (document_service.py) | — |
| Background verification | MISSING | None | — |
| Reward points and redemption | MISSING | None | — |
| Expense receipt OCR | MISSING | None | — |
| Mileage tracking | MISSING | None | — |
| Accounting / GL journal export | MISSING | None | — |
| Bank / salary disbursement file | MISSING | None (payments recorded only) | — |
| Compensation planning and benchmarking | MISSING | None | — |
| Data residency choice | BLOCKED | No production hosting exists | — |
| AI agent connectivity (MCP server) | MISSING | None | — |
| Multi-country payroll | MISSING | India-only statutory engines | — |
| Multi-language UI | MISSING | No i18n in frontend | — |
| 1:1 meetings | MISSING | None | — |

## 5. Competitor sources consulted

Official pages only, read 12–13 December 2026. The keys are the source references used in the competitor columns.


### Keka

| Key | URL |
|---|---|
| home | https://www.keka.com/ |
| hr | https://www.keka.com/hr-software |
| hris | https://www.keka.com/hris |
| pay | https://www.keka.com/payroll-software |
| payp | https://www.keka.com/payroll-processing |
| att | https://www.keka.com/attendance-management-system |
| gps | https://www.keka.com/gps-mobile-attendance |
| shift | https://www.keka.com/shift-management-software |
| wfm | https://www.keka.com/workforce-management-software |
| leave | https://www.keka.com/leave-management-system |
| exp | https://www.keka.com/expense-management-software |
| ts | https://www.keka.com/timesheet-software |
| pm | https://www.keka.com/project-management-software |
| hire | https://www.keka.com/hiring-software |
| scr | https://www.keka.com/screening-interviews |
| src | https://www.keka.com/talent-sourcing/ |
| onb | https://www.keka.com/employee-onboarding-software |
| perf | https://www.keka.com/performance-management-software |
| r360 | https://www.keka.com/360-degree-review-software |
| okr | https://www.keka.com/okr-software |
| lms | https://www.keka.com/learning-management-system |
| eng | https://www.keka.com/employee-engagement-software |
| rr | https://www.keka.com/rewards-and-recognition |
| skills | https://www.keka.com/skills-management-software |
| help | https://www.keka.com/helpdesk |
| ai | https://www.keka.com/keka-ai |
| wf | https://www.keka.com/workflow |
| trust | https://www.keka.com/trust |
| perm | https://www.keka.com/permissions |
| mkt | https://www.keka.com/marketplace |
| an | https://www.keka.com/hr-analytics-software |
| price | https://www.keka.com/pricing |
| ess | https://www.keka.com/employee-self-service |

### Darwinbox

| Key | URL |
|---|---|
| home | https://darwinbox.com/ |
| core | https://darwinbox.com/products/core-hr |
| wfm | https://darwinbox.com/products/workforce-management |
| pay | https://darwinbox.com/products/payroll |
| payin | https://darwinbox.com/products/payroll/payroll-for-india |
| comp | https://darwinbox.com/products/compensation-management |
| tm | https://darwinbox.com/solutions/use-cases/talent-management-suite |
| pa | https://darwinbox.com/products/people-analytics |
| vibex | https://darwinbox.com/products/vibex |
| ext | https://darwinbox.com/innovations/extensibility |
| cortex | https://darwinbox.com/cortex |
| sa | https://darwinbox.com/innovations/artificial-intelligence-in-hr/super-agent |
| rec | https://darwinbox.com/products/recruitment |
| airec | https://darwinbox.com/innovations/artificial-intelligence-in-hr/ai-in-recruitment |
| esa | https://darwinbox.com/innovations/artificial-intelligence-in-hr/employee-support-agent |
| skills | https://darwinbox.com/innovations/skills |
| perf | https://darwinbox.com/products/performance-management |
| hrsm | https://darwinbox.com/products/hr-service-management |
| te | https://darwinbox.com/products/travel-and-expense |

**Unavailable sources.** Keka: help.keka.com (403); /hr-management-software, /asset-management-software, /exit-management-software and /travel-management (404); /marketplace and /pricing were truncated. Darwinbox: /products, /products/workforce-planning, /products/onboarding, /products/learning-management, /products/lms, /products/employee-experience, /products/helpdesk, /products/mobile-app, /mobile and /products/expense-management (all 404). The interactive demo pages had no readable feature text. Darwinbox Cortex is described as early access. Capabilities documented only on these pages are therefore NOT FOUND or UNVERIFIED (contact the vendor or request a demo); they are not treated as absent.
