# Phase 18 — Implementation report

Date: 13 December 2026.

* **Scope:** the ten incomplete features listed in `docs/phase18-initial-audit.md`.
* **Out of scope:** the 96 features already complete were not rebuilt.
* **Not done:** nothing was deployed.

Design: `docs/phase18-architecture.md`. Endpoints: `docs/phase18-api-documentation.md`. Status per
feature: `docs/phase18-feature-matrix.md`.

## Files

### Backend: new

| File | Purpose |
|---|---|
| `migrations/versions/20261213_0040_phase18_features.py` | 23 tables, new columns, constraints, indexes, RLS, RBAC catalogue; reversible |
| `app/models/compensation.py`, `feedback.py`, `grievance.py` (new); `leave.py`, `statutory.py`, `projects.py`, `payroll.py` (extended) | ORM models for the new tables and columns |
| `app/services/leave_year_service.py` | Leave year resolution, configs, transition years, overview |
| `app/services/statutory_validation_service.py` | Worked examples, engine runs, expert validation, production gate, evidence export |
| `app/services/compensation_service.py` + `app/api/v1/compensation.py` | Revision cycles, proposals, four-eyes decisions, apply to salary configurations, letters (PDF) |
| `app/services/timesheet_service.py` + `app/api/v1/timesheets.py` | Weekly sheets, approval, reopen, lock date, billing rates, billable report |
| `app/services/feedback_service.py`, `app/services/one_on_one_service.py` + `app/api/v1/feedback.py` | Continuous feedback, requests, 1:1 meetings, private notes, action items, reminders |
| `app/services/recruitment_analytics_service.py` | Recruitment metrics from stored records |
| `app/services/grievance_service.py` + `app/api/v1/grievances.py` | Categories, confidential cases, status machine, messages, escalation |
| `tests/test_phase18_leave.py`, `_statutory_validation.py`, `_compensation.py`, `_timesheets.py`, `_feedback.py`, `_recruitment_analytics.py`, `_grievances.py` | 33 tests (unit, API, validation, permission, negative, tenant, RLS and audit) |

### Backend: changed

| File | Change |
|---|---|
| `leave_service.py` | Uses the resolved leave year. Quarterly frequency, joining-date basis, proration and max balance. Idempotent accrual history and run log. `run_now`, `accrual_runs`, `accrual_history` |
| `api/v1/leave.py` | Leave year and accrual routes |
| `payroll_service.py` | `statutory_validation` label written at calculation; production-gate fields in payroll settings |
| `api/v1/statutory.py` | Validation routes on the compliance router |
| `project_service.py`, `api/v1/projects.py` | `client_name`, `billable_default`, billable time, timesheet locks on logging |
| `api/v1/recruitment.py` | `GET /recruitment/analytics` |
| `core/permissions.py` | 11 permissions and default grants |
| `main.py` | New routers registered |
| `scripts/worker.py` | 1:1 reminders and grievance escalation in the periodic loop |

### Frontend: new

| File | Purpose |
|---|---|
| `src/api/phase18.ts` | Typed client for all Phase 18 endpoints |
| `src/features/phase18/shared.tsx` | Colleague picker (uses `/feedback/colleagues`, not the employee directory), export buttons, error text |
| `src/features/phase18/LeaveYearPage.tsx` | Leave year and accruals |
| `src/features/phase18/StatutoryValidationPage.tsx` | Statutory validation |
| `src/features/phase18/CompensationPages.tsx` | Cycles, cycle detail, my revision letters |
| `src/features/phase18/TimesheetsPage.tsx` | My week, approvals, billable hours, billing rates, settings |
| `src/features/phase18/FeedbackPages.tsx` | Feedback, 1:1 list and 1:1 detail |
| `src/features/phase18/RecruitmentAnalyticsPage.tsx` | Recruitment analytics |
| `src/features/phase18/GrievancePages.tsx` | Grievances and case view |
| `src/features/phase18.test.tsx` | 24 vitest tests |
| `e2e/phase18.spec.ts` | 8 E2E journeys covering the 10 features |

### Frontend: changed

| File | Change |
|---|---|
| `src/utils/permissions.ts` | 11 permission constants |
| `src/types/time.ts`, `src/features/time/TimeSettingsPage.tsx` | Leave policy form: quarterly, accrual year, proration, maximum balance |
| `src/routes/router.tsx` | 12 lazy routes, each permission- and plan-guarded as the backend is |
| `src/layouts/AppLayout.tsx` | Nav entries in the existing sections. No logo or brand change |

## Feature summary

**1. Configurable leave year.**

* Calendar, financial or any start month, effective-dated, with transition years.
* Past years are never recalculated; backdating over an existing ledger is refused.
* Admin UI.

**2. Leave accrual rules.**

* Annual, quarterly or monthly frequency, by leave year or joining date.
* Proration from the joining month, by days, or none; a maximum balance cap.
* Credits are idempotent per period, so worker retries and manual runs never duplicate. This was
  checked in tests and in E2E (the second run credits 0).
* Run log, per-period history, and a manual run with an audit entry.

**3. Statutory payroll validation (safe scope).**

* Worked examples run through the real engines.
* Expert validation with separation of duties.
* A production gate that stays closed until every rule in force is validated.
* Per-run `validated` or `unvalidated` labels on new calculations only; historical runs are untouched.
* No statutory rates were invented or added.
* **Blocked:** enabling production statutory calculation needs a real compliance expert's recorded
  validations, which do not exist.

**4. Compensation revision cycle.**

* Eligibility, budget, proposals and four-eyes approval (proposer and employee excluded).
* Apply creates new effective-dated salary configurations, and is refused for a locked payroll
  period.
* Letters (PDF), history and audit.

**5. Timesheet approval.**

* Weekly sheets over existing time entries, with submit, approve, reject and reopen.
* Reporting-line approval and no self-approval; lock date; edits refused in locked weeks.

**6. Billable hours tracking.**

* Billable flag per entry, project client and default, effective-dated billing rates.
* The report counts **approved weeks only**, shows unapproved time separately, and gives amounts
  only with `projects:budget`. Exports.

**7. Continuous feedback.**

* Shared or manager-only feedback, requests, scopes (received, given, team, company), and moderation
  with a reason.
* Not connected to any pay, promotion or termination process; the notice is shown in the API and UI.

**8. Employee–manager 1:1s.**

* Scheduling within the reporting line, recurrence, agenda, shared notes, action items that carry
  over, reminders.
* Private notes are visible to their author only; HR sees no content.

**9. Recruitment analytics.**

* Funnel, sources, time to hire and fill, offers, interviews, requisition age and rejection reasons,
  all from real records.
* Hiring-manager scope; exports.

**10. Grievance management.**

* Categories with SLA and sensitivity, confidential cases with a reference, status machine,
  complainant and handler views, internal messages, escalation.
* Strict RBAC, a respondent conflict guard, and tenant isolation.
* Nothing is exposed through employee or manager APIs.

## Deviations and decisions

* **Grievances are not plan-gated.** A grievance channel is a workplace obligation and should not
  depend on a plan.
* **Timesheets need the Projects add-on, and recruitment analytics needs the Recruitment add-on**,
  because they build on those modules.
  * On the demo tenant Acme neither add-on is in the plan.
  * The E2E journeys grant them temporarily through the platform override API (audited, expiring,
    revoked afterwards).
* **E2E data left in the dev database.** These are small records that cannot be deleted through the
  product:
  * an `ETS18` "E2E timesheets" project with E2E tasks;
  * cancelled E2E compensation cycles and cancelled E2E 1:1s;
  * withdrawn E2E grievances;
  * E2E feedback entries;
  * revoked overrides.

  No existing data was changed or deleted.

## Post-test fixes

* `backend/tests/test_auth.py`: the expected `/auth/me` permission list now includes the four Phase 18
  self-service permissions that every employee holds.
* `backend/app/services/org_admin_service.py` (Phase 17 code): the `apply_due` candidate prefilter was widened
  from `current_date + 1` to `current_date + 2`. This removes a time-of-day test failure; the per-tenant
  `company_today` check is unchanged and still authoritative. See `phase18-test-report.md`.
