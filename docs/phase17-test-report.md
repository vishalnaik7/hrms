# Phase 17 — Test Report

Date: 2026-12-12. All runs are local: Windows 11, Docker Desktop dev stack, test DB `hrms_test`.

## 1. Final results

| Suite | Command (summary) | Result |
|---|---|---|
| Backend (full) | `pytest` on `hrms_test` | **1393 passed, 0 failed, 0 errors** (9 min 0 s) |
| Frontend unit | `vitest run` | **207 passed** (38 files) |
| Type check | `tsc -b` | clean |
| Frontend build | `npm run build` | passes (warnings about dynamic imports are pre-existing) |
| End-to-end | `playwright test --workers=2` (`E2E_ORIGIN=localhost:8081`) | **70 passed** (3.8 min), including 4 new Phase 17 tests |
| Lint / types (backend) | `ruff check`, `ruff format --check`, `mypy app` | clean; 290 source files |
| Migrations | `hrms_test`: 0037 ↔ 0039 round trip; `alembic check` | OK, no drift. Dev DB upgraded to 0039 (additive only). |
| Dependencies | `pip-audit`, `npm audit` | no known vulnerabilities |

The frontend has no ESLint configuration. Running `npx eslint` pulls a global ESLint 10 that
finds no config, so **no lint result is claimed** for the frontend.

## 2. Incident during testing (reported, not hidden)

The first full backend run ended with **1377 passed, 15 errors**. All 15 were setup errors in
the statutory payroll module (`relation "tenants" does not exist`).

* **Cause:** I ran a single test file against the same `hrms_test` database while the full run
  was in progress. The test setup drops and recreates the schema, which broke the other run.
* **Not a code defect.** The **whole suite was then re-run** with nothing else using the DB:
  1393 passed, 0 errors. The failed tests were not simply re-run on their own.

## 3. New tests in Phase 17

| File | Tests | Covers |
|---|---:|---|
| `tests/test_phase17_analytics.py` | 4 | attrition hand calculation, annualised rate, filtered suppression, no PII + permission |
| `tests/test_phase17_org.py` | 10 | cost-centre CRUD and isolation; change dated today applied with history and audit; future change applied by the worker; invalid-at-apply fails safely; batch reporting loop refused; backdated or unknown references refused; duplicates or empty changes refused; cancel; RBAC and isolation |
| `tests/test_phase17_governance.py` | 9 | privacy lifecycle and legal hold; privacy RBAC and isolation; `not_held` SQL; access history and classification; tenant usage (counts only) and history, plus reason required; warning levels; company usage with measured API figures; workflow insights, versions, compare and bottlenecks; error grouping |
| `tests/test_verification.py` (+1) | 1 | retention skips a held employee's photo and location, and erases them after release |
| `tests/test_platform.py` (updated) | — | status changes now send a reason |
| `governance.test.tsx` (vitest) | 8 | org changes (scheduling payload, server validation errors listed, cancel); privacy (sections by permission, outcome required, release reason required, auditor view); workflow insights (figures, comparison, read-only: GET requests only) |
| `PlatformPages.test.tsx` (vitest, rewritten to route fetches by URL) | 5 detail tests | reason required; cancel; error shown; usage, health, warning and history shown; history hidden without `platform:audit:read` |
| `strength.test.tsx` (vitest, updated) | — | attrition values and "hidden" |
| `e2e/phase17.spec.ts` | 4 | admin pages render, and a backdated change is refused with nothing stored; employees get 403 and see no links (cost centres are read-only for them); a globex token cannot read acme governance data; platform usage holds no PII, a status change without a reason gets 422 and the tenant stays active, a company token is refused, and the tenant page shows usage, health and history |

While writing the E2E test, one expectation was wrong: that employees get 403 on
`GET /org/cost-centers`. The product deliberately lets `org:read` read cost centres, like
departments. The test was corrected to check that reading is allowed and creating is refused
(403). The code was not changed.

## 4. Performance

See `phase17-performance-report.md`. Endpoint and SQL runs on the 50k-employee tenant, with
before and after figures.

## 5. Not tested (no environment or credentials)

* Staging and production: no environment exists.
* Live AI, Razorpay, SMTP, SMS, Slack, S3, IdP and Sentry.
* Load on production-like hardware.
