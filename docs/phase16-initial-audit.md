# Phase 16: initial audit (production deployment and go-live readiness)

Date: 12 Dec 2026. This audit was done before any Phase 16 change. It is based on reading the repository and probing the running local stack: Docker Compose on ports 5434 and 8081, dev DB at migration `0036`.

Classification:
- **Done**: already implemented.
- **Partial**: partially implemented.
- **Missing**: not implemented.
- **Blocked**: blocked by an external dependency.

## 0. What exists today (evidence)

| Area | Evidence |
|---|---|
| Stack | FastAPI + SQLAlchemy 2 + Alembic (`backend/`), React/TS + Vite (`frontend/`), PostgreSQL 17 (pgvector), Redis 7.4, MinIO (dev), ClamAV, Mailpit (dev). |
| Compose | One `docker-compose.yml` for development: `db`, `redis`, `mailpit`, `minio`, `clamav`, `migrate`, `backend`, `worker`, `frontend`. |
| Migrations | 36 Alembic revisions. Dev DB is at `0036`. CI runs `alembic upgrade head` and `alembic check`. |
| Data on the dev DB | 133 tenants, including `loadtest` (50,001 employees), `acme` (10,095) and `globex` (31). |
| CI | `.github/workflows/ci.yml` with three jobs:<br>- backend: ruff, ruff format, mypy, migrations and check, pytest;<br>- frontend: tsc, vitest, build;<br>- e2e: Playwright against uvicorn plus `vite preview`. |
| Repository | **Not a git repository** locally, so the GitHub workflow cannot be run from here. |
| Secrets | Git-ignored root `.env`, which compose reads. It does **not exist** on this machine today, so no provider credentials are configured. `backend/.env.example` exists. |

## 1. Infrastructure

| Item | Status | Finding |
|---|---|---|
| Production Docker configuration | **Partial** | The images exist: backend `python:3.12-slim` running as a non-root user, frontend nginx multi-stage. There is **no production compose or override**. The dev compose has these problems:<br>- it publishes DB, Redis and API ports to all interfaces;<br>- it ships Mailpit, frozen MinIO, dev passwords and `ENVIRONMENT=development`. |
| Separate dev / staging / production | **Partial** | `ENVIRONMENT` accepts only `development \| test \| production`. **No `staging`**, and no per-environment env templates. |
| Secure environment configuration | **Done** (mostly) | `Settings._check_production` refuses all of these in production:<br>- dev JWT and encryption keys; `COOKIE_SECURE=false`; http links; localhost domains;<br>- mock billing, console e-mail or SMS, simulated e-sign; `DOCUMENT_SCANNER=none`;<br>- local storage; an owner-role app URL; dev DB passwords; non-https CORS;<br>- live Razorpay mode or non-test keys. |
| Secret-manager integration | **Missing** | Secrets come only from environment variables. There is no `*_FILE` convention for Docker or Kubernetes secrets and no documented secret-manager mapping. |
| HTTPS / TLS | **Partial** | HSTS is sent by the API when `COOKIE_SECURE=true`. A TLS-status endpoint exists for custom domains (Phase 9). There is **no TLS-terminating proxy configuration**: the nginx listens on :80 only. |
| Reverse proxy | **Partial** | The frontend nginx proxies `/api/` and sets security headers and CSP. Two gaps:<br>- the `location /` block overrides the server headers and drops `Referrer-Policy`;<br>- there is no HSTS at the edge. |
| Health / readiness | **Done** | `/health/live`; `/health/ready` checks the DB (503) and degrades on Redis, storage or scanner. Compose has healthchecks for db, redis, minio, clamav, backend and frontend. |
| Graceful shutdown | **Partial** | The worker handles SIGTERM, with `stop_grace_period: 75s`. The API relies on uvicorn defaults: no `--timeout-graceful-shutdown` and no compose stop grace period. |
| Worker health monitoring | **Partial** | Phase 15 `worker_job_runs` and the platform "stale" warning exist. The worker container has **no healthcheck**, so a hung worker shows as "Up". |
| DB connection pooling | **Done** | `pool_size`, `max_overflow`, `pool_timeout` and `pool_pre_ping` are set; compose sizes them per worker process. There is no `pool_recycle` (wanted behind PgBouncer or a cloud load balancer). |
| Redis production config | **Missing** | Dev Redis runs with no password, no memory limit or eviction policy, and is published on 6379. |
| CORS / trusted hosts | **Done** | CORS is an explicit list, validated in production. Unknown `Host` headers get 404 from tenant resolution (probe: `evil.example.com`, 404). |
| API docs exposure | **Partial** | `/api/docs` and `/api/v1/openapi.json` are public in every environment (probe: 200). |

## 2. Database reliability and disaster recovery

| Item | Status | Finding |
|---|---|---|
| Automated backup | **Missing** | `docs/production-readiness.md` §11 describes `pg_dump -Fc` as the owner role. There is **no script, schedule or service**. |
| PITR readiness | **Missing** | Not configured or documented beyond one sentence. It needs managed Postgres or WAL archiving. |
| Restore procedure | **Partial** | It is described in prose, and the document says the "drill has **not** been performed". |
| Migration pre-deploy validation | **Partial** | CI runs `alembic check`. No pre-deploy script checks the target DB:<br>- current vs head revision;<br>- app role still NOBYPASSRLS;<br>- RLS enabled. |
| Rollback strategy | **Partial** | Phase 11 and earlier guides list per-migration downgrade notes. There is no single policy. |
| Backup retention / integrity checks | **Missing** | |

## 3. CI/CD and release management

| Item | Status | Finding |
|---|---|---|
| Backend tests, lint, types | **Done** | CI `backend` job. |
| Frontend tests, types, build | **Done** | CI `frontend` job. |
| E2E | **Done** | CI `e2e` job, 500-employee seed. |
| Migration validation | **Partial** | Upgrade and `alembic check` run in CI. There is no downgrade/upgrade round trip in CI; it has only been done manually. |
| Security / dependency scanning | **Missing** | No pip-audit, npm audit, secret scan or image scan. |
| Docker image build validation | **Missing** | CI never builds the Dockerfiles. |
| Staging deployment pipeline | **Missing** | |
| Production approval gate | **Missing** | |
| Release versioning | **Missing** | The API reports a hard-coded `version="1.0.0"`. There is no build or version identifier in images or responses. |
| Rollback procedure | **Partial** | Per-phase notes only. |

## 4. Security

| Item | Status | Finding |
|---|---|---|
| Tenant isolation / RLS | **Done** | `hrms_app` has NOBYPASSRLS. Policies come from 0011 onwards. Covered by `test_rls.py` and `test_auth_required.py`. |
| Authentication / sessions | **Done** | Argon2, 15-minute access JWT, HttpOnly SameSite=Strict refresh cookie, login and registration rate limits, MFA (TOTP/OTP), SSO (OIDC SSRF hardening, SAML). |
| RBAC | **Done** | Permission catalogue and per-route dependencies, with negative tests in many suites. |
| Rate limiting | **Done** | Phase 15 general limit plus per-endpoint limits, stored in Redis. |
| CSRF / XSS / injection | **Done** | Bearer tokens in headers. Refresh needs `X-Requested-With` plus SameSite=Strict. React escaping and CSP. ORM-bound parameters. CSV formula escaping (`csv_safe`). |
| File upload validation | **Done** | Body-size middleware, per-type limits, content checks, ClamAV fail-closed. |
| Malware scanning | **Done** (local) | ClamAV container, required in production. |
| Secrets exposure checks | **Partial** | Secrets are encrypted at rest (`SECRETS_ENCRYPTION_KEY`), with logging-key tests. There is **no automated secret scan** of the repository. |
| Audit log integrity | **Done** | Phase 15: hash-chain seals, insert-only grants, guarded purge. |
| Webhook signatures | **Done** | Razorpay, mock, outbound HMAC, inbound integration secrets, Twilio. All tested. |
| Dependency vulnerabilities | **Missing** | Never scanned. |
| Container security | **Partial** | The backend runs as non-root. The frontend nginx runs its master as root. There is no image scan, and dev images (frozen MinIO) are documented as dev-only. |
| Security headers | **Partial** | The API sets nosniff, frame DENY, referrer, permissions, and HSTS when secure. nginx sets CSP but drops `Referrer-Policy` on `/`. |
| Penetration test | **Not performed** | No external pentest has ever been done. |

## 5. Observability

| Item | Status | Finding |
|---|---|---|
| Structured logs | **Done** | JSON formatter with request id, without parameters. |
| Correlation / request IDs | **Done** | `X-Request-ID` is accepted (up to 64 characters) or generated, then returned and included in error bodies. Worker passes have no correlation id. |
| Error tracking integration | **Missing** | No Sentry or similar hook. |
| API latency / error metrics | **Partial** | Phase 15 `api_metrics` (per minute, per route), shown on the operations dashboards. There is **no machine-readable metrics endpoint** for Prometheus or alerting. |
| Worker queue monitoring | **Partial** | Job runs are visible in the platform console. Queue depths (outbox, deliveries, notifications, imports, payroll runs) are not exported. |
| DB health monitoring | **Partial** | Readiness only. No connection counts or sizes exposed. |
| Alert rules | **Missing** | |
| SLIs / SLOs | **Missing** | |
| Operational dashboards | **Done** | Phase 15 company operations and platform operations pages. |
| Incident response runbook | **Partial** | Phase 15 incident banners exist. There is no runbook document. |

## 6. Performance

| Item | Status | Finding |
|---|---|---|
| Load-test tool | **Partial** | `backend/scripts/loadtest.py` has scenarios `reads`, `reports`, `enterprise`, `operations` and `auth`. It has **no scenarios for attendance, leave, payroll, background jobs or multi-tenant mixes**, and no CPU, memory or DB-connection sampling. |
| Earlier measurements | **Done** (reference only) | `docs/load-test-50k.md`: 50,001-employee tenant, reads and reports, single laptop. |

## 7. Regression testing

| Suite | Last known result |
|---|---|
| Backend | 1350 passed (Phase 15). |
| Vitest | 197 passed. |
| Playwright | Phase 15 ran only 3 + 35 tests. The **full suite has not been run since Phase 1** (59/59) and Phase 2 (61). |

## 8. Third-party integrations: all **Blocked**

Blocked because no credentials or provider accounts are configured on this machine. There is no root `.env`.

| Integration | Needs |
|---|---|
| Razorpay | Rotated test keys and webhook secret; a public tunnel for webhooks. |
| SMTP provider | Production mail relay. |
| Twilio SMS | Account SID, token, sender. |
| Web Push | VAPID keys. Can be generated locally, but needs real devices to verify. |
| Anthropic AI | API key. |
| S3 | Production bucket and credentials. |
| OIDC/SAML IdP | Customer IdP. |
| Slack / partner webhooks / vendor connectors | Workspace or endpoints. |
| Error tracking | DSN. |
| TLS | Certificates and DNS. |

## 9. Priorities for Phase 16 implementation

1. Production compose override:
   - no published data ports;
   - Redis with password, eviction and persistence choice;
   - TLS reverse proxy;
   - a staging environment value;
   - secret files (`*_FILE`);
   - API docs switch;
   - a worker healthcheck through a heartbeat;
   - an API graceful-shutdown timeout.
2. Backup and restore scripts with checksums, integrity check and retention. Run a local restore drill.
3. A pre-deploy validation script covering migration state, the role's RLS posture and settings.
4. A metrics endpoint (token-protected) exposing API, queue, worker and DB numbers; Prometheus alert rules; SLIs; optional error tracking.
5. CI:
   - dependency and secret scanning; image builds; a migration round trip;
   - a release workflow; staging and production deploy workflows, with production disabled and behind an approval gate.
6. Load-test scenarios for attendance, leave, payroll and multi-tenant mixes, with resource sampling. Then a measured run against the 50,001-employee tenant.
7. Run the full regression: pytest, vitest, tsc, ruff, mypy, build, and **full** Playwright.
8. Write the Phase 16 documents.
