# Phase 16: production architecture

## 1. Topology (`docker-compose.prod.yml`)

```
Internet ──443/80──► proxy (Caddy 2.10, TLS)
                        │  wildcard cert (files) for BASE_DOMAIN + *.BASE_DOMAIN
                        │  on-demand certificates for verified custom domains (ask → /api/v1/tls/ask)
                        │  blocks /health/* and /api/v1/tls/* from the internet; HSTS; JSON access log
                        ▼
                     frontend (nginx 1.29: SPA + /api/ reverse proxy, CSP and security headers)
                        ▼
                     backend (FastAPI/uvicorn, WEB_CONCURRENCY workers, non-root uid 10001, read-only FS)
                        │            ▲
                        │            └── Prometheus scrapes http://backend:8000/health/metrics (bearer token)
                        ├──► PostgreSQL 17 (managed, recommended; or bundled-db profile)
                        ├──► Redis 7.4 (password, no persistence, maxmemory + volatile-lru)
                        ├──► ClamAV (clamd 3310)
                        └──► S3 / S3-compatible object storage, SMTP relay, providers (outbound)
                     worker (same image: imports, payroll, workflows, integrations, retention, billing)
                     migrate (one-off: pre-deploy check → alembic upgrade → db_roles → check at head)
                     backup (bundled-db profile: pg_dump every BACKUP_INTERVAL_SECONDS)
```

Only the proxy publishes ports. Unlike the development compose, nothing else is published: no database, Redis, API, MinIO or Mailpit ports.

## 2. Environments

| Setting | development | test | staging | production |
|---|---|---|---|---|
| Compose file | `docker-compose.yml` | pytest / CI | `docker-compose.prod.yml` + `infra/env/staging.env` | `docker-compose.prod.yml` + `infra/env/production.env` |
| Production validators (`Settings._check_production`) | off | off | **on** | **on** |
| Payment simulator (`BILLING_PROVIDER=mock`) | allowed | allowed | allowed (staging can never charge) | **refused** |
| Console SMS | allowed | allowed | allowed | **refused** |
| Razorpay live mode | refused | refused | refused | refused (needs explicit approval and a code change) |
| API docs | on | on | off unless `API_DOCS_ENABLED=true` | off unless `API_DOCS_ENABLED=true` |
| Seeded platform owner with the demo password | yes | – | **no** | **no** |

In staging and production, start-up fails unless all of the following hold:
- `JWT_SECRET` and `SECRETS_ENCRYPTION_KEY` are random values of 32 or more characters;
- `COOKIE_SECURE=true`, https links, and real domains;
- `CORS_ORIGINS` lists https origins only;
- the restricted app role `APP_DATABASE_URL` is set, with no development passwords;
- `STORAGE_BACKEND=s3` and `DOCUMENT_SCANNER=clamav`;
- no simulated e-signature provider;
- no private-network outbound calls;
- `METRICS_TOKEN`, when set, is at least 24 characters.

## 3. Configuration and secrets

- Non-secret settings come from `infra/env/<env>.env`. The templates `*.env.example` are in git; the copies are git-ignored.
- Secrets are files in `SECRETS_DIR`, outside the repository, mounted read-only at `/run/secrets`. The app reads `NAME_FILE` for any setting `NAME` (`app/core/config.py::load_secret_files`). An explicit `NAME` wins, and an unreadable file stops start-up without printing a value. `APP_DB_PASSWORD_FILE` is read by `app.scripts.db_roles`.
- The `NAME_FILE` convention is the secret-manager integration point: a Kubernetes Secret or CSI driver, Vault Agent, or a sync from AWS / GCP / Azure secret managers. See `infra/env/README.md`.

## 4. Runtime hardening

| Item | Setting |
|---|---|
| Containers | Backend and worker run as uid 10001 with a read-only root filesystem, a `/tmp` tmpfs, `no-new-privileges` and `cap_drop: ALL`. Redis has a read-only filesystem. Logs are json-file, 20 MB × 10. |
| Graceful shutdown | API: `uvicorn --timeout-graceful-shutdown 30`, `stop_grace_period: 40s`. Worker: SIGTERM finishes the current pass, `stop_grace_period: 75s`. |
| Health | Proxy → frontend → backend `/health/ready` (503 only if PostgreSQL is down).<br>Worker: a heartbeat file written every loop iteration, checked by `python -m app.scripts.worker_health` (unhealthy after 900 s, configurable). |
| DB pool | `DB_POOL_SIZE` and `DB_MAX_OVERFLOW` per process, `pool_pre_ping`, and `DB_POOL_RECYCLE_SECONDS=1800` (safe behind PgBouncer or provider idle timeouts). Connection budget: `(API containers × WEB_CONCURRENCY + workers) × (pool + overflow) < max_connections`. |
| Redis | Password (`--requirepass` from a secret), no RDB/AOF (rate-limit counters and caches only), `maxmemory` + `volatile-lru`, protected mode. |
| Trusted hosts | Tenant resolution answers 404 for unknown `Host` headers. `FORWARDED_ALLOW_IPS` trusts forwarded headers only from the Docker network. |
| CORS | Explicit https list, validated. |
| TLS | Caddy, TLS 1.2+ (Caddy default), HSTS for one year with includeSubDomains, HTTP→HTTPS redirect with 308. The API also sends HSTS when `COOKIE_SECURE`. |
| Releases | `APP_VERSION` build argument, baked into the image label and environment. Reported by `/health/live`, by the `hrms_build_info` metric and in the start-up log. |

## 5. Observability

| Need | Implementation |
|---|---|
| Structured logs | JSON on stdout, one line per event (`app/core/logging.py`), including `request_id`. Statement text appears without parameters (slow-query log). Caddy's access log drops query strings, `Authorization`, `Cookie` and `Set-Cookie`. |
| Correlation | `X-Request-ID` is accepted (up to 64 characters) or generated. It is passed by nginx, returned on every response, and included in error bodies and error-tracking tags. |
| Error tracking | `ERROR_TRACKING_DSN` (Sentry-compatible), off by default. Events are reduced to exception type and message, code frames, method and path. There are no bodies, query strings, headers, cookies, users, breadcrumbs, local variables or SQL parameters (`app/core/error_tracking.py`). |
| Metrics | `GET /health/metrics` (Prometheus text) behind `METRICS_TOKEN`:<br>- build info; DB up, connections by state, max connections and size; Redis up;<br>- API requests by status class, mean and max latency over 5 minutes;<br>- queue depth and oldest age for 7 queues;<br>- per-job worker last-success age, failures in the last hour and mean duration.<br>All values are platform-wide aggregates, with no company or personal labels. |
| Alerts | `infra/monitoring/alerts.yml`: 13 rules, validated with `promtool`. Scrape config in `infra/monitoring/prometheus.yml`. |
| Dashboards | Phase 15 company **Operations** and platform **Operations** pages for people. Prometheus or Grafana on the metrics above for on-call. |

### Service-level indicators (proposed objectives, to confirm with real traffic)

| SLI | Source | Objective |
|---|---|---|
| Availability: share of API requests without 5xx | `hrms:api_server_error_ratio_5m` | 99.5 % over 30 days |
| Latency: mean API latency | `hrms_api_request_avg_ms_5m` | < 500 ms on 95 % of 5-minute windows |
| Background freshness: periodic pass age | `hrms_worker_last_success_age_seconds{job="periodic"}` | < 30 minutes, 99 % of the time |
| Notification delay | `hrms_queue_oldest_age_seconds{queue="notification_email"}` | < 15 minutes, 99 % of the time |

`api_metrics` keeps per-minute sums and maxima, not histograms, so a true p95 SLI needs proxy access-log analysis or a histogram exporter. That is a known limitation.

## 6. Scaling notes (not a capacity claim)

The API is stateless and scales horizontally behind the proxy. Workers can run several replicas: imports and runs are claimed with `SKIP LOCKED`, and periodic passes take advisory locks. The measured local figures and their limits are in `docs/phase16-performance-report.md`. No figure in this repository is a production capacity guarantee.
