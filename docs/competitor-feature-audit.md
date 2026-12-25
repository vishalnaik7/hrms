# ConnectHiveCRM vs Keka vs Darwinbox — Feature Audit

**Audit date:** 13 December 2026 (repository state after Phase 17; competitor websites read on
the same day).
**Type:** read-only audit. No source code, schema, migration, permission or plan was changed.

## 1. How to read this document

* **ConnectHiveCRM status** is decided from the code, not from the phase reports. Each status
  was checked against at least one of: routes, service logic, models, permissions or tests
  (evidence in `feature-audit-evidence.md`).
* **COMPLETE** means the feature works end to end, behind authorisation and tenant isolation,
  with tests.
* The following never count as complete:
  * a table or screen on its own;
  * a mocked integration (e-signature simulator, payment simulator);
  * an AI feature that only returns a fallback.
* **Competitor status** is VERIFIED only when an official keka.com or darwinbox.com page fetched
  on 13 Dec 2026 states the capability. Otherwise it is NOT FOUND IN PUBLIC SOURCES, or
  UNVERIFIED when the relevant official page could not be read. NOT FOUND does **not** mean the
  competitor lacks the feature. It also does not show which pricing plan includes it.
* Competitor pages are marketing pages. Their claims are recorded as vendor claims and were not
  tested in the products.

## 2. Counting method

* The unique features evaluated are the items listed in categories A–O of the audit brief,
  minus duplicates. Six items appear in two categories and are counted once:
  * holiday calendars;
  * full and final settlement;
  * reimbursements;
  * recruitment analytics;
  * learning analytics;
  * AI recruitment.
  That leaves **167** features.
* Category **P** adds **16** capabilities that competitor pages state but the brief did not
  list (MFA, native apps, HR letters, and others).
* **Total: 183 unique features.** Each feature has exactly one status.
* Screens and APIs that serve the same feature are not counted twice.

## 3. Headline numbers

| Status | Categories A–O (167) | Incl. category P (183) |
|---|---:|---:|
| COMPLETE | 96 (57 %) | 96 (52 %) |
| PARTIAL | 37 | 37 |
| MISSING | 22 | 37 |
| BLOCKED (credentials, infrastructure or compliance sign-off) | 12 | 13 |
| UNVERIFIED | 0 | 0 |
| NOT APPLICABLE | 0 | 0 |

Where competitors were verified, among the 183 features:

* **Keka:** 144 VERIFIED, 39 NOT FOUND.
* **Darwinbox:** 129 VERIFIED, 47 NOT FOUND, 7 UNVERIFIED. Its LMS pages returned 404, so
  learning items could not be checked.
* **Gaps against both competitors.** Both competitors verify the feature, but ConnectHiveCRM
  has it as:
  * MISSING: 19;
  * PARTIAL: 22;
  * BLOCKED: 10.

**ConnectHiveCRM is not equivalent to Keka or Darwinbox.** It covers a broad core, but it has
real gaps in:
* statutory payroll compliance;
* workforce scheduling;
* talent management;
* helpdesk;
* the native mobile app;
* live AI;
* enterprise security (MFA, certifications).

## 4. Coverage by category

| Category | Features | Complete | Partial | Missing | Blocked |
|---|---:|---:|---:|---:|---:|
| A. Core HR | 12 | 11 | 1 | 0 | 0 |
| B. Attendance & workforce | 12 | 6 | 3 | 3 | 0 |
| C. Leave | 8 | 6 | 1 | 1 | 0 |
| D. Payroll & compensation | 16 | 6 | 8 | 0 | 2 |
| E. Recruitment (ATS) | 13 | 5 | 4 | 3 | 1 |
| F. Onboarding & offboarding | 9 | 6 | 2 | 0 | 1 |
| G. Performance & talent | 12 | 5 | 4 | 3 | 0 |
| H. Learning & development | 11 | 5 | 3 | 3 | 0 |
| I. Engagement & experience | 11 | 6 | 2 | 2 | 1 |
| J. Expense, travel & assets | 10 | 6 | 3 | 1 | 0 |
| K. Projects & time | 7 | 2 | 2 | 3 | 0 |
| L. Automation & workflow | 10 | 9 | 1 | 0 | 0 |
| M. Analytics & reporting | 10 | 10 | 0 | 0 | 0 |
| N. AI & intelligent HR | 10 | 2 | 0 | 3 | 5 |
| O. SaaS & enterprise admin | 16 | 11 | 3 | 0 | 2 |
| P. Additional competitor capabilities | 16 | 0 | 0 | 15 | 1 |

**Strongest areas:**
* core HR;
* workflow automation;
* analytics and reporting;
* SaaS administration (multi-tenancy with RLS, plans and entitlements, platform console,
  audit, privacy).

**Weakest areas:**
* AI: built, but blocked without a provider;
* payroll compliance: engines exist, but the rules are not validated;
* projects and time (no billing or utilisation);
* talent management (succession, 9-box, career paths);
* competitor-standard extras (MFA, native apps, letters, helpdesk, OCR).

## 5. Keka vs Darwinbox (from official public pages)

| Area | Keka | Darwinbox |
|---|---|---|
| Positioning on its site | HRMS, payroll and PSA (projects/timesheets) for growing companies; tiered plans (Foundation, Strength, Growth; Hire and PSA tiers) | Enterprise HCM; multi-country payroll; extensibility (Studio, Amplify) and an agentic AI layer (Super Agent, Cortex) |
| Payroll | India statutory: PF, ESI, PT, TDS, LWF, Form 16/130, gratuity, F&F, WPS files | India statutory reports (TDS, PF, NPS, Form 16/24Q); multi-country payroll engines; GL/JV integration |
| Time | Shifts, rotation, rosters, geofence, selfie with face match, biometric devices, timesheets | Scheduling, 15+ capture sources, biometric, overtime compliance rules, timesheets |
| Talent | OKRs, 360, calibration, 9-box, skills, career paths, succession, LMS with quizzes and videos | Goals (MBO/OKR), 360, calibration, 9-box, succession, skills ontology, IDP, merit planning |
| Experience | Social wall, polls, rewards with redemption, AI helpdesk | VibeX social network, recognition and rewards, HR service management with chatbot |
| Projects | Project costing, billable hours, utilisation (PSA) | Not found beyond timesheets |
| AI | Keka AI: Q&A with citations, copilot actions with confirmation, MCP server, payroll anomaly checks | Super Agent / Cortex agents for recruiting, onboarding, support and analytics; Cortex is "early access" |
| Security (as stated) | ISO 27001:2022, SOC 2 Type II, MFA, SSO, data residency options | ISO 27001/9001, SOC 1/2, GDPR/CCPA, SCIM/SSO connectors |

Detail: `keka-feature-analysis.md`, `darwinbox-feature-analysis.md`.

## 6. Where ConnectHiveCRM is already comparable or stronger (verified in code)

* **Tenant isolation.** Postgres RLS with a non-bypass app role, plus explicit filters, with
  tests. Competitors state isolation, but it cannot be compared from public pages.
* **Governance depth:**
  * hash-chained audit log;
  * legal holds that block retention and erasure;
  * privacy requests;
  * data classification;
  * reasons required on privileged platform actions.
* **Safety by design:**
  * AI actions need user confirmation;
  * statutory rules are four-eyes approved data, never hard-coded;
  * resume matching never ranks people.
* **Workflow engine:** branching, parallel approvals, SLA and escalation, delegation, versions
  with comparison, run insights.
* **Analytics:** documented definitions and small-group suppression, including attrition and
  retention.

## 7. Master feature matrix

Legend: ConnectHiveCRM uses COMPLETE / PARTIAL / MISSING / BLOCKED / UNVERIFIED / NOT
APPLICABLE. Competitors use VERIFIED / NOT FOUND IN PUBLIC SOURCES / UNVERIFIED, with the source
page linked.

| # | Category | Feature | ConnectHiveCRM | Keka | Darwinbox | Gap | Evidence |
|---|---|---|---|---|---|---|---|
| 1 | Core HR | Employee database | COMPLETE | VERIFIED ([src](https://www.keka.com/hr-software)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | api/v1/employees.py (12 routes); trigram search index; tests/test_employees.py, test_tenant_isolation.py |
| 2 | Core HR | Employee profiles | COMPLETE | VERIFIED ([src](https://www.keka.com/hris)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | employees + people.py (emergency contacts, masked bank with audited reveal); /employees/:id; test_employee_profiles.py, test_people.py |
| 3 | Core HR | Employee lifecycle | COMPLETE | VERIFIED ([src](https://www.keka.com/hris)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | preboarding → onboarding → status changes → offboarding/exit (checklists, preboarding, settlement routers); test_preboarding.py, test_checklists.py, test_phase3_settlement.py |
| 4 | Core HR | Organisation structure | COMPLETE | VERIFIED ([src](https://www.keka.com/)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | api/v1/org.py departments (parent, cycle check), locations, teams, /org/chart; test_org_structure.py |
| 5 | Core HR | Department management | COMPLETE | VERIFIED ([src](https://www.keka.com/permissions)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | /org/departments CRUD + archive; /admin/departments |
| 6 | Core HR | Designations and job levels | COMPLETE | VERIFIED ([src](https://www.keka.com/skills-management-software)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | /org/designations (level); skill requirements per designation — *Limitation:* No job architecture/grade bands with pay ranges |
| 7 | Core HR | Reporting hierarchy | COMPLETE | VERIFIED ([src](https://www.keka.com/hr-software)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | employees.manager_id; manager_chain_contains cycle prevention; org chart |
| 8 | Core HR | Cost centres | COMPLETE | VERIFIED ([src](https://www.keka.com/payroll-processing)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | Phase 17: models/governance.CostCenter, /org/cost-centers, department mapping; test_phase17_org.py — *Limitation:* Not yet used in payroll journals (no GL export) |
| 9 | Core HR | Employee transfers | COMPLETE | VERIFIED ([src](https://www.keka.com/workflow)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | Phase 17: /org/changes (dated, bulk, worker-applied, cancel, history); test_phase17_org.py |
| 10 | Core HR | Employee documents | COMPLETE | VERIFIED ([src](https://www.keka.com/hr-software)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | api/v1/documents.py, scanned uploads (ClamAV), categories, expiry reminders; test_documents.py, test_scanning.py |
| 11 | Core HR | Employee history | COMPLETE | VERIFIED ([src](https://www.keka.com/hris)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | /org/employees/{id}/assignments, /employees/{id}/activity, /me/timeline; test_timeline.py |
| 12 | Core HR | Bulk employee operations | PARTIAL | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Partial vs no competitor verified | CSV import (/company/imports), bulk org changes (Phase 17), bulk application moves — *Limitation:* No bulk field update, bulk letters or bulk status change UI |
| 13 | Attendance & workforce | Attendance tracking | COMPLETE | VERIFIED ([src](https://www.keka.com/attendance-management-system)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | None | api/v1/attendance.py (41 routes): clock-in/out, daily summaries, finalisation job; test_attendance.py, test_time_concurrency.py |
| 14 | Attendance & workforce | Shift management | COMPLETE | VERIFIED ([src](https://www.keka.com/shift-management-software)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | None | /shifts templates + employee/team assignments (schedule_service) |
| 15 | Attendance & workforce | Roster planning | MISSING | VERIFIED ([src](https://www.keka.com/shift-management-software)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | Missing (Keka & Darwinbox) | No roster board, open-shift fill or swap requests |
| 16 | Attendance & workforce | Shift rotation | MISSING | VERIFIED ([src](https://www.keka.com/shift-management-software)) | NOT FOUND IN PUBLIC SOURCES | Missing (Keka) | No rotation patterns (keyword sweep: none) |
| 17 | Attendance & workforce | Geofencing | COMPLETE | VERIFIED ([src](https://www.keka.com/gps-mobile-attendance)) | NOT FOUND IN PUBLIC SOURCES | None | api/v1/verification.py geofences + location check; feature attendance.geofencing; test_verification.py — *Limitation:* Check at punch only; no continuous tracking |
| 18 | Attendance & workforce | Selfie attendance | PARTIAL | VERIFIED ([src](https://www.keka.com/gps-mobile-attendance)) | NOT FOUND IN PUBLIC SOURCES | Partial vs Keka | Selfie capture, review queue, consent and retention (verification_service) — *Limitation:* Deliberately no face matching (models/verification.py docstring) |
| 19 | Attendance & workforce | Biometric device integration | MISSING | VERIFIED ([src](https://www.keka.com/attendance-management-system)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | Missing (Keka & Darwinbox) | No device connector (keyword sweep) |
| 20 | Attendance & workforce | Attendance regularisation | COMPLETE | VERIFIED ([src](https://www.keka.com/attendance-management-system)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | None | /attendance/corrections with review, cancel, history |
| 21 | Attendance & workforce | Overtime | COMPLETE | VERIFIED ([src](https://www.keka.com/attendance-management-system)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | None | /overtime eligibility, claims, approval, supersede; payroll link; test_overtime_expenses.py |
| 22 | Attendance & workforce | Timesheets | PARTIAL | VERIFIED ([src](https://www.keka.com/timesheet-software)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | Partial vs Keka & Darwinbox | Per-task time logs in projects (/tasks/{id}/time) — *Limitation:* No timesheet submission/approval, no payroll feed |
| 23 | Attendance & workforce | Holiday calendars | COMPLETE | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | None | /calendars + holidays, location/employee assignment, ICS feed |
| 24 | Attendance & workforce | Workforce scheduling | PARTIAL | VERIFIED ([src](https://www.keka.com/shift-management-software)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | Partial vs Keka & Darwinbox | Per-day schedule resolution (calendar → shift → policy default) — *Limitation:* No demand-based or rule-based auto-scheduling |
| 25 | Leave | Leave policies | COMPLETE | VERIFIED ([src](https://www.keka.com/leave-management-system)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | None | /leave/types + policies (half-day, sandwich rule, negative balance); test_leave.py |
| 26 | Leave | Leave balances | COMPLETE | VERIFIED ([src](https://www.keka.com/workforce-management-software)) | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/employee-support-agent)) | None | Ledger-based balances (/leave/balances, /leave/ledger, adjust) |
| 27 | Leave | Accrual rules | PARTIAL | VERIFIED ([src](https://www.keka.com/workforce-management-software)) | NOT FOUND IN PUBLIC SOURCES | Partial vs Keka | accrual_frequency annual/monthly + worker job — *Limitation:* Leave year fixed to Jan–Dec; no tenure-based or pro-rata rules found |
| 28 | Leave | Leave approval workflows | COMPLETE | VERIFIED ([src](https://www.keka.com/leave-management-system)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | /leave/requests/{id}/decision + workflow engine events; history |
| 29 | Leave | Compensatory off | MISSING | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Missing (no competitor verified) | No comp-off model or rule (keyword sweep) |
| 30 | Leave | Leave encashment | COMPLETE | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | None | /leave/encashment (approve, reverse) — Phase 3; test_phase3_engines.py — *Limitation:* Company policy, not a statutory claim |
| 31 | Leave | Leave carry-forward | COMPLETE | VERIFIED ([src](https://www.keka.com/workforce-management-software)) | NOT FOUND IN PUBLIC SOURCES | None | carry_forward_max + expiry months, ledger rows |
| 32 | Leave | Team leave calendar | COMPLETE | VERIFIED ([src](https://www.keka.com/attendance-management-system)) | NOT FOUND IN PUBLIC SOURCES | None | /leave/calendar; ICS calendar feed shows 'on leave' only |
| 33 | Payroll & compensation | Payroll processing | COMPLETE | VERIFIED ([src](https://www.keka.com/payroll-software)) | VERIFIED ([src](https://darwinbox.com/products/payroll)) | None | api/v1/payroll.py: periods, runs, calculate, submit, approve, payments recorded; test_payroll.py — *Limitation:* Payments are recorded, never sent |
| 34 | Payroll & compensation | Salary structures | COMPLETE | VERIFIED ([src](https://www.keka.com/payroll-processing)) | VERIFIED ([src](https://darwinbox.com/products/payroll/payroll-for-india)) | None | Effective-dated salary configurations per employee |
| 35 | Payroll & compensation | Salary components | COMPLETE | VERIFIED ([src](https://www.keka.com/payroll-processing)) | VERIFIED ([src](https://darwinbox.com/products/payroll/payroll-for-india)) | None | /payroll/components |
| 36 | Payroll & compensation | Payroll approval | COMPLETE | VERIFIED ([src](https://www.keka.com/payroll-processing)) | VERIFIED ([src](https://darwinbox.com/products/payroll/payroll-for-india)) | None | submit → approve (different person), history |
| 37 | Payroll & compensation | Payslips | COMPLETE | VERIFIED ([src](https://www.keka.com/hris)) | VERIFIED ([src](https://darwinbox.com/products/payroll)) | None | /payslips + PDF (payslip_pdf.py) |
| 38 | Payroll & compensation | Income-tax calculation | BLOCKED | VERIFIED ([src](https://www.keka.com/payroll-software)) | VERIFIED ([src](https://darwinbox.com/products/payroll/payroll-for-india)) | Blocked (Keka & Darwinbox) | Engine app/statutory/income_tax.py + projections exist — *Limitation:* No income-tax rule shipped (official sources unreachable); needs compliance sign-off |
| 39 | Payroll & compensation | Provident Fund (PF) | PARTIAL | VERIFIED ([src](https://www.keka.com/payroll-software)) | VERIFIED ([src](https://darwinbox.com/products/payroll/payroll-for-india)) | Partial vs Keka & Darwinbox | app/statutory/pf.py + official-source templates imported as drafts, four-eyes approval — *Limitation:* Facts marked 'unconfirmed'; ECR/challan formats not validated; compliance sign-off pending |
| 40 | Payroll & compensation | ESI | PARTIAL | VERIFIED ([src](https://www.keka.com/payroll-software)) | VERIFIED ([src](https://darwinbox.com/products/payroll/payroll-for-india)) | Partial vs Keka & Darwinbox | app/statutory/esi.py + template (draft, four-eyes) — *Limitation:* Same as PF |
| 41 | Payroll & compensation | Professional tax | PARTIAL | VERIFIED ([src](https://www.keka.com/payroll-software)) | VERIFIED ([src](https://darwinbox.com/products/payroll/payroll-for-india)) | Partial vs Keka & Darwinbox | app/statutory/pt.py; template for Maharashtra only — *Limitation:* Other states absent |
| 42 | Payroll & compensation | TDS | BLOCKED | VERIFIED ([src](https://www.keka.com/payroll-software)) | VERIFIED ([src](https://darwinbox.com/products/payroll/payroll-for-india)) | Blocked (Keka & Darwinbox) | TDS depends on the income-tax rule above — *Limitation:* Blocked on approved income-tax rules |
| 43 | Payroll & compensation | Gratuity | PARTIAL | VERIFIED ([src](https://www.keka.com/payroll-processing)) | NOT FOUND IN PUBLIC SOURCES | Partial vs Keka | Gratuity calculation + template (draft) — settlement.py /gratuity — *Limitation:* Template pending validation; calculation 'unavailable' until approved |
| 44 | Payroll & compensation | Bonus | PARTIAL | VERIFIED ([src](https://www.keka.com/payroll-software)) | VERIFIED ([src](https://darwinbox.com/products/compensation-management)) | Partial vs Keka & Darwinbox | One-off payroll adjustments (bonus as earning) — *Limitation:* No bonus plans or Payment of Bonus Act calculation |
| 45 | Payroll & compensation | Full and final settlement | PARTIAL | VERIFIED ([src](https://www.keka.com/payroll-processing)) | NOT FOUND IN PUBLIC SOURCES | Partial vs Keka | /settlements full lifecycle (calculate, HR review, finance approval, statement); test_phase3_settlement.py — *Limitation:* Tax exemptions/perquisites not calculated; not compliance-validated |
| 46 | Payroll & compensation | Reimbursements | COMPLETE | VERIFIED ([src](https://www.keka.com/payroll-processing)) | VERIFIED ([src](https://darwinbox.com/products/payroll)) | None | Expense claims → reimburse (recorded); test_overtime_expenses.py |
| 47 | Payroll & compensation | Compensation revisions | PARTIAL | VERIFIED ([src](https://www.keka.com/payroll-processing)) | VERIFIED ([src](https://darwinbox.com/products/compensation-management)) | Partial vs Keka & Darwinbox | New effective-dated salary configuration + arrears (/payroll/arrears) — *Limitation:* No revision cycle, merit matrix, budgets or letters |
| 48 | Payroll & compensation | Payroll integrations | PARTIAL | VERIFIED ([src](https://www.keka.com/payroll-processing)) | VERIFIED ([src](https://darwinbox.com/products/payroll/payroll-for-india)) | Partial vs Keka & Darwinbox | Payroll CSV export; signed outbound webhooks — *Limitation:* No accounting/bank connectors, no GL journal |
| 49 | Recruitment (ATS) | Job requisitions | COMPLETE | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | None | /recruitment/requisitions with approval actions, history, pipeline; test_recruitment.py |
| 50 | Recruitment (ATS) | Job posting to job boards | MISSING | VERIFIED ([src](https://www.keka.com/talent-sourcing/)) | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | Missing (Keka & Darwinbox) | No job-board integration |
| 51 | Recruitment (ATS) | Career portal | MISSING | VERIFIED ([src](https://www.keka.com/talent-sourcing/)) | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | Missing (Keka & Darwinbox) | No public careers page (only a 'salary_public' flag and a classification row mention it) |
| 52 | Recruitment (ATS) | Candidate database | COMPLETE | VERIFIED ([src](https://www.keka.com/talent-sourcing/)) | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | None | /recruitment/candidates (dedupe/merge, documents, notes, retention) |
| 53 | Recruitment (ATS) | Resume parsing | COMPLETE | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | None | integrations/resume_parser.py (deterministic, excerpts, scanned files); test_screening.py — *Limitation:* Not AI; no OCR of scanned images |
| 54 | Recruitment (ATS) | Candidate screening | PARTIAL | VERIFIED ([src](https://www.keka.com/screening-interviews)) | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | Partial vs Keka & Darwinbox | screening_service.match: evidence vs requisition skills — *Limitation:* No ranking/scoring by design; feature recruitment.ai_resume_screening not implemented |
| 55 | Recruitment (ATS) | Interview scheduling | PARTIAL | VERIFIED ([src](https://www.keka.com/screening-interviews)) | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/ai-in-recruitment)) | Partial vs Keka & Darwinbox | Interviews, reschedule, status, .ics file; test_hiring.py — *Limitation:* No calendar availability sync or candidate self-scheduling |
| 56 | Recruitment (ATS) | Interview feedback | COMPLETE | VERIFIED ([src](https://www.keka.com/screening-interviews)) | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/super-agent)) | None | Scorecard feedback with revisions |
| 57 | Recruitment (ATS) | Offer management | COMPLETE | VERIFIED ([src](https://www.keka.com/employee-onboarding-software)) | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | None | Offers with approval actions, candidate response, handoff to preboarding — *Limitation:* Offer letters are not generated |
| 58 | Recruitment (ATS) | Candidate communication | PARTIAL | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | Partial vs Darwinbox | Preboarding portal invitation e-mail — *Limitation:* No candidate e-mail templates or communication log |
| 59 | Recruitment (ATS) | Recruitment analytics | PARTIAL | VERIFIED ([src](https://www.keka.com/hiring-software)) | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | Partial vs Keka & Darwinbox | Enterprise dashboard recruitment section (stages, offers, hires) — *Limitation:* No time-to-hire, source effectiveness or funnel conversion reports |
| 60 | Recruitment (ATS) | ATS integrations | MISSING | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Missing (no competitor verified) | Only the generic signed webhook (integrations/hub.py) |
| 61 | Recruitment (ATS) | AI recruitment assistance | BLOCKED | VERIFIED ([src](https://www.keka.com/screening-interviews)) | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/ai-in-recruitment)) | Blocked (Keka & Darwinbox) | AI drafts (JD, interview questions) with labelled template fallback — assistant_drafts.py — *Limitation:* AI_PROVIDER=none |
| 62 | Onboarding & offboarding | Preboarding | COMPLETE | VERIFIED ([src](https://www.keka.com/employee-onboarding-software)) | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | None | /preboarding + candidate portal (session, tasks, uploads); test_preboarding.py |
| 63 | Onboarding & offboarding | Digital onboarding | COMPLETE | VERIFIED ([src](https://www.keka.com/employee-onboarding-software)) | VERIFIED ([src](https://darwinbox.com/)) | None | Checklists, templates by conditions, /my-onboarding; test_checklists.py, test_templates.py |
| 64 | Onboarding & offboarding | Document collection | COMPLETE | VERIFIED ([src](https://www.keka.com/employee-onboarding-software)) | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | None | Preboarding/onboarding uploads (scanned) |
| 65 | Onboarding & offboarding | E-signatures | BLOCKED | VERIFIED ([src](https://www.keka.com/employee-onboarding-software)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | Blocked (Keka & Darwinbox) | api/v1/esignature.py + provider interface; test_esignature.py — *Limitation:* Only the 'simulated' provider is configured |
| 66 | Onboarding & offboarding | Task assignment | COMPLETE | VERIFIED ([src](https://www.keka.com/hr-software)) | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/super-agent)) | None | Checklist tasks with owners and due dates |
| 67 | Onboarding & offboarding | Employee induction | PARTIAL | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Partial vs no competitor verified | Onboarding tasks + policy acknowledgements + course assignment — *Limitation:* No induction programme or sessions |
| 68 | Onboarding & offboarding | Asset handover | COMPLETE | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | None | Asset assign/return + offboarding asset tasks (/assets/offboarding/{id}/tasks) |
| 69 | Onboarding & offboarding | Exit interviews | PARTIAL | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Partial vs no competitor verified | Exit surveys (survey_service, feature strength.exit_surveys) — *Limitation:* No exit-interview scheduling or record |
| 70 | Onboarding & offboarding | Clearance workflows | COMPLETE | VERIFIED ([src](https://www.keka.com/hr-software)) | NOT FOUND IN PUBLIC SOURCES | None | /clearances by department with automatic checks (assets, loans, claims) |
| 71 | Performance & talent | Performance reviews | COMPLETE | VERIFIED ([src](https://www.keka.com/performance-management-software)) | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | None | api/v1/performance.py cycles, self/manager reviews, acknowledge; test_performance.py |
| 72 | Performance & talent | Goals and OKRs | COMPLETE | VERIFIED ([src](https://www.keka.com/okr-software)) | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | None | Goals with weights, key results, parent cascade (models/performance.py) |
| 73 | Performance & talent | Continuous feedback | PARTIAL | VERIFIED ([src](https://www.keka.com/performance-management-software)) | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | Partial vs Keka & Darwinbox | Feedback requests tied to a review — *Limitation:* No anytime feedback, no 1:1s |
| 74 | Performance & talent | 360-degree reviews | PARTIAL | VERIFIED ([src](https://www.keka.com/360-degree-review-software)) | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | Partial vs Keka & Darwinbox | Peer feedback requests on a review — *Limitation:* No reviewer rules/weightage; anonymity not verified |
| 75 | Performance & talent | Competency management | PARTIAL | VERIFIED ([src](https://www.keka.com/360-degree-review-software)) | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | Partial vs Keka & Darwinbox | Skill requirements per designation — *Limitation:* No competency library or competency ratings in reviews |
| 76 | Performance & talent | Skill matrices | COMPLETE | VERIFIED ([src](https://www.keka.com/skills-management-software)) | VERIFIED ([src](https://darwinbox.com/innovations/skills)) | None | /employees/{id}/skills, /skills-gap, designation requirements |
| 77 | Performance & talent | Performance calibration | COMPLETE | VERIFIED ([src](https://www.keka.com/performance-management-software)) | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | None | /performance/cycles/{id}/calibration, /reviews/{id}/calibrate |
| 78 | Performance & talent | PIP | COMPLETE | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | None | /performance/plans with actions |
| 79 | Performance & talent | Career development (paths, IDP) | MISSING | VERIFIED ([src](https://www.keka.com/skills-management-software)) | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | Missing (Keka & Darwinbox) | No career paths or development plans |
| 80 | Performance & talent | Succession planning | MISSING | VERIFIED ([src](https://www.keka.com/skills-management-software)) | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | Missing (Keka & Darwinbox) | None (keyword sweep) |
| 81 | Performance & talent | Talent assessments (9-box, potential) | MISSING | VERIFIED ([src](https://www.keka.com/performance-management-software)) | VERIFIED ([src](https://darwinbox.com/products/performance-management)) | Missing (Keka & Darwinbox) | None |
| 82 | Performance & talent | Promotion workflows | PARTIAL | VERIFIED ([src](https://www.keka.com/workflow)) | VERIFIED ([src](https://darwinbox.com/products/compensation-management)) | Partial vs Keka & Darwinbox | Designation change via org change/employee update + workflow events — *Limitation:* No promotion process, budgets or letters |
| 83 | Learning & development | LMS | PARTIAL | VERIFIED ([src](https://www.keka.com/learning-management-system)) | UNVERIFIED | Partial vs Keka | Course catalogue + enrolments (learning_service) — *Limitation:* No content hosting or player; courses link out |
| 84 | Learning & development | Course management | COMPLETE | VERIFIED ([src](https://www.keka.com/learning-management-system)) | UNVERIFIED | None | /learning/courses (formats online/classroom/external/video) |
| 85 | Learning & development | Learning paths | MISSING | VERIFIED ([src](https://www.keka.com/learning-management-system)) | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | Missing (Keka & Darwinbox) | None |
| 86 | Learning & development | Learning assessments / quizzes | MISSING | VERIFIED ([src](https://www.keka.com/learning-management-system)) | UNVERIFIED | Missing (Keka) | None |
| 87 | Learning & development | Certifications | COMPLETE | NOT FOUND IN PUBLIC SOURCES | UNVERIFIED | None | Certificate number + expiry on completion; certificate upload |
| 88 | Learning & development | Training assignments | COMPLETE | VERIFIED ([src](https://www.keka.com/learning-management-system)) | UNVERIFIED | None | HR/manager assignment, overdue reporting; test_learning_engagement.py |
| 89 | Learning & development | Skill-gap analysis | COMPLETE | VERIFIED ([src](https://www.keka.com/skills-management-software)) | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | None | /employees/{id}/skills-gap; completion raises skill levels |
| 90 | Learning & development | Learning analytics | COMPLETE | VERIFIED ([src](https://www.keka.com/learning-management-system)) | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | None | /learning/dashboard + enterprise dashboard learning section |
| 91 | Learning & development | AI tutor | MISSING | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Missing (no competitor verified) | None |
| 92 | Learning & development | Video learning | PARTIAL | VERIFIED ([src](https://www.keka.com/learning-management-system)) | UNVERIFIED | Partial vs Keka | Course format 'video' with a URL — *Limitation:* No video hosting or progress tracking |
| 93 | Learning & development | Offline / classroom learning | PARTIAL | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Partial vs no competitor verified | Course format 'classroom'; progress recorded by HR — *Limitation:* No session scheduling or attendance |
| 94 | Engagement & experience | Employee self-service | COMPLETE | VERIFIED ([src](https://www.keka.com/hris)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | api/v1/me.py (profile, corrections, onboarding, preferences, push); test_self_service.py |
| 95 | Engagement & experience | Employee social feed | PARTIAL | VERIFIED ([src](https://www.keka.com/rewards-and-recognition)) | VERIFIED ([src](https://darwinbox.com/products/vibex)) | Partial vs Keka & Darwinbox | Recognition wall only (experience.py recognition, moderation) — *Limitation:* No general posts, groups or comments |
| 96 | Engagement & experience | Announcements | COMPLETE | VERIFIED ([src](https://www.keka.com/pricing)) | VERIFIED ([src](https://darwinbox.com/products/vibex)) | None | notifications.announcements (audience by dept/location, publish, archive) |
| 97 | Engagement & experience | Polls | COMPLETE | VERIFIED ([src](https://www.keka.com/pricing)) | VERIFIED ([src](https://darwinbox.com/products/vibex)) | None | experience.polls (anonymous or named; test_experience.py) |
| 98 | Engagement & experience | Praise and recognition | COMPLETE | VERIFIED ([src](https://www.keka.com/rewards-and-recognition)) | VERIFIED ([src](https://darwinbox.com/products/vibex)) | None | recognition_service (categories, moderation, limits) — *Limitation:* No points or rewards |
| 99 | Engagement & experience | Surveys | COMPLETE | VERIFIED ([src](https://www.keka.com/pricing)) | VERIFIED ([src](https://darwinbox.com/products/vibex)) | None | api/v1/surveys.py (exit, pulse, engagement; min group size); test_surveys.py |
| 100 | Engagement & experience | Grievances | MISSING | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Missing (no competitor verified) | None |
| 101 | Engagement & experience | Employee helpdesk (tickets) | MISSING | VERIFIED ([src](https://www.keka.com/helpdesk)) | VERIFIED ([src](https://darwinbox.com/products/hr-service-management)) | Missing (Keka & Darwinbox) | None (keyword sweep) |
| 102 | Engagement & experience | HR chatbot | BLOCKED | VERIFIED ([src](https://www.keka.com/keka-ai)) | VERIFIED ([src](https://darwinbox.com/products/hr-service-management)) | Blocked (Keka & Darwinbox) | Assistant (policy RAG + tools with confirmation); api/v1/assistant.py; test_assistant*.py — *Limitation:* No AI provider; labelled fallbacks only |
| 103 | Engagement & experience | Employee experience surveys (eNPS/engagement) | COMPLETE | VERIFIED ([src](https://www.keka.com/hr-analytics-software)) | UNVERIFIED | None | engagement trend, department scores, action plans (engagement_service) |
| 104 | Engagement & experience | Mobile employee experience | PARTIAL | VERIFIED ([src](https://www.keka.com/pricing)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | Partial vs Keka & Darwinbox | Responsive web + PWA (manifest, sw.js, offline page) + web push; E2E mobile 375 px — *Limitation:* No native iOS/Android app; native UI quality needs manual review |
| 105 | Expense, travel & assets | Expense claims | COMPLETE | VERIFIED ([src](https://www.keka.com/expense-management-software)) | VERIFIED ([src](https://darwinbox.com/products/travel-and-expense)) | None | api/v1/expenses.py claims, items, receipts, decision, reimburse; test_overtime_expenses.py |
| 106 | Expense, travel & assets | Expense policies | PARTIAL | VERIFIED ([src](https://www.keka.com/expense-management-software)) | VERIFIED ([src](https://darwinbox.com/products/travel-and-expense)) | Partial vs Keka & Darwinbox | Per-category max amount and receipt threshold — *Limitation:* No grade/location policies or budgets |
| 107 | Expense, travel & assets | Travel requests | COMPLETE | VERIFIED ([src](https://www.keka.com/pricing)) | VERIFIED ([src](https://darwinbox.com/products/travel-and-expense)) | None | api/v1/travel.py (submit, attachments); test_travel.py |
| 108 | Expense, travel & assets | Travel approvals | COMPLETE | VERIFIED ([src](https://www.keka.com/pricing)) | VERIFIED ([src](https://darwinbox.com/products/travel-and-expense)) | None | review/approve/reject/complete |
| 109 | Expense, travel & assets | Travel booking integrations | MISSING | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/products/travel-and-expense)) | Missing (Darwinbox) | Nothing is booked (by design) |
| 110 | Expense, travel & assets | Corporate assets | COMPLETE | VERIFIED ([src](https://www.keka.com/pricing)) | NOT FOUND IN PUBLIC SOURCES | None | api/v1/assets.py register, categories, export; test_assets.py |
| 111 | Expense, travel & assets | Asset allocation | COMPLETE | VERIFIED ([src](https://www.keka.com/pricing)) | NOT FOUND IN PUBLIC SOURCES | None | /assets/{id}/assign, transfer |
| 112 | Expense, travel & assets | Asset return | COMPLETE | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | None | /assets/{id}/return |
| 113 | Expense, travel & assets | Asset maintenance | PARTIAL | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Partial vs no competitor verified | Status 'in_maintenance' only — *Limitation:* No schedules, vendors or costs |
| 114 | Expense, travel & assets | Inventory management | PARTIAL | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Partial vs no competitor verified | Asset register + summary — *Limitation:* No consumables/stock |
| 115 | Projects & time | Project allocation | COMPLETE | VERIFIED ([src](https://www.keka.com/project-management-software)) | NOT FOUND IN PUBLIC SOURCES | None | /projects members, workload; test_projects.py |
| 116 | Projects & time | Task management | COMPLETE | VERIFIED ([src](https://www.keka.com/project-management-software)) | NOT FOUND IN PUBLIC SOURCES | None | /tasks with dependencies, comments, attachments |
| 117 | Projects & time | Project timesheets | PARTIAL | VERIFIED ([src](https://www.keka.com/timesheet-software)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | Partial vs Keka & Darwinbox | Time logs per task — *Limitation:* No approval or billing |
| 118 | Projects & time | Resource planning | PARTIAL | VERIFIED ([src](https://www.keka.com/project-management-software)) | NOT FOUND IN PUBLIC SOURCES | Partial vs Keka | Workload + approved-leave availability — *Limitation:* No capacity planning |
| 119 | Projects & time | Billable hours | MISSING | VERIFIED ([src](https://www.keka.com/timesheet-software)) | NOT FOUND IN PUBLIC SOURCES | Missing (Keka) | None |
| 120 | Projects & time | Project cost analysis | MISSING | VERIFIED ([src](https://www.keka.com/project-management-software)) | NOT FOUND IN PUBLIC SOURCES | Missing (Keka) | None (no rates or budgets) |
| 121 | Projects & time | Utilisation analytics | MISSING | VERIFIED ([src](https://www.keka.com/timesheet-software)) | NOT FOUND IN PUBLIC SOURCES | Missing (Keka) | None |
| 122 | Automation & workflow | Approval workflows | COMPLETE | VERIFIED ([src](https://www.keka.com/workflow)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | workflow_service (sequential/parallel approvals); test_workflows.py |
| 123 | Automation & workflow | Workflow builder | COMPLETE | VERIFIED ([src](https://www.keka.com/workflow)) | VERIFIED ([src](https://darwinbox.com/innovations/extensibility)) | None | /workflows editor, versions, templates |
| 124 | Automation & workflow | Conditional rules | COMPLETE | VERIFIED ([src](https://www.keka.com/workflow)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | Conditions and branching; test_workflow_branching.py |
| 125 | Automation & workflow | Scheduled triggers | COMPLETE | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | None | schedule.weekly / schedule.monthly events (workflow_catalog.py) |
| 126 | Automation & workflow | SLA management | COMPLETE | VERIFIED ([src](https://www.keka.com/workflow)) | VERIFIED ([src](https://darwinbox.com/products/travel-and-expense)) | None | /workflows/sla, Phase 17 bottlenecks |
| 127 | Automation & workflow | Escalations | COMPLETE | VERIFIED ([src](https://www.keka.com/workflow)) | VERIFIED ([src](https://darwinbox.com/products/travel-and-expense)) | None | Escalation/expiry on approval steps; test_workflow_controls.py |
| 128 | Automation & workflow | Delegation | COMPLETE | VERIFIED ([src](https://www.keka.com/workflow)) | NOT FOUND IN PUBLIC SOURCES | None | Delegate decisions (Phase 14) |
| 129 | Automation & workflow | Notifications | COMPLETE | VERIFIED ([src](https://www.keka.com/pricing)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | In-app centre, digests, web push, preferences; test_notification_center.py, test_push.py — *Limitation:* SMTP/SMS live delivery blocked |
| 130 | Automation & workflow | Webhooks | COMPLETE | VERIFIED ([src](https://www.keka.com/trust)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | Signed outbound webhooks (X-CHCRM-Signature); test_webhooks.py |
| 131 | Automation & workflow | Integration automation | PARTIAL | VERIFIED ([src](https://www.keka.com/marketplace)) | VERIFIED ([src](https://darwinbox.com/innovations/extensibility)) | Partial vs Keka & Darwinbox | Webhook + Slack adapters, inbound adapters, delivery log — *Limitation:* Slack live blocked; no vendor connectors |
| 132 | Analytics & reporting | Headcount reports | COMPLETE | VERIFIED ([src](https://www.keka.com/hr-analytics-software)) | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/super-agent)) | None | analytics headcount trend + breakdown; test_analytics.py |
| 133 | Analytics & reporting | Attrition analytics | COMPLETE | VERIFIED ([src](https://www.keka.com/hr-analytics-software)) | VERIFIED ([src](https://darwinbox.com/products/people-analytics)) | None | Phase 17 attrition section; test_phase17_analytics.py |
| 134 | Analytics & reporting | Retention analytics | COMPLETE | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | None | Phase 17 cohort retention |
| 135 | Analytics & reporting | Attendance analytics | COMPLETE | VERIFIED ([src](https://www.keka.com/hr-analytics-software)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | None | analytics attendance + overtime sections |
| 136 | Analytics & reporting | Payroll analytics | COMPLETE | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/products/payroll)) | None | Enterprise dashboard payroll section; payroll summary library report |
| 137 | Analytics & reporting | Performance analytics | COMPLETE | VERIFIED ([src](https://www.keka.com/okr-software)) | VERIFIED ([src](https://darwinbox.com/products/performance-management)) | None | Enterprise dashboard performance section; calibration distribution |
| 138 | Analytics & reporting | Workforce planning | COMPLETE | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | None | /headcount scenarios, positions, approvals, fills; test_headcount.py |
| 139 | Analytics & reporting | Custom reports | COMPLETE | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/products/people-analytics)) | None | /report-builder (validated preview, sharing); test_report_builder.py |
| 140 | Analytics & reporting | Scheduled reports | COMPLETE | VERIFIED ([src](https://www.keka.com/hr-software)) | VERIFIED ([src](https://darwinbox.com/products/people-analytics)) | None | Report-library schedules (idempotent runs); test_reports_phase11.py |
| 141 | Analytics & reporting | Exportable dashboards | COMPLETE | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | None | Enterprise dashboard CSV; CSV/XLSX/PDF report exports |
| 142 | AI & intelligent HR | HR policy assistant | BLOCKED | VERIFIED ([src](https://www.keka.com/keka-ai)) | VERIFIED ([src](https://darwinbox.com/products/hr-service-management)) | Blocked (Keka & Darwinbox) | Postgres FTS retrieval + citations (knowledge_service, assistant_service) — *Limitation:* No provider; passages-only fallback |
| 143 | AI & intelligent HR | AI employee support (actions) | BLOCKED | VERIFIED ([src](https://www.keka.com/helpdesk)) | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/employee-support-agent)) | Blocked (Keka & Darwinbox) | Allow-listed tools with user confirmation (assistant_tools.py) — *Limitation:* No provider |
| 144 | AI & intelligent HR | Resume matching | COMPLETE | VERIFIED ([src](https://www.keka.com/screening-interviews)) | VERIFIED ([src](https://darwinbox.com/products/recruitment)) | None | Deterministic evidence match (screening_service.match) — *Limitation:* Not AI; no ranking by design |
| 145 | AI & intelligent HR | Interview assistance | BLOCKED | VERIFIED ([src](https://www.keka.com/screening-interviews)) | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/ai-in-recruitment)) | Blocked (Keka & Darwinbox) | AI interview-question drafts with template fallback — *Limitation:* No provider |
| 146 | AI & intelligent HR | AI learning assistant | MISSING | VERIFIED ([src](https://www.keka.com/learning-management-system)) | VERIFIED ([src](https://darwinbox.com/cortex)) | Missing (Keka & Darwinbox) | None |
| 147 | AI & intelligent HR | AI workforce insights | BLOCKED | VERIFIED ([src](https://www.keka.com/keka-ai)) | VERIFIED ([src](https://darwinbox.com/products/people-analytics)) | Blocked (Keka & Darwinbox) | AI dashboard summary draft (assistant_drafts.py) — *Limitation:* No provider; deterministic analytics exist separately |
| 148 | AI & intelligent HR | Natural-language analytics | MISSING | VERIFIED ([src](https://www.keka.com/keka-ai)) | VERIFIED ([src](https://darwinbox.com/products/people-analytics)) | Missing (Keka & Darwinbox) | None |
| 149 | AI & intelligent HR | Predictive analytics | MISSING | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/products/people-analytics)) | Missing (Darwinbox) | None |
| 150 | AI & intelligent HR | AI workflow assistance | BLOCKED | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/super-agent)) | Blocked (Darwinbox) | AI ops classification/approval summaries (ai_operations_service.py) — *Limitation:* No provider |
| 151 | AI & intelligent HR | AI governance and human approvals | COMPLETE | VERIFIED ([src](https://www.keka.com/keka-ai)) | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/super-agent)) | None | ai_governance_service (opt-in, quotas, versioned config, logs); test_ai_governance.py |
| 152 | SaaS & enterprise admin | Multi-tenancy | COMPLETE | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/super-agent)) | None | Postgres RLS (hrms_app NOBYPASSRLS) + tenant filters; test_rls.py, test_tenant_isolation.py |
| 153 | SaaS & enterprise admin | Tenant provisioning | COMPLETE | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | None | Self-registration + e-mail verification; test_registration.py |
| 154 | SaaS & enterprise admin | Tenant configuration | COMPLETE | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | None | Company profile/settings, branding, domains; test_company_profile.py, test_domains.py |
| 155 | SaaS & enterprise admin | Subscription plans | COMPLETE | VERIFIED ([src](https://www.keka.com/pricing)) | NOT FOUND IN PUBLIC SOURCES | None | Plans, add-ons, catalogue; test_plans.py, test_subscriptions.py |
| 156 | SaaS & enterprise admin | Feature entitlements | COMPLETE | VERIFIED ([src](https://www.keka.com/pricing)) | NOT FOUND IN PUBLIC SOURCES | None | billing/entitlements.py + overrides; test_entitlements.py |
| 157 | SaaS & enterprise admin | Usage metering | PARTIAL | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Partial vs no competitor verified | billing/usage.py (Phase 17 measured storage/API, warnings) — *Limitation:* Storage/API limits shown, not enforced |
| 158 | SaaS & enterprise admin | Billing | BLOCKED | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | Blocked (no competitor verified) | Mock simulator + Razorpay test-mode code; test_razorpay*.py — *Limitation:* Live test-mode verification never run (no keys/tunnel) |
| 159 | SaaS & enterprise admin | Platform administration | COMPLETE | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | None | Platform console (tenants, plans, flags, incidents, usage); test_platform.py |
| 160 | SaaS & enterprise admin | Role-based access | COMPLETE | VERIFIED ([src](https://www.keka.com/permissions)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | 162-permission catalogue, custom roles; test_permissions.py, test_roles.py |
| 161 | SaaS & enterprise admin | Single sign-on | BLOCKED | VERIFIED ([src](https://www.keka.com/trust)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | Blocked (Keka & Darwinbox) | OIDC + SAML implemented (integrations/oidc.py, saml.py); test_saml.py, test_sso_otp.py — *Limitation:* No real IdP tested |
| 162 | SaaS & enterprise admin | Audit logs | COMPLETE | VERIFIED ([src](https://www.keka.com/permissions)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | Hash-chained, sealed, exportable (Phase 15); test_phase15_operations.py |
| 163 | SaaS & enterprise admin | Data retention | COMPLETE | NOT FOUND IN PUBLIC SOURCES | NOT FOUND IN PUBLIC SOURCES | None | Retention jobs (verification, audit, recruitment) + legal-hold exception |
| 164 | SaaS & enterprise admin | Privacy management | COMPLETE | VERIFIED ([src](https://www.keka.com/trust)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | None | Phase 17 privacy requests, legal holds, classification, access history |
| 165 | SaaS & enterprise admin | API integrations | PARTIAL | VERIFIED ([src](https://www.keka.com/marketplace)) | VERIFIED ([src](https://darwinbox.com/innovations/extensibility)) | Partial vs Keka & Darwinbox | REST /api/v1 + developer guide — *Limitation:* No third-party API keys/OAuth clients or public API docs |
| 166 | SaaS & enterprise admin | Webhook management | COMPLETE | VERIFIED ([src](https://www.keka.com/trust)) | VERIFIED ([src](https://darwinbox.com/innovations/extensibility)) | None | /integrations connections, delivery log, retries; test_integrations.py |
| 167 | SaaS & enterprise admin | Enterprise security | PARTIAL | VERIFIED ([src](https://www.keka.com/trust)) | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | Partial vs Keka & Darwinbox | RLS, encrypted sensitive fields, rate limits, safe_http, scans — *Limitation:* No MFA, no SOC 2/ISO, no external pentest |
| 168 | Additional competitor capabilities | Multi-factor authentication | MISSING | VERIFIED ([src](https://www.keka.com/trust)) | NOT FOUND IN PUBLIC SOURCES | Missing (Keka) | None (mobile OTP sign-in is an alternative login, not MFA) |
| 169 | Additional competitor capabilities | SCIM user provisioning | MISSING | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | Missing (Darwinbox) | None |
| 170 | Additional competitor capabilities | Native mobile apps | MISSING | VERIFIED ([src](https://www.keka.com/)) | VERIFIED ([src](https://darwinbox.com/products/workforce-management)) | Missing (Keka & Darwinbox) | PWA only |
| 171 | Additional competitor capabilities | HR letter generation | MISSING | VERIFIED ([src](https://www.keka.com/hris)) | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/employee-support-agent)) | Missing (Keka & Darwinbox) | Letter categories for uploads only (document_service.py) |
| 172 | Additional competitor capabilities | Background verification | MISSING | VERIFIED ([src](https://www.keka.com/employee-onboarding-software)) | NOT FOUND IN PUBLIC SOURCES | Missing (Keka) | None |
| 173 | Additional competitor capabilities | Reward points and redemption | MISSING | VERIFIED ([src](https://www.keka.com/rewards-and-recognition)) | VERIFIED ([src](https://darwinbox.com/products/vibex)) | Missing (Keka & Darwinbox) | None |
| 174 | Additional competitor capabilities | Expense receipt OCR | MISSING | VERIFIED ([src](https://www.keka.com/expense-management-software)) | VERIFIED ([src](https://darwinbox.com/products/travel-and-expense)) | Missing (Keka & Darwinbox) | None |
| 175 | Additional competitor capabilities | Mileage tracking | MISSING | VERIFIED ([src](https://www.keka.com/expense-management-software)) | VERIFIED ([src](https://darwinbox.com/products/travel-and-expense)) | Missing (Keka & Darwinbox) | None |
| 176 | Additional competitor capabilities | Accounting / GL journal export | MISSING | VERIFIED ([src](https://www.keka.com/payroll-processing)) | VERIFIED ([src](https://darwinbox.com/products/payroll/payroll-for-india)) | Missing (Keka & Darwinbox) | None |
| 177 | Additional competitor capabilities | Bank / salary disbursement file | MISSING | VERIFIED ([src](https://www.keka.com/payroll-processing)) | NOT FOUND IN PUBLIC SOURCES | Missing (Keka) | None (payments recorded only) |
| 178 | Additional competitor capabilities | Compensation planning and benchmarking | MISSING | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/products/compensation-management)) | Missing (Darwinbox) | None |
| 179 | Additional competitor capabilities | Data residency choice | BLOCKED | VERIFIED ([src](https://www.keka.com/trust)) | NOT FOUND IN PUBLIC SOURCES | Blocked (Keka) | No production hosting exists |
| 180 | Additional competitor capabilities | AI agent connectivity (MCP server) | MISSING | VERIFIED ([src](https://www.keka.com/keka-ai)) | VERIFIED ([src](https://darwinbox.com/innovations/artificial-intelligence-in-hr/super-agent)) | Missing (Keka & Darwinbox) | None |
| 181 | Additional competitor capabilities | Multi-country payroll | MISSING | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/products/payroll)) | Missing (Darwinbox) | India-only statutory engines |
| 182 | Additional competitor capabilities | Multi-language UI | MISSING | NOT FOUND IN PUBLIC SOURCES | VERIFIED ([src](https://darwinbox.com/products/core-hr)) | Missing (Darwinbox) | No i18n in frontend |
| 183 | Additional competitor capabilities | 1:1 meetings | MISSING | VERIFIED ([src](https://www.keka.com/performance-management-software)) | VERIFIED ([src](https://darwinbox.com/solutions/use-cases/talent-management-suite)) | Missing (Keka & Darwinbox) | None |
