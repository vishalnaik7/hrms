# Phase 16: security review

Date: 12 Dec 2026. Scope: production hardening and everything added in Phase 16, plus automated scans of the whole codebase and images.

> **No penetration test was performed.** This review consists of:
> - code review;
> - automated scans: pip-audit, npm audit, bandit, gitleaks, Trivy;
> - the existing security regression tests;
> - checks against a locally running production-configured stack.
>
> An external penetration test is still needed before go-live.

## 1. Automated scans (executed)

| Scan | Tool | Result |
|---|---|---|
| Python dependencies | `pip-audit -r backend/requirements.txt` | **No known vulnerabilities found.** |
| Frontend dependencies | `npm audit` (all and `--omit=dev`) | **1 high** at first: `react-router` 8.5.0, GHSA-2rq8-3rm6-2w8f (SSR DoS) and GHSA-qhgm-jj2j-75wj (turbo-stream prototype pollution). **Fixed** by upgrading to 8.5.4 (`npm audit fix`, lockfile only). Re-run: **0 vulnerabilities**. |
| Static analysis | `bandit -r app -lll` (high) and `-ll` (medium) | High: **0**. Medium: **4 × B608** in `analytics_service.py`. Reviewed **false positives**: only constant SQL fragments are interpolated, and every value is a bound parameter (already annotated `noqa: S608`). |
| Secret scan | gitleaks 8.28 over source, tests, infra, docs, workflows and compose files (not `.venv` / `node_modules`) | 11 matches: 10 throwaway passwords in test fixtures, and one statutory template field `"key": "gratuity-pga-1972"`. **All false positives.** They are allowlisted in a reviewed `.gitleaks.toml`. Re-run: **no leaks found**. No real credential is in the repository. The root `.env` does not exist on this machine. |
| Container images | Trivy 0.67 (`--severity HIGH,CRITICAL --ignore-unfixed`) | **Before:**<br>- backend: Debian OS packages 12 HIGH; Python packages 0;<br>- frontend: Alpine OS packages 71 HIGH and 1 CRITICAL (brotli).<br>All have fixes available. They came from stale base layers. **Fixed:**<br>- `apt-get upgrade` / `apk upgrade` added to the Dockerfiles;<br>- CI and release builds use `--pull`.<br>Re-scan results: see §4 F2. |
| Workflows | actionlint 1.7.7 + shellcheck | Clean after fixing a pre-existing unused loop variable. |
| Alert rules / proxy config | promtool, `caddy validate` | Valid. |

## 2. Review by area

| Area | Status | Evidence / notes |
|---|---|---|
| Tenant isolation / RLS | Strong | The restricted role `hrms_app` has no superuser, no BYPASSRLS and owns no tables. All tenant tables have RLS. This is enforced by the new `predeploy_check` before and after every migration, and by `test_rls.py`. In the restore drill: 0 rows without a scope. The new metrics endpoint reads in an explicitly named system scope and returns aggregates only; the test asserts that no company id, slug or name appears. |
| Authentication / sessions | Strong | Unchanged from earlier phases. Staging rehearsal through TLS: refresh cookie `Secure; HttpOnly; SameSite=Strict`, and a token used on an unknown company host gets 404. |
| RBAC | Unchanged | No new user-facing endpoints. `/health/metrics` is machine-to-machine, behind a bearer token (constant-time compare), and added to the reviewed public lists in `test_auth_required.py` and `test_rls.py`. |
| Rate limiting | Unchanged | 1200/min per token; login and registration limits. The load tests lifted them only through a temporary local override, which was removed afterwards. |
| CSRF / XSS / injection | Unchanged | CSP, `X-Requested-With` on refresh, bound parameters (bandit confirms). |
| File uploads / malware scanning | Ready | ClamAV is required in staging and production (validator). In the staging rehearsal, readiness showed `scanner: ok` and `storage: ok`. |
| Secrets | Improved | `NAME_FILE` secret files and `APP_DB_PASSWORD_FILE`. The pre-deploy check reports validation rules **without input values**: a first version echoed pydantic's input dict, which was found and fixed before use. Rehearsal: 6 secret values grepped across 265 log lines from all containers, **0 matches**. Error tracking scrubs bodies, headers, cookies, query strings, users, breadcrumbs, local variables and SQL parameters (tested). |
| Audit integrity | Unchanged | It survives backup and restore: 134 scopes intact after the drill. |
| Webhook signatures | Unchanged | Razorpay, mock, Twilio, inbound integrations and e-signature are all signature-verified (existing tests). |
| Transport / headers | Improved | Caddy TLS, HTTP→HTTPS 308 and HSTS (verified). nginx now sends `Referrer-Policy` on SPA routes; it was missing there. `Server` and `Via` are removed at the edge. `/health/*` and `/api/v1/tls/*` return 404 from the internet (verified). API docs are off in staging and production by default. |
| Containers | Improved | Backend and worker: uid 10001, read-only root filesystem (verified: writing to `/app` fails), `/tmp` tmpfs, `no-new-privileges`, `cap_drop: ALL`. Redis is password-protected with a read-only filesystem. Only the proxy publishes ports. |
| Configuration validation | Improved | `ENVIRONMENT=staging` now runs the production validators. `METRICS_TOKEN` must be at least 24 characters. `seed.py` never creates the demo platform owner in staging or production. |

## 3. Payment boundary (Phase 13): preserved

- No payment code was changed.
- Razorpay live mode is still refused in **every** environment (tested again in `test_phase16_production.py`).
- `BILLING_PROVIDER=mock` is refused in production. It is allowed in staging so staging can never charge.
- No previously exposed credential was used. No root `.env` exists. No external payment call was made.

## 4. Findings

| ID | Finding | Severity | Status |
|---|---|---|---|
| F1 | `react-router` 8.5.0 had two high advisories: SSR DoS, and prototype pollution in the turbo-stream deserializer. The SSR path is not used (SPA), but the deserializer ships. | High (dependency) | **Fixed**: 8.5.4; `npm audit` reports 0. |
| F2 | Stale base images: 12 HIGH (backend) and 72 HIGH/CRITICAL (frontend) OS-package CVEs, all with fixes. | High (container) | **Fixed in the Dockerfiles** (`apt-get upgrade`, `apk upgrade`, CI `--pull`). After the rebuild, Trivy reports **0** fixable HIGH/CRITICAL findings in both images (details in the test report). Base images must be rebuilt regularly, at least weekly or on every release. |
| F3 | The production compose read secret files with `$(cat …)`. A secret file with Windows line endings left a trailing CR in the Redis password, so the app's Redis connection failed: degraded readiness and in-memory rate limits. | Medium (availability; weakens rate limiting across replicas) | **Fixed**: `tr -d '\r\n'` in the Redis command, healthcheck and backup/restore scripts. Found by the staging rehearsal. |
| F4 | The Caddy log filter syntax was invalid. The proxy crash-looped, so the first config would not have served traffic. | Medium (availability) | **Fixed** and validated. Found by the smoke checks. |
| F5 | The first version of the pre-deploy check printed pydantic's validation message, which embeds input values, possibly secrets. | Medium (secret exposure in CI logs) | **Fixed before use**: rule messages only. Tested with a secret-looking value. |
| F6 | `/api/docs` and the OpenAPI schema were public in every environment. | Low (information disclosure) | **Fixed**: off in staging and production unless `API_DOCS_ENABLED=true`. |
| F7 | nginx `location /` overrode the server-level headers and dropped `Referrer-Policy`. | Low | **Fixed**. |
| F8 | The default `ESIGNATURE_PROVIDERS=["simulated"]` makes staging and production refuse to start unless the variable is set. | Info (fails safe) | Documented. The env templates set `[]`. |
| F9 | The bundled-db profile's owner role `hrms` is a PostgreSQL superuser (the image default). The application never uses it, but migrations and backups do. | Low | Documented. A managed database with a non-superuser owner is recommended. Keep the owner credentials only in the migrate/backup secrets. |
| F10 | `X-Frame-Options` is sent twice on API responses through nginx (by the API and by nginx). Harmless duplicate. | Info | Accepted. |
| F11 | `api_metrics` has per-minute sums and maxima, not histograms, so alerting uses mean latency, not p95. | Info | Documented in the architecture doc. |
| F12 | No penetration test; no third-party DAST. | Gap | **Open**: arrange an external test against staging before go-live. |

There are no open critical or high findings in code or dependencies. F2 remains a recurring operational duty: keep rebuilding images.

## 5. Remaining manual / external security work

- External penetration test, including tenant-isolation abuse cases, against staging.
- Configure GitHub branch protection, required reviews, and the `production` environment reviewers.
- Secret manager in place of hand-made files. Plan rotation of `jwt_secret` (it logs everyone out) and the procedure for `secrets_encryption_key` (re-encryption is needed; not built).
- Wildcard TLS issuance and a renewal process (DNS-01).
- Real error-tracking DSN, with data-processing terms reviewed against DPDP obligations.
