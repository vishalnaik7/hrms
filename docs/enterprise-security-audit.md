# Enterprise security audit

**Date:** 2026-12-14
**Scope:** the whole repository after Phase 19, at migration 0044.
**Method:**
- read-only reading of the source code;
- read-only SQL against the local dev database (role, RLS and privilege catalogues);
- the automated test results listed in [master-project-health-audit.md §8](master-project-health-audit.md#8-tests-executed-during-this-audit).

**Not done:** no penetration test, no dynamic scanning, and no live-provider testing. This is a code review with automated-test evidence. It is not a certification.

## 1. Findings

Severity is the risk in a production deployment. Each finding cites the evidence.

| ID | Severity | Finding | Evidence | Recommendation |
|---|---|---|---|---|
| SEC-01 | **High** | **The platform console has no second factor.** Platform staff can suspend tenants, grant entitlement overrides, issue refunds and read cross-tenant operational data, all with only a password. | `mfa_service.gate()` returns early for the platform host. `api/deps.py:get_platform_auth` checks only the token and active flags. The Phase 19 docs list this as a known limitation. | Required TOTP for every platform membership (roadmap P0-1). |
| SEC-02 | **High (operational)** | **One encryption key, no rotation path.** Several kinds of data are Fernet-encrypted under one key derived from `SECRETS_ENCRYPTION_KEY`: bank account numbers, PAN, UAN, ESI numbers, MFA secrets, integration and webhook secrets, and generated bank files. `decrypt()` returns `None` when the key does not match. Rotating or losing the key therefore silently makes all of this unreadable. | `app/core/secrets.py` (single `Fernet`, no `MultiFernet`, no key id). No re-encryption script in `app/scripts/`. `bank_file_service.py:416` falls back to `""` (validation then refuses the file). `mfa_service.py:195` fails closed. | `MultiFernet` with versioned keys, a re-encryption job, and a key-escrow runbook (P0-2). |
| SEC-03 | Medium | **Access tokens survive session revocation for up to 15 minutes.** The following revoke refresh tokens only: logout-all, password change, MFA enable/disable and admin MFA reset. A stolen access token keeps working until it expires. Deactivating a user or membership *is* checked on every request. | `api/deps.py:get_auth` reads membership and user `is_active`, but nothing about the session. `access_token_ttl_minutes = 15` (`core/config.py:51`). | Add a session/`sid` claim checked against a revocation set in Redis, or a per-user token version (P1-4). |
| SEC-04 | Medium | **The per-IP MFA limit can lock out whole offices.** The limit is 60 attempts per IP per hour. Many employees behind one corporate NAT, or a proxy misconfiguration that makes every request look like the proxy IP, will exhaust it. Successful attempts count too. | `mfa_service.py:68-70`. Uvicorn trusts `X-Forwarded-For` only from `FORWARDED_ALLOW_IPS`; the compose default is `172.16.0.0/12` and the Dockerfile default is `127.0.0.1`. | Count only failed attempts per IP, raise or tune the limit per tenant, and verify forwarded-IP configuration in staging (P1-5). |
| SEC-05 | Medium | **Machine integrations must use human credentials.** There are no API keys or service accounts. Scripts sign in as a person, which conflicts with MFA policy and least privilege, and leaves no separate audit identity. | `docs/phase17-api-developer-guide.md §2` (login only). No API-key model in `app/models`. | Scoped, hashed, expiring tenant API keys (P2-1). |
| SEC-06 | Low | **The frontend has no static security lint.** There is no ESLint config, so no `react/no-danger`, hooks or unsafe-pattern rules. This is mitigated by: no `dangerouslySetInnerHTML` anywhere in `src`, a strict CSP, and `X-Frame-Options: DENY`. | `frontend/package.json` scripts (no lint). Grep for `dangerouslySetInnerHTML` found 0 files. `frontend/nginx.conf:19`. | Add ESLint with security rules to CI (P3). |
| SEC-07 | Low | **The pre-boarding portal session is kept in `sessionStorage`.** It is readable by any script on the page. It is short-lived (≤ 1 h), tab-only, and never grants HRMS access. The CSP limits script sources. | `features/growth/PortalPage.tsx:12-28`. | Acceptable. Revisit if the CSP is relaxed. |
| SEC-08 | Info | **No external penetration test** and no DAST has ever been run. | Phase 16 closure (§1, "Production deployment ready: No"); no report in `docs/`. | External pentest before production (P1-1). |
| SEC-09 | Info | **The CI security gates have never been seen to run.** `ci.yml` defines pip-audit, npm audit, gitleaks, bandit and Trivy. The local folder is not a git repository, so no CI run can be confirmed. | `.github/workflows/ci.yml:107-148`; no `.git` directory. | Push to a repository and keep one green run as evidence (P1-2). |

**No Critical findings.** No cross-tenant data path, authentication bypass, SQL injection or stored XSS was found in the code reviewed.

## 2. Controls verified

| Area | Control | Evidence |
|---|---|---|
| Tenant isolation, layer 1 | Every query is filtered by the tenant the server resolves from the host, never by client input. A token for another tenant is rejected and audited. | `api/deps.py:get_auth` (`auth.cross_tenant_rejected`); `test_tenant_isolation`, `test_tenancy` |
| Tenant isolation, layer 2 (RLS) | 289 tables have RLS. **All 282 tables with a `tenant_id` column have it** (SQL against `pg_class`). The 15 tables without RLS are global catalogues, users, tokens, platform memberships and MFA recovery-code hashes. | Query run 2026-12-14; `app/db/rls.py` |
| Database role | API and workers connect as `hrms_app`, which is not a superuser and has no `BYPASSRLS` (from `pg_roles`). A session without a scope sees no tenant rows (fail closed). | `docker-compose.yml:83-84`; `rls.py` docstring; `test_rls` |
| RLS elevation | System scope is used in 35 call sites, limited to workers, scripts, file scanning, metrics, ops and audit sealing. | `grep system_session` |
| Passwords | Argon2. A timing-equalising dummy hash is used for unknown e-mails. Hashes are upgraded on login. | `core/security.py:12-30` |
| Access tokens | HS256 with required claims and a type check. Permissions are re-read from the DB on every request. | `core/security.py:33-67` |
| Refresh tokens | Random 384-bit tokens, stored as SHA-256. Rotated on every use. **Reuse of a rotated token revokes the whole family.** | `auth_service.py:305-335` |
| Refresh cookie and CSRF | `httponly`, `samesite=strict`, path-scoped. Refresh and logout also need `X-Requested-With`. The access token lives in memory, not in `localStorage`. | `api/v1/auth.py:41-64`; frontend grep |
| Production config guard | Startup refuses: the dev JWT secret or one shorter than 32 characters, insecure cookies, the dev encryption key, the mock billing provider, the console SMS backend, `*`/http/localhost CORS origins, and private outbound networks. | `core/config.py:280-340` |
| MFA (company) | Encrypted secret, hashed recovery codes, replay protection, attempt limits, a policy, and audited admin reset. | `test_phase19_mfa` (7) |
| PII at rest | Bank account numbers, PAN, UAN, ESI numbers, MFA secrets and integration secrets are encrypted. The UI shows the last 4 digits only. | `_encrypted` columns in `models/people.py`, `statutory.py`, `rbac.py`, `integrations.py`, `talent.py`, `workforce.py` |
| Audit integrity | `hrms_app` has INSERT only on `audit_logs`, and no UPDATE/DELETE on logs or seals (`has_table_privilege` run 2026-12-14). Hash-chained seals; purge only through the `audit_purge` function. | `audit_integrity_service.py`; migration 0036 |
| File uploads | Content sniffing, size limits, a malware scan hook (ClamAV), quarantine of rejected files, signed short-lived download links. | `file_service.py:88-190`; `test_scanning` (skipped without ClamAV), `test_storage` |
| SSRF | Every outbound customer-configured URL goes through `safe_http`. It resolves the host and refuses private, loopback, link-local, multicast and reserved addresses. The connection is pinned to the checked IP. Used by OIDC, the integration hub, webhooks and workflows. | `integrations/safe_http.py`; `test_safe_http` |
| SQL injection | ORM or bound parameters throughout. The only formatted SQL (`report_builder_service.py:786-789`) interpolates server-generated labels (`g0`, `a1`, `f2`), never user input. | code review |
| XSS / clickjacking | No `dangerouslySetInnerHTML`. CSP `default-src 'self'` with Razorpay-only exceptions, `frame-ancestors 'none'`, `X-Frame-Options: DENY` (nginx and API). HSTS at Caddy. | `frontend/nginx.conf`, `infra/proxy/Caddyfile:32`, `main.py:168` |
| Prompt injection | Policy passages are wrapped as untrusted data. Tools are allowlisted (no SQL, shell, HTTP or file tool). Creating actions need human confirmation and are re-checked on execution. Arguments are redacted in logs. Provider is `none` by default. | `assistant_service.py:14`, `assistant_tools.py:1-13` |
| Rate limiting | A general per-token API limit (Redis window), plus stricter limits on sign-in, OTP, MFA, inbound webhooks, biometric and ATS ingest. | `main.py:95-162`; service-level `incr_window` |
| Request size | A body size limit middleware. | `middleware/body_limit.py` |
| Secrets delivery | `*_FILE` secrets (Docker/Kubernetes) are supported. The `.env` file is git-ignored. gitleaks is configured. | `core/config.py:355-381`, `.gitleaks.toml` |
| Payroll and finance data | Maker-checker for runs, bank files and statutory rules. Bank files are encrypted and integrity-checked. Journals must balance. Exports never change payroll. | `test_payroll`, `test_phase19_payroll_exports`, `test_statutory_payroll` |
| Sensitive HR data | Confidential grievance and helpdesk permissions. Private 1:1 notes are visible to the owner only. Receipt scans are visible to the uploader only. | Phase 18/19 tests |

## 3. Not verified in this audit

- Behaviour behind a real load balancer: forwarded IPs, TLS termination, HSTS preload.
- Live IdP SSO. Live Razorpay, SMTP, SMS and push.
- ClamAV scanning: the `test_scanning` tests skip without the daemon.
- Dependency CVE status as of today. `pip-audit` and `npm audit` were not run, because the audit rules forbid installing tools and these need network access.
