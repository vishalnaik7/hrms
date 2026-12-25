# Phase 18 — Test report

Date: 13 December 2026.

Every number below comes from a run executed during this phase on the local Docker stack:

* PostgreSQL on host port 5434;
* the frontend on 8081;
* the backend tests against `hrms_test`, connected as `hrms_app` with RLS.

Nothing here was run on staging or production.

## Summary

| Suite | Command | Result |
|---|---|---|
| Backend, full | `pytest tests -o addopts="" -q -p no:cacheprovider` | 1423 passed, 3 failed (16 min 49 s). The 3 failures were analysed, fixed, and their files re-run: `tests/test_auth.py` + `tests/test_phase17_org.py` 21/21 passed. The full suite was not re-run after the fix. |
| Backend, Phase 18 + regression (after the type fixes) | `pytest tests/test_phase18_*.py test_leave test_projects test_recruitment test_performance test_statutory_payroll test_payroll` | **138 passed** |
| Backend, Phase 18 files | `tests/test_phase18_*.py` | 33 tests, all passing (within the runs above) |
| Lint | `ruff check app tests` | Clean |
| Types (backend) | `mypy app` | "Success: no issues found in 305 source files" |
| Types (frontend) | `npx tsc -b` | Clean |
| Vitest, Phase 18 | `npx vitest run src/features/phase18.test.tsx` | **24/24 passed** |
| Vitest, full | `npx vitest run` | **39 files, 231/231 passed** (baseline 207) |
| Production build | `npm run build` | Built. The only warnings are dynamic-import chunk warnings that predate this phase |
| E2E, Phase 18 | `E2E_ORIGIN=localhost:8081 npx playwright test e2e/phase18.spec.ts --workers=2` | **8/8 passed** (final version of the spec) |
| E2E, full | `E2E_ORIGIN=localhost:8081 npx playwright test --workers=2` | 78/78 passed (5.4 min) |
| Migration round trip | Scratch database: upgrade → downgrade 0039 → upgrade | OK (`docs/phase18-migration-report.md`) |

## Backend tests per feature (33)

| File | Tests | Covers |
|---|---|---|
| `test_phase18_leave.py` | 8 | **Default and validation:** default calendar year; financial-year config with transition and validation (422/409/403); withdraw a future config. **Isolation and audit:** RLS isolation of leave-year rows; audit. **Accrual:** transition-year accrual, close and history; quarterly accrual with the cap and capped history; joining-date basis and day proration; policy validation and manual-run RBAC with run log; adjustment needs a reason and is audited. **Idempotency:** a repeated run credits nothing |
| `test_phase18_statutory_validation.py` | 4 | **Cases and runs:** case CRUD; input and expected-key validation; engine runs (LWF and PF test fixtures) with differences. **Expert validation:** self-validation 403; `validation_run_required` 409; production gate 409 → enable when validated; revoke. **Payroll labels:** a calculated run is labelled; historical runs are not relabelled. **Isolation:** tenant isolation and RLS |
| `test_phase18_compensation.py` | 4 | **Full cycle:** eligible, proposal, submit, four-eyes approval, apply → new salary configuration, letter PDF, audit. **Refusals:** self-approval and own-pay 403; RBAC; locked payroll period. **Validation:** eligibility filters and validation. **Isolation:** tenant isolation |
| `test_phase18_timesheets.py` | 5 | **Lifecycle:** week submit → reject → resubmit → approve; locks; reopen. **Refusals:** self-approval refused; lock date. **Billing:** billable hours count approved time only, with rate specificity and unrated minutes, amounts only with budget permission. **Isolation:** tenant isolation |
| `test_phase18_feedback.py` | 5 | **Feedback:** visibility and scopes; no decision side effects (no domain events, summary counts only); requests. **1:1s:** privacy (private notes for the author only, HR summary only); agenda and action items; recurrence; reminders sent once. **Isolation:** tenant isolation |
| `test_phase18_recruitment_analytics.py` | 3 | An empty company returns zeros, not samples; metrics follow recorded data; access (company vs hiring manager), validation, other-tenant exclusion |
| `test_phase18_grievances.py` | 4 | **Ordinary flow:** complainant vs handler views. **Confidentiality:** confidential cases, sensitive categories, respondent conflict. **Validation and escalation:** validation, withdraw and reopen, escalation once per level. **Isolation:** tenant isolation |

The regression files were run with the Phase 18 files after the type fixes: leave, projects,
recruitment, performance, statutory payroll and payroll.

## Frontend tests (24)

The suite is `src/features/phase18.test.tsx`. It covers component rendering, form validation (field
errors and disabled submit), permission rendering (hidden tabs and actions), and error and empty
states.

| Area | Tests |
|---|---|
| Leave year | 3: transition year shown and admin controls hidden for employees; first-of-month validation and the request body; error state |
| Statutory validation | 3: disclaimer and production gate disabled; read-only user sees no expert actions; invalid JSON blocked before sending |
| Compensation | 3: approver approves another person's proposal and a rejection needs a note; no decision on one's own proposal; cycle form validation and empty state |
| Timesheets | 3: tabs by permission and the submit body; hours validation; billable report separates unapproved time and shows no amounts without the budget permission |
| Feedback and 1:1s | 4: feedback notice and no company scope or moderation for employees; give-feedback validation; private note saved separately; HR sees no notes |
| Recruitment analytics | 3: API figures rendered and range validation; hiring-manager scope and empty state; 403 message |
| Grievances | 5: employee sees own cases only and form validation; sensitive category forces confidential; complainant view without handler controls; resolve needs a note and sends the version; 404 for a case the user may not see |

## E2E journeys (8, covering the 10 features)

See `e2e/phase18.spec.ts`. Writes are kept small and are cleaned up or closed afterwards.

* **Timesheets and recruitment analytics** use an audited, self-expiring platform override, revoked
  in `finally`, because Acme's plan lacks those add-ons. The database was checked afterwards: no
  active overrides.
* **Leave idempotency:** a second manual accrual run on Acme (10,081 employees) credited 0.

## Performance observations (local stack, not a load test)

These are median-of-3 response times for the new list and read endpoints on Acme (10,081 employees),
company admin token, through nginx:

| Endpoint | Time |
|---|---|
| `GET /leave/year` | 25 ms |
| `GET /leave/accruals/runs` | 36 ms |
| `GET /payroll/compliance/validation` | 35 ms |
| `GET /compensation/cycles` | 64 ms |
| `GET /feedback?scope=all` | 87 ms |
| `GET /one-on-ones?scope=company` | 65 ms |
| `GET /grievances/cases` | 63 ms |
| `GET /grievances/report` | 39 ms |

**Manual accrual runs on Acme:** 0.08–0.12 s (`leave_accrual_runs`). These runs had no new periods
to credit; **no measurement exists for a run that credits every employee at this scale**.

The data volumes for the new tables are small in the dev database. No load test was run for Phase 18
endpoints, so no capacity claim is made.

## Incidents during testing

* **Plan gates on the demo tenant.** The first E2E attempt for timesheets and recruitment analytics
  got 403 `entitlement_denied`: Acme lacks the Projects and Recruitment add-ons. This is correct plan
  gating. The tests were changed to grant the add-on temporarily through the product's own override
  API.
* **Analytics range.** The first E2E analytics call used a range longer than two years and got 422
  (correct validation). The test was fixed to a 700-day range.
* **Billable report role.** HR Executive does not hold `projects:budget`. The test now uses Company
  Admin, which does. The product behaviour was correct.
* **Database restart during the full backend run.** The Docker rebuild recreated the `db` container
  shortly after the full backend run had started. The 3 failures were not caused by the restart: they reproduced in isolation. (1) `test_auth.py::test_me_includes_linked_employee` had a stale expected permission list; Phase 18 intentionally gives every employee `timesheets:submit`, `feedback:give`, `one_on_ones:use` and `grievances:submit`, and the expectation was updated. (2, 3) Two Phase 17 org-change worker tests failed because of a pre-existing time-of-day issue: `org_admin_service.apply_due` prefiltered candidates with the database's UTC `current_date + 1`, while the tests build "tomorrow" from the machine's local (IST) date, which runs 2 days ahead of UTC between 00:00 and 05:30 IST. The prefilter was widened to `current_date + 2`. This is safe because the per-tenant `company_today` check stays authoritative. After the fix, both files passed (21/21), and ruff and mypy were clean.
