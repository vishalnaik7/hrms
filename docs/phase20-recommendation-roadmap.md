# Phase 20 — Recommendation roadmap

**Date:** 2026-12-14 · **Status: PROPOSAL ONLY. Phase 20 implementation is not authorised.**

Each item comes from a finding in this audit:
- [enterprise-security-audit.md](enterprise-security-audit.md) (SEC-xx);
- [production-readiness-audit.md](production-readiness-audit.md);
- [technical-debt-register.md](technical-debt-register.md) (TD-xx);
- [phase1-19-feature-consolidated-matrix.md](phase1-19-feature-consolidated-matrix.md).

No item was added to reach a target number.

| Priority | Meaning |
|---|---|
| **P0** | Critical security or data-integrity risk. |
| **P1** | Production blocker. |
| **P2** | Important enterprise functionality. |
| **P3** | Product improvement. |

Complexity: S ≈ 1–3 days, M ≈ 1–2 weeks, L ≈ 3+ weeks of one engineer.

## Recommended Phase 20 scope

Phase 20 should cover the **engineering** items in P0 and P1 only (P0-1, P0-2, P1-3 to P1-8), plus P2-1. They need no external party and remove the risks found in this audit. P1-1 and P1-2 run alongside as an external track, because they need infrastructure or a vendor.

## P0: critical security and data integrity

### P0-1 Platform-console MFA
- **Business value:** platform staff can suspend tenants, change entitlements and issue refunds. One phished password today controls every customer.
- **Technical gap:** `mfa_service.gate()` skips the platform host; `get_platform_auth` has no second factor (SEC-01).
- **Dependencies:** none. Reuses `mfa_service` (TOTP, recovery codes, challenges).
- **Complexity:** M.
- **Acceptance criteria:**
  - every platform membership must enrol before reaching the console;
  - sign-in returns a challenge, never tokens, until the code is verified;
  - recovery codes work;
  - a platform-owner reset needs a second platform owner and is audited;
  - challenges cannot cross between the platform and company hosts.
- **Tests:**
  - backend: enrol and sign in on the platform host; token not issued before the code; replay refused; attempt limits; reset needs another owner; a company challenge refused on the platform host and the reverse;
  - E2E: platform owner enrol and sign in.

### P0-2 Encryption key versioning and rotation
- **Business value:** without it, rotating or losing one key silently makes encrypted data unreadable: bank accounts, PAN, UAN, ESI numbers, MFA secrets, integration secrets and generated bank files. That is a data-loss and payroll-stopping risk, and a compliance expectation.
- **Technical gap:** single `Fernet` in `core/secrets.py`; `decrypt()` returns `None` on mismatch; no re-encryption tooling (SEC-02).
- **Dependencies:** a secret store that can hold several keys.
- **Complexity:** M.
- **Acceptance criteria:**
  - `MultiFernet` with an ordered key list (`SECRETS_ENCRYPTION_KEYS`); new writes use the first key;
  - an idempotent, resumable re-encryption job for every `*_encrypted` column and encrypted file;
  - a startup check refuses to run if existing ciphertext cannot be decrypted by any configured key;
  - a runbook for rotation and key escrow; a DR drill restores DB, objects and keys together.
- **Tests:**
  - backend: data written under key A is readable after adding key B; re-encrypt moves every column to B; old key removed and everything still readable;
  - the startup check fails with a missing key; MFA and bank files still work after rotation.

## P1: production blockers

### P1-1 Staging environment and external penetration test (external track)
- **Business value:** no customer data should go live untested in a real environment.
- **Technical gap:** no staging host; no pentest (SEC-08).
- **Dependencies:** cloud account, DNS, TLS, managed Postgres with PITR, S3, SMTP; a pentest vendor. **Needs owner approval and credentials.**
- **Complexity:** L (mostly external).
- **Acceptance criteria:**
  - `deploy.yml` staging job deploys, smoke-tests and rolls back;
  - pentest report with no open High or Critical findings.
- **Tests:** `infra/deploy/smoke.sh` on staging; E2E suite against staging.

### P1-2 Source control and a green CI run (external track)
- **Business value:** proof that lint, types, tests, security scans and image scans actually pass.
- **Technical gap:** the folder is not a git repository; `ci.yml` has never run (SEC-09).
- **Dependencies:** a repository host (GitHub). **Owner decision.**
- **Complexity:** S.
- **Acceptance criteria:** one full green `ci.yml` run on the default branch, including pip-audit, npm audit, gitleaks, bandit, Trivy and E2E.
- **Tests:** the CI pipeline itself.

### P1-3 Alert routing and centralised logging
- **Business value:** failures (worker stalled, 5xx, DB down) reach a person.
- **Technical gap:** 13 alert rules but no Alertmanager or receiver; logs stay in container `json-file` (TD-17).
- **Dependencies:** an on-call channel (e-mail, Slack, pager).
- **Complexity:** S–M.
- **Acceptance criteria:**
  - a Prometheus and Alertmanager (or hosted) profile in the prod compose file, with receiver configuration from secrets;
  - log shipping (for example Loki or a cloud agent) with a retention policy;
  - a documented test alert reaches the receiver.
- **Tests:** `promtool check rules`; compose config validation in CI; a smoke test that fires the `HrmsApiDown` rule in a local profile.

### P1-4 Session-bound access tokens
- **Business value:** logout-all, password change, MFA reset and admin session revocation take effect at once, not up to 15 minutes later.
- **Technical gap:** `get_auth` does not check the session (SEC-03).
- **Dependencies:** Redis (already present).
- **Complexity:** S–M.
- **Acceptance criteria:**
  - access tokens carry the refresh family id;
  - revoked families are rejected within one request;
  - the hot path adds at most one Redis lookup and no DB query.
- **Tests:** backend: an access token rejected immediately after each of logout-all, password change, MFA enable/disable, admin reset and session revoke; other sessions unaffected; behaviour defined when Redis is unavailable.

### P1-5 MFA rate-limit tuning for shared IPs
- **Business value:** large offices behind one NAT are not locked out of sign-in.
- **Technical gap:** 60 attempts per IP per hour, successes counted (SEC-04).
- **Dependencies:** none.
- **Complexity:** S.
- **Acceptance criteria:**
  - only failed attempts count toward per-IP and per-user limits;
  - the limits are configurable;
  - the forwarded-IP setup is verified by a predeploy check.
- **Tests:** backend: 100 successful verifications from one IP pass; 61 failures are limited; the per-user limit is unchanged for failures.

### P1-6 Opening-balance imports (payroll YTD, leave, loans)
- **Business value:** customers switching HRMS mid-year can run correct TDS, leave and loan recovery from their first month. Without this, mid-year onboarding is blocked.
- **Technical gap:** YTD is computed only from in-system runs (`tax_service.py:297-364`); the importer covers users and org only (TD-18).
- **Dependencies:** none for code; the import format should be reviewed by a payroll specialist.
- **Complexity:** M–L.
- **Acceptance criteria:**
  - CSV import with dry run, validation and maker-checker approval for: per-employee YTD earnings, deductions and TDS by financial year; leave opening balances per leave type; loan outstanding and EMIs;
  - imported values are clearly marked as imported, are audited, and can be reversed before the first payroll run;
  - the TDS projection uses imported YTD.
- **Tests:** backend: dry-run errors; approval by a different user; TDS projection with imported YTD equals the expected value; leave balance after import; cross-tenant refusal; reversal.

### P1-7 Foreign-key index sweep, guided by query plans
- **Business value:** predictable latency at 50k+ employees; faster deletes and cascades.
- **Technical gap:** 433 FKs without a leading index; N+1 patterns (TD-01, TD-02).
- **Dependencies:** a load dataset (the `loadtest` seed exists).
- **Complexity:** M.
- **Acceptance criteria:**
  - indexes are added only where `EXPLAIN (ANALYZE)` as `hrms_app` shows a sequential scan on a real query path;
  - one additive migration with a clean round trip;
  - Phase 17–19 endpoints are load-tested with `scripts/loadtest.py`, with before/after p95 recorded.
- **Tests:**
  - a migration round-trip test, and a model vs DB comparison with no differences;
  - query-count assertions on the 5 heaviest list endpoints;
  - a load test report.

### P1-8 Reliable E2E for finance journeys
- **Business value:** the bank-file journey (Phase 19) gets end-to-end evidence; CI stops flaking.
- **Technical gap:** no approved payroll run in the demo data; one timing-sensitive vitest test; repeat-run sensitivity (TD-12, TD-14).
- **Dependencies:** none.
- **Complexity:** S.
- **Acceptance criteria:**
  - a dedicated E2E tenant seed has an approved payroll run with verified bank accounts;
  - the bank-file E2E runs from preparation to approval and download, then GL export, with no skip;
  - the flaky test uses explicit waits;
  - 3 consecutive full E2E runs are green.
- **Tests:** the E2E specs themselves; a vitest run under parallel load.

## P2: important enterprise functionality

### P2-1 Tenant API keys and service accounts
- **Business value:** customers can integrate payroll, attendance and HRIS sync without sharing a person's password or turning off MFA.
- **Technical gap:** login-only API access (SEC-05).
- **Dependencies:** P1-4 (session model).
- **Complexity:** M.
- **Acceptance criteria:**
  - keys are created by `security:manage`, shown once, stored as a hash, with expiry;
  - scoped to a role or permission subset, never more than the creator;
  - per-key rate limits and audit identity;
  - revocation is immediate.
- **Tests:** backend: key auth; scope enforcement; no privilege escalation beyond the creator; expiry; revocation; cross-tenant refusal; key never returned after creation.

### P2-2 Goal approval workflow
- **Business value:** managers approve goals before review cycles, which is a standard enterprise performance requirement.
- **Technical gap:** goal status is only active or completed (`models/performance.py` `GOAL_STATUSES`).
- **Dependencies:** none.
- **Complexity:** S–M.
- **Acceptance criteria:**
  - draft → submitted → approved/rejected (with a comment);
  - the company can require approval per cycle;
  - only approved goals feed reviews.
- **Tests:** backend state machine, permissions (manager of the employee only), cycle setting; vitest UI.

### P2-3 Frontend health: code splitting, ESLint, coverage
- **Business value:** keeps first load fast on mobile and lets future features ship.
- **Technical gap:** main chunk 599 kB at the 600 kB limit; no lint; no coverage (TD-08, TD-10, TD-11).
- **Complexity:** M.
- **Acceptance criteria:**
  - main chunk ≤ 450 kB, with route-level lazy loading of large feature areas;
  - ESLint (hooks and security rules) clean in CI;
  - coverage reports for pytest and vitest.
- **Tests:** a build size budget check in CI; the lint step; coverage thresholds that start from the current baseline.

### P2-4 Typed API responses and generated client types
- **Business value:** fewer contract bugs between frontend and backend; a usable OpenAPI for customers.
- **Technical gap:** 201 routes without `response_model`; hand-written TS types (TD-06, TD-07).
- **Complexity:** M–L, incremental.
- **Acceptance criteria:** every route declares a response model; frontend types are generated from OpenAPI in CI.
- **Tests:** an OpenAPI snapshot test; a type-generation step must leave no diff.

### P2-5 SCIM 2.0 provisioning
- **Business value:** enterprise IdPs (Okta, Entra ID) create and deactivate users automatically.
- **Dependencies:** P2-1, plus an IdP to test with (external).
- **Complexity:** M.
- **Acceptance criteria:** SCIM Users endpoint (create, update, deactivate) authenticated by an API key.
- **Tests:** the SCIM compliance flows.

### P2-6 Shift swap
- **Business value:** rostered staff exchange shifts with manager approval.
- **Dependencies:** none (Phase 19 roster).
- **Complexity:** S–M.
- **Acceptance criteria:** request, accept by peer, manager approve; roster conflict checks re-run; published roster updated with history.
- **Tests:** backend state machine and conflict checks; E2E.

## P3: product improvements

| Item | Value | Gap | Dependencies | Complexity |
|---|---|---|---|---|
| UI internationalisation (Hindi and other languages) | Reach non-English workforces | No i18n library | Translations | L |
| Benefits / insurance administration | Common enterprise HR module | Missing | Insurer data formats | L |
| Employee referral programme | Hiring channel | Missing | — | S–M |
| Background verification integration | Hiring compliance | Missing | A BGV vendor (external) | M |
| Native mobile app | Field workforce | PWA only | App store accounts | L |
| Catalogue items labelled "Coming soon" (AI resume screening, AI document processing, PM resource planning and forecasting) | Plans already list them | Not implemented | AI provider for two of them | M each |

## External-dependency track

These are not engineering gaps; each needs credentials, contracts or sign-off from outside:
- **Providers:** Razorpay test-mode verification, SMTP, Twilio, VAPID, Anthropic, S3, OIDC/SAML IdP, e-signature, biometric vendors (ZKTeco, eSSL, Matrix), job boards (LinkedIn, Indeed, Naukri, Monster), ATS vendors (Greenhouse, Lever, Workable, Zoho Recruit), OCR provider.
- **Bank file layouts:** validation against each target bank's specification.
- **GL import:** testing in the customer's accounting product.
- **Compliance sign-off:** statutory payroll and gratuity.
