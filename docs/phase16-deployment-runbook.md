# Phase 16: deployment runbook

> **Production deployment requires the owner's separate, explicit approval.** Nothing in this repository deploys to production by itself:
> - `deploy.yml` needs `PRODUCTION_DEPLOY_ENABLED=true` and an environment reviewer;
> - `deploy.sh production` needs `PRODUCTION_DEPLOY_APPROVED=yes`.

## 1. Prerequisites

| Item | Requirement |
|---|---|
| Host | Linux with Docker Engine 27+ and the Compose plugin v2.24+. Recommended start: 4 vCPU, 16 GB RAM per host. This is not a sizing guarantee; see the performance report. |
| Database | Managed PostgreSQL 17 with the `pg_trgm` and `vector` extensions, automated backups and PITR. Or the `bundled-db` profile, for small single-host installs. |
| Object storage | S3 bucket (versioning on) and credentials limited to that bucket. |
| Mail | SMTP relay with SPF, DKIM and DMARC for the sending domain. |
| DNS | `BASE_DOMAIN`, `*.BASE_DOMAIN` and `admin.BASE_DOMAIN` → host. |
| TLS | Wildcard certificate for `BASE_DOMAIN` + `*.BASE_DOMAIN` (DNS-01). Ports 80 and 443 open. |
| Secrets | `SECRETS_DIR` populated as in `infra/env/README.md`. Generate secrets on the host; never paste them into chat or tickets. |
| Monitoring | Prometheus with `infra/monitoring/prometheus.yml` and `alerts.yml`, on the same network as `backend`. Alertmanager routes for `page` and `ticket`. |
| Approvals | Staging sign-off (§5). For production: the owner's written approval and a reviewer on the GitHub `production` environment. |

## 2. First-time setup (per environment)

```bash
sudo mkdir -p /opt/connecthive && cd /opt/connecthive
git clone <repo> . && git checkout v16.0.0
cp infra/env/staging.env.example infra/env/staging.env   # edit: domains, SMTP, S3, IMAGE_REGISTRY, SECRETS_DIR
sudo install -d -m 0750 -g 10001 /etc/connecthive-staging/secrets   # then create each secret file (README)
docker compose -f docker-compose.prod.yml --env-file infra/env/staging.env config --quiet   # must print nothing
```

On a managed database:
- Create the owner role `hrms` (not a superuser if the provider allows it), the database `hrms`, and the extensions.
- Migration `0011` creates `hrms_app` itself.

## 3. Deploy (each release)

```bash
cd /opt/connecthive && git fetch --tags && git checkout vX.Y.Z
# managed DB: take a provider snapshot first, then:
SNAPSHOT_CONFIRMED=yes sh infra/deploy/deploy.sh staging vX.Y.Z
# production, only after explicit approval:
PRODUCTION_DEPLOY_APPROVED=yes SNAPSHOT_CONFIRMED=yes sh infra/deploy/deploy.sh production vX.Y.Z
```

`deploy.sh` does the following and stops on the first failure:
1. `config --quiet`;
2. pulls the images, or `DEPLOY_LOCAL_IMAGES=yes` for pre-built local images;
3. backs up the bundled database, or requires the snapshot confirmation;
4. runs the one-off `migrate` job:
   - `predeploy_check`, which lists pending revisions;
   - `alembic upgrade head`;
   - `db_roles`;
   - `predeploy_check --require-head`;
5. `up -d`;
6. `smoke.sh`.

If step 5 or 6 fails, it rolls back to the previous images and exits 5.

Expected output ends with `SMOKE PASS` and `[deploy …] deployed vX.Y.Z`. The local rehearsal took 53 s.

## 4. Smoke checks (automatic) and manual verification

`infra/deploy/smoke.sh` checks:
- `/health/live` returns the expected version;
- `/health/ready` reports the database ok;
- an unknown host is refused;
- the API docs are off (production);
- the worker heartbeat is fresh;
- https through the proxy works, when `SMOKE_PUBLIC_HOST` is set.

Manual checks after each production deploy (about 10 minutes):
1. `curl -sI https://admin.BASE_DOMAIN/` shows `strict-transport-security`, a CSP and no `Server` header.
2. Sign in to a test company. Check:
   - the dashboard;
   - the employee list;
   - attendance today;
   - one leave request;
   - payroll run list (no calculation on production data unless planned);
   - Audit → Verify integrity is **intact**.
3. Platform console → Operations: the worker is not stale and there are no new failed jobs.
4. Prometheus: target `connecthive-api` is up, no firing alerts, and `hrms_build_info{version="vX.Y.Z"}`.
5. Upload and download a test document: the scan should move it from pending to clean. This proves S3 and ClamAV.

## 5. Staging sign-off checklist (before any production request)

- [ ] The full CI pipeline passes on the release tag (GitHub).
- [ ] Deploy to staging passes, including smoke checks.
- [ ] A restore drill on staging infrastructure, from the staging backup or provider snapshot (DR doc §4).
- [ ] Load test against staging with production-like data volume (performance report §5).
- [ ] Every external provider needed at launch is verified with real credentials (test report §8). Unverified ones stay off.
- [ ] Alerts are delivered end to end: stop the worker on staging and expect `HrmsWorkerStalled`.
- [ ] Rollback rehearsal on staging: `rollback.sh staging <previous>`.
- [ ] The owner's written go-live approval.

## 6. Rollback

```bash
sh infra/deploy/rollback.sh production            # previous version from .deploy/production.previous
sh infra/deploy/rollback.sh production v16.0.0    # or a named version
```

- **Schema.** Migrations are not downgraded automatically. If the failed release added a migration that the previous code cannot work with, follow that migration's downgrade notes:
  1. export the affected data;
  2. run `docker compose ... run --rm --entrypoint alembic migrate downgrade <rev>`;
  3. run `rollback.sh`.
- **Data damage.** Restore into a new database and repoint (DR doc §4). Writes made after the restore point are lost; announce this.

## 7. Incident response

Severity levels:
- **SEV1:** outage or suspected data exposure. Page immediately.
- **SEV2:** a major feature is down or degraded for many companies.
- **SEV3:** limited impact.

1. **Acknowledge** the alert and open an incident record (time, symptoms, alert names).
2. **Communicate.** Platform console → Incidents → create (Phase 15); companies see the banner. Update at least every 30 minutes for SEV1 and SEV2.
3. **Diagnose** using the per-alert steps below. Logs: `docker compose -f docker-compose.prod.yml --env-file … logs --since 30m backend worker proxy`. Search by `request_id` from user reports, since error responses include it.
4. **Mitigate.** Rollback (§6), scale, or disable the feature (Platform → Feature switches).
5. **Resolve.** Close the incident banner, then write a post-incident review within 5 working days: timeline, cause, actions.
6. **Suspected data exposure:**
   - preserve the logs;
   - do not delete audit rows;
   - run Audit → Verify integrity;
   - rotate the affected secrets (`infra/env/README.md`);
   - follow the legal notification duties for your jurisdiction (for example India's DPDP Act) with the data-protection officer.

### incident-api-down
`HrmsApiDown`, or users see 502/504.

Check the following in order:
1. `docker compose ps`: is the backend healthy?
2. `logs backend`: start-up validation errors name the failing setting.
3. Proxy logs.
4. Recent deploy? Then roll back.

### incident-database
`HrmsDatabaseDown`.
- Check the provider console: failover, storage full, connection limit.
- `hrms_db_connections` against max: if saturated, reduce `WEB_CONCURRENCY` or the pool size, or add PgBouncer.
- `/health/ready` returns 503 until the database answers.

### incident-errors
`HrmsApiServerErrors`.
- Group 5xx responses by route: platform Operations page → API errors, or the logs with `"status": 5`.
- Correlate with the error-tracking events (if `ERROR_TRACKING_DSN` is set) and the last deploy.

### incident-worker
`HrmsWorkerStalled` or `HrmsQueueBacklog`.
- `docker compose ps worker`: the healthcheck restarts a hung worker.
- `logs worker`: look for "pass failed".
- Platform Operations → recent failures.
- Work is idempotent (`SKIP LOCKED`), so restarting is safe.

## 8. Environment variables added in Phase 16

| Variable | Default | Meaning |
|---|---|---|
| `ENVIRONMENT=staging` | – | Production checks, but the payment simulator and console SMS are allowed. |
| `APP_VERSION` | `dev` | Release identifier, shown by `/health/live` and metrics. |
| `API_DOCS_ENABLED` | unset | Unset means on in dev/test and off in staging/production. |
| `METRICS_TOKEN` | empty | Enables `/health/metrics` (bearer). At least 24 characters in production. |
| `ERROR_TRACKING_DSN`, `ERROR_TRACKING_SAMPLE_RATE` | empty, 1.0 | Sentry-compatible error tracking (scrubbed). |
| `DB_POOL_RECYCLE_SECONDS` | 1800 | Recycle pooled connections. |
| `NAME_FILE` (any setting), `APP_DB_PASSWORD_FILE` | – | Read secrets from files. |
| `WORKER_HEARTBEAT_FILE`, `WORKER_HEARTBEAT_MAX_AGE` | temp dir, 900 | Worker healthcheck. |
| `ESIGNATURE_PROVIDERS=[]` | `["simulated"]` | **Must be set** in staging/production: the default simulated provider is refused there. |
