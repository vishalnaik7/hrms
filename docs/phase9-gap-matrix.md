# Phase 9 — Requirements gap matrix

Audit of the repository on 2026-10-29 (code, migrations `0001`–`0010`, tests, README). Status is what
the code and executed tests show, not what earlier documentation claimed. This file is updated as
Phase 9 closes items.

Legend: **IT** implemented and tested · **INT** implemented, not fully tested · **P** partially
implemented · **NI** not implemented · **B** blocked by provider credentials / infrastructure /
approved rules · **NA** not applicable to current scope.

Phase 9 progress is recorded per row. Last executed test runs before Phase 9 (Phase 8, 2026-10-28): backend 836 passed; Vitest 149 passed; Playwright
54 tests (53 passed in the full run, the 1 failure was a selector fixed and re-run green in its file).

## Phase 9 closing summary (2026-10-30)

Migrations added: `0011`–`0022` (RLS, storage migrations, scan lifecycle, refunds, tax, payroll stages,
digests, push, SAML, custom domains, workflow webhook secret, personal records).

Final verification runs:

| Check | Command | Result |
|---|---|---|
| Backend tests | `pytest tests -o addopts=""` (test DB rebuilt from migrations) | 1,006 passed, exit 0 (4 min 29 s) |
| Migrations | `alembic downgrade 0010` then `upgrade head` on `hrms_test` (not the dev DB) | all 12 Phase 9 revisions down and up cleanly |
| Backend types | `mypy app` (in the backend Docker image; host DLL blocked by Windows Application Control) | no issues, 210 files |
| Backend lint | `ruff check app tests` | clean |
| Frontend types / unit | `tsc -b`, `vitest run` | clean; 29 files, 158 tests passed |
| Frontend build | `npm run build` | ok; main bundle 547 kB |
| E2E on live Docker stack (RLS + MinIO + ClamAV + worker) | `playwright test --workers=2` | 55 passed (2.6 min) |
| 50k load test | see [load-test-50k.md](load-test-50k.md) | 0 errors; reads p95 264 ms @ 20 clients |

Still open — blocked or deferred (not claimed): live Razorpay, Twilio, real IdP, real DNS/TLS and
browser push (no credentials/accounts); e-signature provider (#20); statutory payroll (#11); bank /
accounting adapters (#14); official logo (#31); restore drill and multi-node / write-heavy load tests.

## Audit findings that change the plan

1. **The application connects to PostgreSQL as `hrms`, a superuser with `BYPASSRLS`.** RLS cannot
   protect anything until normal requests and workers use a separate, non-owner, non-bypass role.
2. 134 tables; 119 carry `tenant_id`. The 15 without it are global catalogue/identity tables
   (`tenants`, `users`, `plans`, `plan_versions`, `plan_features`, `features`, `permissions`,
   `role_permissions`, `platform_memberships`, token tables, `payment_webhook_events`) or children
   reached through a tenant-owned parent (`invoice_lines`, `subscription_items`, `poll_options`).
3. Storage interface is `put/get/delete` of whole `bytes` with a single `local` backend; every file
   is referenced through `stored_files.storage_key` (good: one place to migrate).
4. Scanner adapter exists with only `NoScanner`; documents are labelled "not scanned" and are
   downloadable before any scan.
5. Payment providers: only `mock` (simulator). Tax is one flat `BILLING_TAX_RATE_BP` (default 0).
6. OIDC already validates state (hashed, single use), nonce, PKCE, JWKS signature, issuer,
   audience/azp, expiry — not tested against a real IdP. No SAML.
7. Payroll approval is one stage with maker-checker (approver ≠ calculator); statutory components
   deliberately block approval.
8. README "Known limitations" contains outdated lines (in-app-only notifications, no read receipts,
   attendance/leave/payroll "later phases") — Phase 6 and 5 code and tests contradict them.

## Matrix

| # | Requirement (source phase) | Status | Code location | Required change | Acceptance / tests |
|---|---|---|---|---|---|
| 1 | Tenant isolation in app layer (P1) | IT | `api/deps.py`, services filter `tenant_id` | keep | existing isolation tests |
| 2 | PostgreSQL RLS (P1 deferred) | **IT** (2026-10-29) | `app/db/rls.py`, migration `0011`, `tests/test_rls.py` | done: `hrms_app` role (no superuser/BYPASSRLS/ownership), transaction-local scope, policies on 119 tables + 3 child tables + `storage_migrations`/`refunds`; worker items scoped per tenant | whole backend suite runs as `hrms_app`; RLS tests incl. writes, children, pooled connection, route guard; live stack connects as `hrms_app` |
| 3 | Platform-owner separation (P1) | IT | `PlatformContext` | must keep working under RLS (explicit audited platform role) | platform tests under app role |
| 4 | Shared object storage (P1/P4) | **IT** (MinIO) | `integrations/storage.py`, `scripts/migrate_storage.py`, migration `0012`, `tests/test_storage.py` | done: S3 adapter (boto3), streaming, private objects, presigned URLs, health, local fallback, verified migration tool | live MinIO tests (privacy, expiry, 9 MB multipart, migration retry); dev stack: 38 files migrated + verified, sources kept. Real AWS S3 not tested |
| 5 | Virus scanning (P4) | **IT** (ClamAV) | `integrations/scanner.py`, `services/file_service.py`, migration `0013`, `tests/test_scanning.py` | done: clamd INSTREAM adapter, lifecycle states, fail-closed gates on downloads/imports/e-signature, worker rescans, quarantine | live ClamAV: clean, EICAR detected, outage → pending, retries → scan_failed, legacy infected → quarantined; dev stack: existing files rescanned clean |
| 6 | Real payment gateway (P2) | **INT / B** | `billing/providers/razorpay.py`, `tests/test_razorpay.py` | done: Razorpay Payment Links checkout, webhook HMAC (raw body) + event-id dedupe, reconciliation, event mapping | tests use documented payload shapes and a mock HTTP transport. **Live sandbox blocked: no Razorpay test credentials.** Off-session renewal charges not supported (documented) |
| 7 | GST / jurisdiction tax (P2) | **INT / B (rules)** | `billing/tax.py`, `tax_rates`, `billing_tax_profiles`, migration `0015` | done: effective-dated components per country with approval note, supply type (same/other region, cross-border), half-up rounding, frozen invoice snapshots, platform + company UI | fixture-rate tests only. **Production blocked: no validated tax rules supplied** (none ship) |
| 8 | Invoice PDF (P2) | **IT** | `billing/invoice_pdf.py` (fpdf2), company + platform endpoints | done: rendered from frozen invoice values, private no-store downloads | PDF text checked with pypdf; cross-company access denied |
| 9 | Refund action (P2) | **INT / B** | `billing_service.request_refund`, `refunds` table (migration `0014`), platform endpoints | done: authorised (permission + reason + confirm + Idempotency-Key), partial, refundable balance, pending until verified webhook | tests with mock transport + simulator; live Razorpay refund blocked by credentials |
| 10 | Add-on self-service purchase (P2) | NA | — | Recruitment/PM not built: show honest coming-soon | — |
| 11 | Statutory payroll PF/ESI/TDS (P5) | NI → framework only | `payroll_service.py` | versioned, effective-dated rule framework; no invented rates | **B** for production: approved rules needed |
| 12 | Multi-stage payroll approval (P5) | **IT** | `payroll_service._approve_stage`, `payroll_run_approvals`, migration `0016` | done: up to 3 sequential stages by role, different person per stage, final stage locks, resubmission resets, stage roles must hold payroll:approve | stage order, wrong stage, same person, reset, settings validation |
| 13 | Payslip server PDF (P5) | **IT** | `services/payslip_pdf.py`, `/payslips/{id}/pdf` | done: from the locked run's frozen content, same access rules (audited for staff) | own/other/staff access; PDF text |
| 14 | Bank/accounting adapters (P5) | NI | — | adapter interface + manual export; no fake success | **B** for real providers |
| 15 | Email notifications (P6) | **IT** (Phase 9: digests) | `digest_service.py`, migration 0017, `/me/notification-digest` | done: daily/weekly counts-only digests, once per period, failures recorded | `test_digests.py` 4 passed |
| 16 | SMS provider (P7) | **INT / B** live | `integrations/sms.py` (Twilio), `api/v1/sms.py` status callback | done: Twilio adapter + signed status callback; live send **blocked** (no account) | `test_twilio.py` 4 passed (mock API) |
| 17 | Push notifications (P6) | **INT** (Phase 9) | `integrations/webpush.py` (pywebpush), `push_service.py`, migration 0018, `sw.js` push handler, `PushCard` | done: per-device VAPID subscriptions, push-host allowlist (SSRF), generic encrypted payload, retries, dead-subscription cleanup; live browser delivery not verified | `test_push.py` 22 passed; `PushCard.test.tsx` 2 passed |
| 18 | OIDC SSO (P7) | **INT** (hardened), live **B** | `sso_service.py`, `integrations/oidc.py` → `integrations/safe_http.py` | done: issuer/discovery/token/JWKS calls are SSRF-safe (https, public addresses only, pinned connection, no redirects, no proxies); discovery endpoints must pass the same checks | `test_safe_http.py` 25 passed (incl. real loopback socket), `test_sso_otp.py` passed; no real IdP available |
| 19 | SAML (P7) | **INT** (Phase 9), live **B** | `integrations/saml.py` (python3-saml + xmlsec), `sso_service.saml_*`, migration 0019, ACS/metadata/finish routes, admin UI | done: SP-initiated only, signed assertions required, audience/recipient/time/InResponseTo checked by the library, single-use state + 60 s handoff code (no cookie on the cross-site POST), no e-mail auto-linking | `test_saml.py` 12 passed (fake IdP signing real XML-DSig); Vitest SAML form test; no real IdP available |
| 20 | E-signature (P7) | **B** (simulated only) | `integrations/esignature.py` | real provider adapter | **Blocked**: no provider chosen and no sandbox credentials; the simulated provider stays refused in production. Not implemented in Phase 9. |
| 21 | Custom domains (P1) | **INT** (Phase 9), live DNS **B** | `domain_service.py` (dnspython), `api/v1/domains.py`, migration 0020, `DomainsCard`, worker `run_checks`, `/api/v1/tls/ask` | done: claim → TXT `_chcrm-challenge.<host>` → verified → routes; one company per hostname; platform/internal/IP hosts refused; pending claims expire after 7 days; daily re-check, routing stops after 3 failures; on-demand TLS ask hook | `test_domains.py` 19 passed (DNS stubbed, routing via real resolver); `DomainsCard.test.tsx` 2 passed; no real domain/DNS available |
| 22 | Workflow if/else (P8) | **IT** (Phase 9) | `schemas/workflows.py` (`branch`, `goto`), `workflow_service._run_step/_execute`, builder UI | done: conditions from the trigger allowlist (all/any); forward-only jumps (no loops, bounded by 20 steps); skipped steps recorded | `test_workflow_branching.py` 21 passed (35 together with `test_workflows.py`) |
| 23 | Multi-level workflow approvals (P8) | **IT** | existing sequential approval steps; preview labels levels; warning for the same approver twice | verified: each level waits for the previous; the subject employee can approve none; rejection/expiry stop the run (Phase 8) | `test_workflow_branching.py::test_multi_level_approval_in_order` |
| 24 | Workflow webhook action (P8) | **IT** (mock endpoint) | `webhook` step, `safe_http`, per-workflow secret (migration 0021, encrypted, shown once) | done: https + public addresses only (validated on save and enforced at send, DNS pinned), HMAC-SHA256 signature + timestamp + delivery ID, IDs-only payload, 408/429/5xx/network retried with backoff, 3xx/4xx fail | `test_workflow_branching.py` webhook tests; real receiver not available |
| 25 | Workflow SMS action (P8) | **IT** (console adapter) / live **B** | `sms` step → `get_sms_sender()` | done: verified numbers only, 160 chars, fails clearly when no provider; `accepted` ≠ delivered | `test_workflow_branching.py` SMS tests; live Twilio blocked (#16) |
| 26 | Live Docker workflow e2e (P8) | **IT** (live stack) | `frontend/e2e/workflow-live.spec.ts` | done: API-only test — publish workflow, create employee, the separate worker container dispatches and runs branch → notify → audit; found and fixed a Phase 8 worker bug (logging `extra` key `created` raised after every run, logging a false ERROR) + regression test `test_logging_keys.py` | Playwright on Docker: 1 passed (8.1 s); worker log shows `events_dispatched: 1, runs_executed: 1`, no ERROR |
| 27 | Cross-source reports (P8) | **IT** | `report_builder_service.RELATED_MEASURES` | done: Employees source offers per-employee measures from leave, attendance, expenses, assets and travel (current calendar year); each is a code-defined correlated subquery with its own company filter, module permission and plan feature; usable as columns, filters and totals; still no arbitrary joins | `test_report_cross_source.py` 4 passed (fixture values incl. a corrupted other-company row that must not count) |
| 28 | Emergency contacts, bank, tax declarations (P6) | **IT** | `models/people.py`, `people_service.py`, `api/v1/people.py`, migration 0022, profile *Personal* tab, `/declarations` | done: contacts (self/HR, ≤5, one primary); bank account encrypted (Fernet), masked, audited reveal and verification by `payroll:process`, change → re-verification + forced e-mail to the employee; declarations with company-defined items/limits and windows, no tax rules shipped, payroll review, no self-review | `test_people.py` 10 passed; Vitest `people.test.tsx` 2 passed |
| 29 | Policy document acknowledgements (P6) | **IT** | same, `/policies` page | done: drafts, immutable published versions, notification on publish, acknowledgement tied to the version read (stale version refused), idempotent, who-acknowledged report | `test_people.py` policy tests |
| 30 | PWA icons / branding (P6) | **IT** with existing assets | `public/icons/*` (existing), `manifest.webmanifest` (+`id`, `lang`), `sw.js` (push), `BrandMark`/`Logo` use the existing app icon; company's own uploaded logo on its sign-in page and in the app shell (`tenant_logo_url`, only when scanned clean) | done with repository assets only; no new artwork created | `test_company_admin.py::...sign_in_page_gets_logo_only_when_servable`; Vitest 156 passed |
| 31 | Official logo | **B** | `Logo.tsx` (single swap point) | official ConnectHiveCRM logo still not in the repository; the existing app icon + text wordmark stand in. Not invented. | — |
| 32 | 50,000-employee load test (P1–P8) | **Measured (reads/reports/auth)** | `seed.py --loadtest-company`, `scripts/loadtest.py` (+`reports`), `docs/load-test-50k.md` | done on one laptop: 50,001 employees; reads 20 clients 142 req/s p95 264 ms; cross-source reports p95 578 ms; auth p95 213 ms; 0 errors. **Not measured:** bulk writes, payroll/import of 50k, worker throughput, multi-node, soak | numbers in `docs/load-test-50k.md` |
| 33 | Deployment: health/readiness, graceful shutdown, redaction, backup docs | **IT** | `health.py` (storage + scanner checks, cached, degrade-only), worker SIGTERM handling + `stop_grace_period`, `docs/production-readiness.md` §11 | done; anonymous-access regression over all routes (`test_auth_required.py`); restore drill documented but **not performed** here | `test_health.py` 6 passed; live: worker stopped gracefully in 1 s on SIGTERM; `test_auth_required.py` 2 passed |
| 34 | README limitation drift | **IT** | `README.md` Known limitations | rewritten at the end of Phase 9 to the actual state; unresolved limitations kept and stated plainly | review |

## Not in Phase 9 scope

Recruitment, Project Management and AI modules (Phase 10+); offline attendance; native mobile push.
