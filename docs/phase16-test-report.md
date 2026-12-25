# Phase 16 — Test Report

Date: 2026-12-12 · Machine: developer laptop (Windows 11, Docker Desktop) · Images `16.0.0-rc1`

Every number below comes from a run executed in this phase. Unless a row says otherwise,
each is a **full suite**, not a subset.

## 1. Summary

| Suite | Command | Passed | Failed | Skipped | Notes |
|---|---|---:|---:|---:|---|
| Backend pytest (full) | `pytest tests` against `hrms_test` | **1,368** | **1** | 0 | 1,369 collected. Took 2 h 59 min. The one failure is explained in §2 and is fixed. |
| ↳ re-run of the failing file after the fix | `pytest tests/test_health.py` | 6 | 0 | 0 | **Partial run** (one file only). The 3-hour full suite was **not** re-run after this fix. |
| Frontend unit (vitest) | `npx vitest run` | **197** | 0 | 0 | 37 files |
| Playwright E2E (full) | `npx playwright test --workers=2` against the dev stack (port 8081) | **66** | 0 | 0 | 66 tests in 17 files (chromium + mobile project). No flaky tests, no retries. 4.2 min. |
| TypeScript | `tsc -b --noEmit` | ✔ | | | exit 0 |
| Frontend build | `npm run build` | ✔ | | | exit 0. The chunk-size warnings were already there before this phase. |
| Ruff lint / format | `ruff check .` / `ruff format --check .` | ✔ | | | 384 files formatted |
| mypy | `mypy` | ✔ | | | 283 source files, no issues |

## 2. The single backend failure

`tests/test_health.py::test_liveness` asserted that `/health/live` returns exactly
`{"status": "ok"}`. Phase 16 deliberately added the running version to that response
(`{"status": "ok", "version": …}`); the deploy smoke check uses it to confirm which release
is live. This was a stale assertion, not a product defect. The test now expects the
version field, and `tests/test_health.py` passes 6/6.

## 3. Focus areas (all included in the full backend run above)

| Area | Tests | Result |
|---|---|---|
| Tenant isolation: `test_tenant_isolation.py` (21) and Postgres RLS `test_rls.py` (10) | 31 | all passed |
| RBAC negative paths: `test_permissions.py` (59), `test_roles.py` (13), `test_roles_strength.py` (4), `test_auth_required.py` (2, every route requires auth unless reviewed) | 78 | all passed |
| Phase 16: `test_phase16_production.py` (environments, secret files, docs switch, metrics auth, worker heartbeat, pre-deploy check, error-tracking scrubbing) | 19 | all passed |
| E2E negative / role specs, for example "employees cannot use the new admin APIs", "employees cannot reach statutory data", "an employee cannot open the enterprise dashboard", "company tokens are refused" on the platform side | included in the 66 | all passed |

## 4. Migration tests

* The latest migration was round-tripped on `hrms_test`: `0036 → downgrade 0035 → upgrade 0036`.
  `alembic check` then reported no model/schema drift. The dev DB `hrms` was not downgraded.
* The pre-deploy check (`python -m app.scripts.predeploy_check --require-head`) gave
  PASS on:
  * the dev DB;
  * the DB restored in the drill;
  * the empty staging-rehearsal DB after all 36 migrations were applied from scratch.
* **No new migration was added in Phase 16.** Head is still `0036`.

## 5. Volume and background-job tests

| Test | Result |
|---|---|
| `test_statutory_volume.py` with `PAYROLL_VOLUME_EMPLOYEES=10000` | passed: 10,000 employees in 177.2 s (56/s) |
| `test_workflow_volume.py` | passed: 300 events dispatched, 300 runs in 24.3 s (12/s) |

API load results are in `phase16-performance-report.md`.

## 6. Security scans

| Scan | Result |
|---|---|
| `pip-audit` (backend requirements) | 0 known vulnerabilities |
| `npm audit --omit=dev` | first run: 1 high (react-router 8.5.0); after upgrading to 8.5.4: **0** |
| `bandit -lll` | 0 high severity. 4 lower-severity B608 (SQL string) hits in `analytics_service` were reviewed and are false positives. |
| gitleaks (with `.gitleaks.toml`) | no leaks. The 11 raw hits were reviewed as false positives: test and E2E fixtures, lockfile hashes and key-like identifiers. The allowlist is in `.gitleaks.toml`. |
| Trivy, backend image (HIGH/CRITICAL, fixable) | before: 12 HIGH (Debian packages). After the `apt-get upgrade` rebuild: **0** (Debian 13.8: 0, Python packages: 0) |
| Trivy, frontend image (HIGH/CRITICAL, fixable) | before: 71 HIGH + 1 CRITICAL (Alpine packages). After the `apk upgrade` rebuild: **0** (Alpine 3.23.4) |
| actionlint (workflows) | clean |
| promtool (alert rules) | 13 rules, SUCCESS |
| `caddy validate` (Caddyfile) | valid |

**No penetration test was performed.** No external DAST tool was run either.

## 7. Operational verifications

| Check | Result |
|---|---|
| Backup → verify → restore drill | Backup: 45.6 MB, 2,797 TOC entries, 47 s. Restore into a new DB: 22 s. Row counts identical: 133 tenants, 194 users, 60,127 employees, 4,444 audit logs. The audit hash chain verified (134 scopes). Overwriting an existing DB was refused (exit 3). A corrupted dump was detected (exit 1). |
| Staging-config rehearsal (`docker-compose.prod.yml`, `ENVIRONMENT=staging`, self-signed TLS, local ports) | Migrate from empty: PASS. Smoke checks: PASS. HTTP→HTTPS redirect (308), HSTS and CSP present, internal paths return 404 at the proxy. A company was registered, its verification e-mail arrived, it signed in, the refresh cookie was Secure + HttpOnly + SameSite=Strict. Metrics returned 401 without the token and 200 with it. Read-only root filesystem confirmed. No secrets found in 265 log lines. |
| Deploy script | `rc1 → rc2` succeeded in 53 s (including backup and migrate). A deliberately broken `rc3` was **automatically rolled back** to rc2, and the smoke checks passed afterwards (exit 5, 133 s). |
| Graceful shutdown | The worker finished its current pass, then stopped. uvicorn printed "Finished server process". About 2 s each. |

This was a **local rehearsal of the staging configuration, not a real staging
environment**. No hosted staging or production environment exists yet.

## 8. Logs

| Run | Log file |
|---|---|
| Backend full run | `%TEMP%\claude\s\151631734138\pytest_full.log` |
| E2E | `%TEMP%\claude\s\151631734138\e2e_full.log` |
| Volume tests | `vol_payroll.log`, `vol_workflow.log` |
| Trivy | `trivy-*.txt` (before the fix), `trivy2-*.txt` (after) |
| Load tests | `perf\` |

All of these are local scratch files. They are not part of the repository.
