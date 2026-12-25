# Master project health audit

**Date:** 2026-12-14
**Release:** Phase 19, migration 0044
**Type:** read-only audit. No source code, schema, data, dependency, environment or deployment was changed. The only writes are the seven documents listed in §9.

## 1. Overall health

| Dimension | Verdict | Basis |
|---|---|---|
| Code quality gates | **Good** | ruff and format clean, mypy clean (342 files), tsc clean |
| Automated tests | **Good, with one red test** | Backend 1506 passed / 7 skipped / 0 failed. Vitest 267/268 (one timing-sensitive test, TD-12). |
| Tenant isolation | **Strong** | Two layers; RLS on all 282 `tenant_id` tables; restricted DB role (verified by SQL) |
| Security controls | **Good, 2 High findings** | SEC-01 (no platform MFA), SEC-02 (no key rotation). No Critical findings. |
| Feature breadth | **Broad** | 92 capabilities: 60 COMPLETE, 8 PARTIAL, 10 BLOCKED, 2 UNVERIFIED, 12 MISSING |
| Production readiness | **Not ready** | Never deployed; no staging, pentest, CI evidence, alert routing, PITR or provider credentials |
| Technical debt | **Moderate** | FK indexes, bundle at its limit, untyped responses, no lint or coverage |

**In one sentence:** the application code is in good shape and well tested locally, but the system has never run outside a developer machine, and two security gaps must be closed before it does.

## 2. Architecture as implemented

**Backend** (`backend/app`, 109,880 lines)
- 63 routers in `api/v1`, with 710 routes, all mounted in `main.py`.
- 118 service modules, every one referenced.
- 38 model modules.
- `core/`: config with a production guard, permissions (790 lines), security, secrets, logging, Redis.
- `db/rls.py`: scoped sessions.
- `tenancy/`: host resolution.
- Feature packages `statutory/`, `settlement/`, `billing/`.
- Integration adapters in `integrations/`, including `safe_http` for SSRF.

**Database**
- PostgreSQL 17; 45 Alembic revisions, 0001–0044.
- Dev DB: 304 tables, 289 with RLS, 1,003 foreign keys.

**Workers**
- One polling process, `scripts/worker.py`. A periodic pass runs under an advisory lock; 23 modules use `SKIP LOCKED` or advisory locks.
- Jobs: billing, imports, payroll calculation, arrears, reports, resume parsing, file scans, workflows, integration deliveries, biometric events, ATS events, and others.

**Frontend** (`frontend/src`, 56,124 lines)
- 170 routes; feature folders per domain.
- PWA: manifest, service worker, offline page.
- Main chunk 599 kB.

**Infrastructure**
- `docker-compose.yml` (dev) and `docker-compose.prod.yml`: Caddy, read-only, `cap_drop`, `*_FILE` secrets.
- `infra/`: backup, restore, verify; deploy, rollback, smoke; Prometheus rules; env examples.
- `.github/workflows`: ci, release, deploy.

## 3. Implemented vs documentation-only

| Item | Documented as | Actually |
|---|---|---|
| CI security gates (pip-audit, npm audit, gitleaks, bandit, Trivy) | Present (Phase 16) | Defined in `ci.yml`, **never run**: the folder is not a git repository |
| Monitoring and alerting | 13 alert rules (Phase 16) | Rules exist; **no Alertmanager or receiver**, and no Prometheus in the prod compose file |
| PITR, RPO ≤ 5 min | DR doc, "managed DB recommended" | **Not configured** for the bundled DB (daily dumps, RPO ≤ 24 h) |
| Staging rehearsal | Phase 16 "local staging-config rehearsal" | A local rehearsal only; no staging host |
| E-signature | Strength-plan feature `strength.esignature` (implemented=true) | Simulated adapter only, refused in production. **BLOCKED** for real use. |
| Catalogue features with implemented=false | Shown in plans | Honestly labelled "Coming soon" in pricing, subscription and workflow UI. **MISSING** in code. |
| FK indexes | Phase 1 migration 0033 "FK indexes" | Covered the FKs of that time; **433 FKs** now lack a leading index |
| Vitest 268/268 | Phase 19 record | Not reproducible today: 267/268 in both audit runs (TD-12) |

Everything else checked matched its documentation. That covers RLS, audit append-only, MFA storage, refresh-token reuse detection, the production config guard, SSRF guard, CSP, and maker-checker flows.

## 4. Feature verification

See [phase1-19-feature-consolidated-matrix.md](phase1-19-feature-consolidated-matrix.md). The Phase 19 final status (16 COMPLETE, 4 PARTIAL, 0 NOT STARTED) is unchanged.

## 5. Phase 19 remaining gaps

The gaps split into code gaps and external-dependency gaps.

| Gap | Kind | Detail |
|---|---|---|
| Biometric vendor integrations (ZKTeco, eSSL, Matrix) | **External** | Adapters listed, refused with `provider_not_connected`. Needs vendor docs and hardware or a sandbox. |
| Job board integrations (LinkedIn, Indeed, Naukri, Monster) | **External** | Need commercial agreements and API credentials |
| ATS vendor integrations (Greenhouse, Lever, Workable, Zoho Recruit) | **External** | Need vendor accounts |
| Live image OCR | **External** (+ small code) | The `ReceiptReader` interface exists; needs a provider, a DPA and credentials, then one adapter class |
| Platform-console MFA | **Code** | Not implemented (SEC-01), roadmap P0-1 |
| Bank salary file validation | **External** | Generic layouts are not checked against any bank's specification |
| GL accounting import validation | **External** | CSV not imported into any accounting product |
| Bank-file E2E with an approved payroll run | **Code (test data)** | The demo data has no approved run; needs an E2E seed (P1-8) |
| External security testing | **External** | No pentest or DAST (SEC-08) |
| Staging and production readiness | **External** + code | Infrastructure is external; alert routing, key rotation and session revocation are code (P0-2, P1-3, P1-4) |

## 6. Security, production readiness, technical debt

- [enterprise-security-audit.md](enterprise-security-audit.md): 9 findings (0 Critical, 2 High, 3 Medium, 2 Low, 2 Info) and 20 verified controls.
- [production-readiness-audit.md](production-readiness-audit.md): 21 items and 9 go-live blockers.
- [technical-debt-register.md](technical-debt-register.md): 18 items.

## 7. Recommendations

See [phase20-recommendation-roadmap.md](phase20-recommendation-roadmap.md). In brief:
- **P0:** platform MFA; key versioning and rotation.
- **P1:**
  - staging and pentest, plus repository and CI (external track);
  - alert routing and logs;
  - session-bound access tokens;
  - MFA rate-limit tuning;
  - opening-balance imports;
  - FK index sweep;
  - reliable finance E2E.
- **P2:** tenant API keys, goal approval, frontend health, typed APIs, SCIM, shift swap.

## 8. Tests executed during this audit

All runs on 2026-12-14, on the local machine. They exercised the test database `hrms_test` and the frontend; the dev DB `hrms` was only read.

| Command | Result | Duration |
|---|---|---|
| `pytest` (full backend suite, `-o faulthandler_timeout=900`) | **1506 passed, 7 skipped, 0 failed**, 71 warnings. The skips are `test_scanning.py`, which needs ClamAV. | 20 min 29 s (vitest ran in parallel for part of it) |
| `npx vitest run` (full, run 1, in parallel with pytest) | **267 passed, 1 failed** (268). Failed: `phase19-finance > BankFilesPage > shows only masked accounts…` | 92.7 s |
| `npx vitest run phase19-finance` × 3 (isolated) | **7/7 passed** each time | — |
| `npx vitest run` (full, run 2, no parallel load) | **267 passed, 1 failed**, the same test | — |
| `npx tsc -b --noEmit` | clean (exit 0) | — |
| `ruff check app tests` | All checks passed | — |
| `ruff format --check app tests` | 467 files already formatted | — |
| `mypy app` | no issues, 342 source files | — |

**Read-only SQL** against dev DB `hrms`:
- `alembic_version` = 0044;
- RLS and table counts;
- `pg_roles` (`hrms_app`: no superuser, no BYPASSRLS);
- `has_table_privilege` on `audit_logs` and `audit_seals`;
- the FK index catalogue query;
- the feature catalogue and plan mapping.

**Not executed:**
- E2E (Playwright). The last results are in `phase19-batch4-test-report.md`; it was not re-run, because it writes to demo data.
- Load tests.
- Dependency CVE audits (need network installs).
- Live provider checks.

## 9. Files written by this audit

**Created:**
- `docs/master-project-health-audit.md`
- `docs/phase1-19-feature-consolidated-matrix.md`
- `docs/enterprise-security-audit.md`
- `docs/production-readiness-audit.md`
- `docs/technical-debt-register.md`
- `docs/phase20-recommendation-roadmap.md`
- `docs/master-project-handover.md`

None of these existed before. No other file was created or modified.
