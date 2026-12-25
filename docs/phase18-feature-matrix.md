# Phase 18 — Feature matrix

Date: 13 December 2026.

**Value scale:** COMPLETE, PARTIAL, BLOCKED or NOT STARTED. A feature is COMPLETE only when it is
implemented end to end and its required tests were **executed and passed**. Evidence is in
`docs/phase18-test-report.md`.

| Feature | Backend | Frontend | Database | Security | Tests | Final Status |
|---|---|---|---|---|---|---|
| 1. Configurable leave year | COMPLETE | COMPLETE | COMPLETE | COMPLETE | COMPLETE | **COMPLETE** |
| 2. Leave accrual rules | COMPLETE | COMPLETE | COMPLETE | COMPLETE | COMPLETE | **COMPLETE** |
| 3. Statutory payroll validation | COMPLETE (safe scope) | COMPLETE | COMPLETE | COMPLETE | COMPLETE | **BLOCKED** (production use) |
| 4. Compensation revision cycle | COMPLETE | COMPLETE | COMPLETE | COMPLETE | COMPLETE | **COMPLETE** |
| 5. Timesheet approval | COMPLETE | COMPLETE | COMPLETE | COMPLETE | COMPLETE | **COMPLETE** |
| 6. Billable hours tracking | COMPLETE | COMPLETE | COMPLETE | COMPLETE | COMPLETE | **COMPLETE** |
| 7. Continuous feedback | COMPLETE | COMPLETE | COMPLETE | COMPLETE | COMPLETE | **COMPLETE** |
| 8. Employee–manager 1:1s | COMPLETE | COMPLETE | COMPLETE | COMPLETE | COMPLETE | **COMPLETE** |
| 9. Recruitment analytics | COMPLETE | COMPLETE | COMPLETE (no new tables; reads existing records) | COMPLETE | COMPLETE | **COMPLETE** |
| 10. Grievance management | COMPLETE | COMPLETE | COMPLETE | COMPLETE | COMPLETE | **COMPLETE** |

**Totals:** 9 COMPLETE, 0 PARTIAL, 1 BLOCKED, 0 NOT STARTED.

## Test evidence per feature

| Feature | Backend tests (executed) | Vitest (executed) | E2E (executed on the local stack) |
|---|---|---|---|
| 1–2 | `test_phase18_leave.py` (8), plus `test_leave.py` regression | `LeaveYearPage` (3) | "leave year and accruals": refused bad config; a second manual run credits 0; RBAC; UI |
| 3 | `test_phase18_statutory_validation.py` (4), plus statutory and payroll regression | `StatutoryValidationPage` (3) | "statutory validation": disclaimer; production enable refused with 409; employee 403; UI |
| 4 | `test_phase18_compensation.py` (4) | Compensation (3) | "compensation": cycle create → open → cancel in the UI; employee 403; my letters 200 |
| 5–6 | `test_phase18_timesheets.py` (5), plus `test_projects.py` regression | `TimesheetsPage` (3) | "timesheets": employee logs and submits in the UI; unapproved time is not billable; self-approval 403; HR approves in the UI; approved time counted |
| 7 | `test_phase18_feedback.py` (feedback tests) | `FeedbackPage` (2) | "feedback": give; shown under Given; notice; company scope 403 |
| 8 | `test_phase18_feedback.py` (1:1 tests) | `OneOnOnePage` (2) | "1:1s": schedule with own manager; private note saved in the UI; manager and HR responses do not contain it; Globex refused |
| 9 | `test_phase18_recruitment_analytics.py` (3) | `RecruitmentAnalyticsPage` (3) | "recruitment analytics": API figures shown on the page; employee refused |
| 10 | `test_phase18_grievances.py` (4) | Grievances (5) | "grievances": raise; manager and Globex refused; handler queue lists it; the complainant view has no handler panel; withdraw in the UI |

## Why feature 3 is BLOCKED

The phase rules say:

> Require compliance expert approval before enabling production payroll calculations.
>
> Do not claim legal compliance without authoritative validation.

What is implemented and tested (the safe scope):

* worked examples;
* runs of the real engines;
* a named expert's validation with separation of duties;
* a production gate;
* labels on new payroll runs;
* no change to historical runs.

The dependent outcome, production statutory calculation, cannot be enabled: no qualified compliance
expert has validated any rule version in force. The demo rules are marked `unconfirmed`, and the gate
refuses (409 `validation_incomplete`, verified in the API test and in E2E).

The block lifts when a qualified person records validations through the shipped workflow. No code
change is needed.

## Not claimed

* Production readiness.
* A staging run.
* Legal compliance of statutory rules.
* Performance at production scale for the new endpoints (see the test report).
