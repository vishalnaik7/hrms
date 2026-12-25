# Phase 1 test report

Run on **6 December 2026** on a Windows development machine. The infrastructure ran in Docker Compose (PostgreSQL 17 on host port 5434). Backend tests ran against the `hrms_test` database. E2E tests ran against the full stack built from this code at `*.localhost:8081`.

**Every number below comes from a real run. No test was skipped or disabled, and no security control was loosened to make a test pass.**

## 1. Summary

| Suite | Before Phase 1 | After Phase 1 |
|---|---|---|
| Backend (pytest) | 1161 tests: **1159 passed, 2 failed** | 1202 tests: **1202 passed, 0 failed, 0 skipped** (6 min 45 s) |
| Frontend unit (vitest) | 168 tests | **175 passed** in 34 files |
| Frontend type check (`tsc`) and production build | pass | pass |
| E2E (Playwright, desktop + mobile Chromium) | not run | **59 passed** on the final run (see §4) |
| mypy (`app`) | 16 errors (Phase 14 code) | **no issues** in 243 source files |
| ruff | clean | clean |
| Migrations | see §3 | pass |

The 2 failures before Phase 1 were in `test_hiring.py`. The tests used fixed dates: the offer expiry was 20 Nov 2026, and the tests began failing once that date passed. The service code was correct. The dates are now relative to today.

## 2. Tests added in Phase 1 (+41 backend, +7 frontend)

| File | What it proves |
|---|---|
| `backend/tests/test_phase1_security.py` | 10 security cases:<br>1. Cross-tenant API reads and writes are refused (403/404) for employees, payroll runs and items, goals, reviews, PIPs, skills, courses, enrolments and action plans.<br>2. A token used on another company's host gets 401.<br>3. RLS hides the other company's rows in 11 tables with no `WHERE` clause.<br>4. Only the assigned approver can decide an approval; HR admin, company admin, finance, another company and the subject cannot.<br>5. An employee cannot call admin endpoints.<br>6. A manager can reach only their reporting line.<br>7. Audit entries are written.<br>8. Anonymous survey responses carry no identity.<br>9. An unknown employee id from another company gets 404.<br>10. Plan and feature checks are enforced. |
| `backend/tests/test_phase1_hardening.py` | One regression test per bug fix:<br>- read-all is read-only<br>- manager goal assignment is limited to the reporting line<br>- goal-list batching<br>- duplicate skill gives 422<br>- certificate expiry uses calendar months<br>- deciding an approval older than the newest 200<br>- delegate reminders and colleague search (stays inside the tenant)<br>- department engagement suppression<br>- models match the migrated schema<br>- production settings refuse development values |
| `frontend/src/features/phase1.test.tsx` | Action-plan toggle body, error states (action plans, feedback inbox), department scores card, manager "Assign a goal", delegation colleague picker |

Ten of the new backend tests were run against the old code and failed there. This shows they detect the defects.

## 3. Database and migration tests

| Check | Result |
|---|---|
| Fresh empty database: upgrade to head (0033) | pass |
| Downgrade to 0003, then upgrade to head again | pass. 0003 is documented as irreversible, so a downgrade to base is not supported by design |
| 0033 on its own: downgrade, then upgrade | pass |
| Models compared with the migrated schema (Alembic compare) | 0 differences. Now a permanent test |
| Existing development database (`hrms`, at 0031) | upgraded 0031 → 0032 → 0033 by the `migrate` service. Upgrade only; no data removed |

## 4. End-to-end (Playwright)

There were three full runs and one rerun of the failed tests. All are reported here.

| Run | Result | Cause |
|---|---|---|
| 1, full | 49 passed, **10 failed** | 8 tests opened e-mail links that pointed to port 8080, but the stack was on 8081 because 8080 is used by another program on this machine. `PUBLIC_URL_PORT` was hard-coded in `docker-compose.yml`.<br>1 test (`phase11.spec.ts`) still expected the Performance dashboard section to say "not available yet", but Phase 14 built that section.<br>1 workflow test timed out on the worker's first pass after a restart |
| Fix | — | Compose: `PUBLIC_URL_PORT` and `CORS_ORIGINS` now follow `FRONTEND_HOST_PORT`. The outdated E2E assertion now expects the live Performance section. No application code changed |
| 2, rerun of the 10 | **10 passed** | — |
| 3, full | 53 passed, 6 failed | HTTP 429. The company-registration rate limit (per IP) was used up by the earlier runs. This is the security control working. It was not loosened |
| Reset | — | Cleared only the `rl:*` counter keys in the development Redis |
| 4, full | **59 passed, 0 failed** (1.4 min) | — |

## 5. Integration suites (mocks and simulators only)

174 tests pass: Razorpay 83, Twilio/OTP 23, AI 34, e-signature 10, GST 5, custom domains 19. **None of these is a live test.** Live verification is blocked on missing credentials. See [PHASE_1_INTEGRATION_REPORT.md](PHASE_1_INTEGRATION_REPORT.md).

## 6. Not measured or not covered

- **Code coverage:** no coverage tool was run in this phase.
- **Load and performance testing:** not run. The 5-lakh-user plan is in `docs/HRMS-Module-Status-and-Scale-Plan.pdf`.
- **Live provider tests:** blocked (see §5).
- **Fixed dates in tests:** 22 other tests use fixed calendar dates and may fail after those dates, as the hiring tests did.
- **Warnings:** the 71 pytest warnings all come from the third-party `python3-saml` library.

## 7. How to reproduce

```bash
# infrastructure (use another host port if 5432/8080 are taken)
POSTGRES_HOST_PORT=5434 FRONTEND_HOST_PORT=8081 docker compose up -d --build
# backend
cd backend && TEST_DATABASE_URL="postgresql+psycopg://hrms:hrms@localhost:5434/hrms_test" python -m pytest tests -q
# frontend
cd frontend && npx vitest run && npx tsc -b && npm run build
# E2E (against the running stack)
cd frontend && E2E_ORIGIN=localhost:8081 npx playwright test --workers=2
```
