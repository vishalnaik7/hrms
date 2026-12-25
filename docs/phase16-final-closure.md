# Phase 16 — Final Closure: Production Deployment & Enterprise Go-Live Readiness

Date: 2026-12-12 · Release candidate: `16.0.0` (`VERSION`), images tested as `16.0.0-rc1`

## 1. Status

| Status | Achieved? | Evidence |
|---|---|---|
| Engineering complete | ✅ Yes | All items in §2 are implemented. The documents are listed in §8. |
| Locally verified | ✅ Yes | Full backend suite: 1,368 passed and 1 failed. That failure was a stale assertion, now fixed; the fixed file passes 6/6. Full E2E: 66/66. Vitest: 197/197. tsc, build, ruff and mypy are clean. See `phase16-test-report.md`. |
| Staging verified | ❌ **No** | Only a **local rehearsal of the staging configuration** was done, using the production compose file, self-signed TLS and throwaway secrets. No hosted staging environment exists. |
| Production deployment ready | ❌ **No** | Blocked by external prerequisites (§5): servers or cloud, DNS and TLS, a managed DB, S3, SMTP, secrets, a staging run and a penetration test. |
| Production deployed | ❌ **No** | Nothing was deployed. **A production deployment requires your separate, explicit approval.** The production job in `deploy.yml` is also disabled until `PRODUCTION_DEPLOY_ENABLED=true` is set, and it is gated by the GitHub `production` environment. |

## 2. Completed work

**Infrastructure**
* `docker-compose.prod.yml`:
  * no published DB or Redis ports;
  * read-only containers, `cap_drop: ALL`, `no-new-privileges`;
  * Redis with a password, maxmemory and an eviction policy, and persistence off;
  * ClamAV required; S3 storage;
  * a migrate job that runs the pre-deploy checks before and after;
  * a worker healthcheck;
  * log rotation;
  * a bundled-db profile, optional.
* Environments: `development`, `test`, `staging` and `production`. Staging enforces
  the production safety rules. Mock billing and console SMS are allowed in staging only.
* Secret files: any `NAME_FILE` setting is read from a mounted secret (Docker or
  Kubernetes secrets, or files written by a secret manager). The env templates contain
  no secrets.
* Caddy edge:
  * TLS from a wildcard certificate, plus on-demand TLS for verified custom domains;
  * HTTP→HTTPS redirect, HSTS;
  * internal paths are blocked at the edge;
  * access logs are redacted (no Authorization or Cookie headers, no query strings).
* Health: `/live` reports the version, `/ready` checks each dependency, and the worker
  writes a heartbeat file.
* Graceful shutdown: uvicorn is given 30 s, and its container's stop grace is 40 s. The
  worker finishes its current pass before it stops.
* DB pool recycling. CORS and trusted hosts are validated in staging and production.

**Reliability and DR**
* `infra/backup/` contains backup, verify and restore scripts:
  * checksums and a manifest;
  * a `pg_restore --list` integrity check;
  * retention;
  * restore only into a **new** database.
* Restore drill: completed and documented.
* Migration validation: `predeploy_check` checks migration state, the app role's RLS
  posture, and settings.

**CI/CD**
* `ci.yml` was extended:
  * a migration round trip and the pre-deploy check;
  * a security job: pip-audit, npm audit, gitleaks, bandit;
  * an image build with `--pull` and a Trivy scan.
* `release.yml`: on a tag, it builds and pushes the images with an SBOM and provenance.
* `deploy.yml`: staging goes first; production needs the approval gate and is
  disabled by default.
* `infra/deploy/deploy.sh`, `rollback.sh` and `smoke.sh`: rollback is automatic when the
  smoke checks fail.

**Security**
* 12 findings (F1–F12). The fixed ones:
  * F1: react-router upgraded;
  * F2: OS packages upgraded in the images;
  * F3: CRLF in secret files;
  * F4: Caddy log filter;
  * F5: pre-deploy messages could leak input values;
  * F6: API docs are off in production;
  * F7: Referrer-Policy.
* The rest are documented. F12, the missing penetration test, is **open**.
* The Phase 13 and 15 payment boundaries are unchanged: there is no live Razorpay,
  no charges, and no reuse of the earlier credentials.

**Observability**
* `/health/metrics` in Prometheus format, behind a bearer token. It exposes the build,
  DB, Redis, connections, API traffic and latency, queue depth and age, and worker
  freshness and failures.
* `infra/monitoring/alerts.yml` holds 13 alert rules.
* Optional error tracking (Sentry SDK). It scrubs aggressively, and no PII is sent.
* SLIs, SLOs and an incident runbook are in the architecture and runbook documents.

**Performance**
* New load scenarios: `hr-ops` and `multitenant`, with per-tenant latency tables.
* A resource sampler for container CPU and memory and DB connections.
* Measured runs (see the performance report). **No 50k+ capacity claim is made.**

## 3. Files changed

**New**
* `docker-compose.prod.yml`
* `VERSION`
* `.gitleaks.toml`
* `.github/workflows/release.yml`, `.github/workflows/deploy.yml`
* `infra/backup/{backup,verify,restore}.sh`
* `infra/deploy/{deploy,rollback,smoke}.sh`
* `infra/proxy/Caddyfile`
* `infra/env/{production,staging}.env.example`, `infra/env/README.md`
* `infra/postgres/prod-init/01-extensions.sql`
* `infra/monitoring/{alerts,prometheus}.yml`
* `backend/app/core/error_tracking.py`
* `backend/app/services/metrics_service.py`
* `backend/app/scripts/{predeploy_check,worker_health}.py`
* `backend/scripts/sample_resources.py`
* `backend/tests/test_phase16_production.py`
* `docs/phase16-*.md` (9 documents)

**Modified**
* `backend/app/core/config.py`
* `backend/app/main.py`
* `backend/app/api/v1/health.py`
* `backend/app/db/session.py`
* `backend/app/scripts/{worker,seed,db_roles}.py`
* `backend/requirements.txt` (`sentry-sdk`)
* `backend/.env.example`
* `backend/Dockerfile`, `frontend/Dockerfile`
* `frontend/nginx.conf`
* `frontend/package-lock.json` (react-router 8.5.4)
* `docker-compose.yml` (dev: stop grace and worker healthcheck)
* `.github/workflows/ci.yml`
* `.gitignore`
* `backend/scripts/loadtest.py`
* `backend/tests/{test_auth_required,test_rls,test_health,test_statutory_volume}.py`

## 4. Migrations

**None added in Phase 16.** Head is still `0036`. The latest migration was round-tripped
on `hrms_test` with no drift. The dev DB `hrms` was never downgraded.

## 5. External integrations

| Integration | Credentials | Environment | Status | Blocker |
|---|---|---|---|---|
| Razorpay | not configured; the earlier keys must not be reused | none | **BLOCKED** | Rotated **test-mode** keys and a webhook secret, placed in the secret store. Live mode stays off. Any external payment operation needs your approval. |
| SMTP (production relay) | not configured | local Mailpit only | **BLOCKED** | Provider account, domain SPF, DKIM and DMARC. |
| Twilio SMS | not configured | none | **BLOCKED** | Account and sender ID / DLT registration. |
| Web Push (VAPID) | not configured | none | **BLOCKED** | Generated keys, and real devices to verify on. |
| Anthropic AI | not configured | none | **BLOCKED** | API key in the secret store. |
| S3 object storage | not configured | local MinIO only | **BLOCKED** | Bucket, IAM credentials, lifecycle and backup policy. |
| OIDC / SAML IdP | not configured | none | **BLOCKED** | A customer IdP to test against. |
| Slack / partner webhooks / connectors | not configured | none | **BLOCKED** | Workspace and partner endpoints. |
| Error tracking (Sentry-compatible) | not configured | none | **BLOCKED** | DSN. The code is ready and off when no DSN is set. |
| TLS certificates and DNS | not configured | self-signed, local only | **BLOCKED** | Domain, wildcard certificate (DNS-01) and DNS records. |
| Managed PostgreSQL with PITR | not provisioned | none | **BLOCKED** | A provider instance with PITR on. Backups were tested only against the bundled DB. |
| Hosting / servers, GitHub environments and secrets | not configured | none | **BLOCKED** | Staging and production hosts, `STAGING_*` / `PRODUCTION_*` secrets, and reviewers on the `production` environment. |

No secrets were asked for, printed or committed. There is no root `.env` on this machine.

## 6. Manual steps before go-live (owner: you or ops)

1. Provision staging and production: hosts or cloud, a managed Postgres with PITR, Redis,
   an S3 bucket, DNS, and a wildcard TLS certificate.
2. Create the secret files listed in `infra/env/README.md` in your secret manager. Never
   commit them, and never paste them into chat.
3. Configure the GitHub environments (`staging`, `production` with required reviewers) and
   their secrets. Leave `PRODUCTION_DEPLOY_ENABLED` unset until production is approved.
4. Tag `v16.0.0` so the release workflow builds and signs the images. Then deploy to
   **staging** and follow `phase16-deployment-runbook.md`.
5. On staging:
   * run the full E2E suite and the load tests from a separate machine;
   * run a backup and restore drill against the managed DB, including a PITR restore;
   * run one week of monitoring with Prometheus and alerts wired up.
6. Commission an **external penetration test** against staging (finding F12) and fix
   what it finds.
7. Configure the integrations (§5) one at a time, in test mode. Razorpay stays in test
   mode only.
8. Only then, with **your explicit approval**, run the production deployment.

## 7. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| Postgres CPU is the bottleneck: attendance records on a 50k tenant reach p95 ~837 ms, and DB CPU goes above 10 cores | Slow pages for very large tenants | Tune that query and its indexes, cap date ranges, size the DB from staging tests, consider a read replica. |
| Nothing tested on real infrastructure | Unknown network, TLS and managed-DB behaviour | Staging run (step 5). |
| No penetration test | Unknown vulnerabilities | External test before go-live. |
| Base images age | New CVEs appear | Rebuild at least weekly; Trivy in CI. |
| The full backend suite takes 3 h on this laptop | Slow feedback | CI runs on faster runners. Consider splitting the volume tests into a nightly job. |
| Payroll at scale is projected, not measured (50k ≈ 15 min, linear estimate) | A long run at payroll close | Measure on staging. A background job with progress already exists. |
| Statutory rules and F&F still await compliance sign-off (Phases 2 and 3) | Legal correctness | Compliance review before real payroll. |

## 8. Documents

* `phase16-initial-audit.md`
* `phase16-production-architecture.md`
* `phase16-security-review.md`
* `phase16-backup-disaster-recovery.md`
* `phase16-ci-cd-release.md`
* `phase16-performance-report.md`
* `phase16-test-report.md`
* `phase16-deployment-runbook.md`
* `phase16-final-closure.md`

**Phase 16 stops here. Phase 17 has not been started.**
