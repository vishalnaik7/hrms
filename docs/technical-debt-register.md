# Technical debt register

**Date:** 2026-12-14 · Read-only audit; nothing was refactored. Each item cites the evidence used to find it.

**Codebase size:**

| Area | Size |
|---|---|
| Backend `app` | 109,880 lines |
| Backend tests | 29,444 lines |
| Frontend `src` | 56,124 lines |
| API routes | 710 |
| Migrations | 45 |
| Backend test functions | 788 (1,500+ cases with parametrisation) |
| E2E tests | 90 |

**Priority** is the value of fixing the item: H = fix before scale or production, M = next quarter, L = opportunistic.

| ID | Area | Debt | Evidence | Impact | Priority |
|---|---|---|---|---|---|
| TD-01 | Database | **FKs without a usable index.** 433 of 1,003 foreign keys have no index whose first or second column (after `tenant_id`) is the FK column. Many are audit columns (`created_by`, `decided_by`), which matter only for deletes. Others are read filters: `payslips.run_id`, `leave_requests.leave_type_id`, `helpdesk_tickets.assignee_user_id`, `applications.stage_id`, `expense_items.category_id`, `payroll_adjustments.employee_id`, `employee_org_assignments.manager_employee_id`. | Read-only catalogue query on dev DB, 2026-12-14 (list reproduced in the audit transcript). Migration 0033 (Phase 1) indexed the FKs of that time; later tables were not swept. | Slow lists and cascades at scale; lock time on deletes. | **H**: index only the columns that real queries use, chosen with `EXPLAIN` as `hrms_app` (RLS on) |
| TD-02 | Database | **Loop-issued queries (N+1 risk).** Statements are issued inside `for` loops in `workflow_service` (6), `payroll_service` (4), `report_library_service` (4), `org_admin_service` (4) and 8 more services. Only 16 eager-load (`selectinload`/`joinedload`) uses across the app. | grep of `for … :` followed by `db.get/execute/scalar` within 3 lines. | Latency grows with list size (payroll runs, report exports). | M: profile with query counting in tests |
| TD-03 | Database | **Per-request permission load.** `get_auth` lazy-loads `membership.role_ref.permissions` on every request. | `api/deps.py:91`. | 2 extra queries per API call. | M: cache permissions per role version in Redis |
| TD-04 | Backend | **Very large service modules.** | `workflow_service.py` 2,158 lines; `payroll_service.py` 1,962; `roster_service.py` 1,636; `loan_service.py` 1,613; `report_library_service.py` 1,515. | Hard to review; merge conflicts. | L |
| TD-05 | Backend | **Small helpers duplicated.** `_now()` is defined 63 times. CSV writing is done separately in 6 services, while `core/csv_safe.py` exists. | grep. | Inconsistent time handling and formula-injection protection drift. | L: shared `core/clock.py`; route all CSV through `csv_safe` |
| TD-06 | API contract | **Untyped responses.** 201 of 710 routes have no `response_model`; 120 return a bare `dict`. Decimal serialisation needed a `plain_json` workaround in Phase 19. | grep `response_model=` and `-> dict`. | The OpenAPI schema is incomplete for those routes; clients cannot be generated; floats can leak. | M |
| TD-07 | Frontend contract | **Hand-written API types.** `src/types/api.ts` (1,226 lines) and `types/strength.ts` (686) are maintained by hand. Nothing generates them from OpenAPI. | `frontend/package.json` has no `openapi-typescript`/`orval`. | Silent drift between backend and frontend. | M (after TD-06) |
| TD-08 | Frontend | **Bundle at the warning limit.** Main chunk 599,286 bytes (warning at 600 kB); `CartesianChart` (recharts) chunk 338,610 bytes. | `frontend/dist/assets`, Phase 19 build. | The next feature will cross the limit; slower first load on mobile. | **H**: route-level code splitting for large feature areas |
| TD-09 | Frontend | **Large page modules.** | `RosterPages.tsx` 1,007 lines; `PayrollPages.tsx` 944; `WorkflowPages.tsx` 942; `ServicePages.tsx` 924; `TalentPages.tsx` 911. | Hard to test and split. | L |
| TD-10 | Tooling | **No frontend lint.** No ESLint config or script. | `frontend/package.json` scripts. | Hooks and security mistakes are not caught. | M |
| TD-11 | Tooling | **No coverage measurement.** No `pytest-cov` and no vitest coverage provider. | `requirements-dev.txt`, `package.json`. | Untested paths are invisible; this audit could only count tests, not measure coverage. | M |
| TD-12 | Tests | **One timing-sensitive vitest test.** `phase19-finance.test.tsx > BankFilesPage > shows only masked accounts…` failed in **both** full vitest runs of this audit (267/268): once while the backend suite ran in parallel, once without it. The file alone passed 7/7 three times. It is the file's first test, and it waits for the page's first render with the default 1 s `findByRole` timeout, which a cold import exceeds when 44 files run together. The Phase 19 record of 268/268 is therefore not reproducible today. | Audit runs 2026-12-14. | The full vitest run fails; CI will be red. | **H** (blocks green CI): explicit timeout or pre-import |
| TD-13 | Tests | **Live paths only mocked.** Razorpay, Twilio, OIDC/SAML, web push and the ClamAV `test_scanning` tests (skipped without the daemon) never touch real services. | Test files; 7 skips in every full run. | Integration failures surface only in production. | M: contract tests against sandboxes once credentials exist |
| TD-14 | Tests | **E2E depends on demo data state.** The bank-file journey skips (no approved payroll run). The MFA test is rate-limit-sensitive on repeat runs. A helpdesk E2E clean-up failed once. | `phase19-batch4-test-report.md`. | Unreliable CI signal. | M: a dedicated E2E seed with an approved run |
| TD-15 | Typing | **60 `type: ignore` comments** in backend `app`. Frontend: 0 `any`, 2 lint or TS suppressions. | grep. | Low. | L |
| TD-16 | Security debt | **Single, unrotatable encryption key** (SEC-02) and **access tokens not session-bound** (SEC-03). | `enterprise-security-audit.md`. | See there. | **H** |
| TD-17 | Ops | **Alerts defined but not routed; logs not shipped.** | `infra/monitoring`, `docker-compose.prod.yml`. | Incidents go unnoticed. | **H** (production) |
| TD-18 | Data | **No opening-balance imports.** Payroll YTD, leave and loan opening balances cannot be imported. | `tax_service.py:297-364`; `import_service.py` (users and org only). | Mid-year customer onboarding is blocked for payroll. | **H** (product) |

## Not found

These were checked and found absent:
- unused top-level modules: every router in `api/v1` is mounted in `main.py`, and every service is imported;
- unnecessary runtime dependencies: 26 backend requirements and 10 frontend runtime packages, all in use (`recharts`, `react-hook-form`, `zod`, `lucide-react`, …).

A dependency CVE scan was **not** run: it needs network tool installs, which this audit does not allow.
