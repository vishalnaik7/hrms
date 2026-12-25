# Phase 15 — Test report

All results below were produced on 2026-12-11/12 on the development machine (Windows 11, Docker
Desktop, 16 logical CPUs). Nothing was run against production. "Mocked" means the external party
was replaced by a fake; "local" means real HTTP / database / browser on the local Docker stack.

## 1. Summary

| Suite | Result | Notes |
|---|---|---|
| Backend pytest (full) | **1350 passed, 0 failed** | 1309 before Phase 15 + 41 new. One run used a wrong flag (`-p no:logging`), which made `test_scanning` error on a missing `caplog` fixture; re-run with the standard command: 7/7 passed. |
| Backend lint / format / types | ruff: pass; ruff format: pass; mypy: no issues in 279 files | |
| Migration consistency | Schema-drift test passes; 0036 → 0035 → 0036 round trip on `hrms_test` | Dev DB `hrms` upgraded 0035 → 0036 (upgrade only). |
| Frontend vitest | **197 passed (37 files)** | 186 before + 11 new. |
| TypeScript `tsc -b` | pass | |
| Production build | pass | Two pre-existing chunking warnings (not from Phase 15). |
| E2E Playwright, Phase 15 | **3 passed** (run twice) | `e2e/phase15.spec.ts` on the rebuilt stack. |
| E2E regression sample | **35 passed** | phase11, admin, access, navigation, growth, settlement, statutory, saas specs. The full E2E suite was not re-run. |
| Load test (`operations`) | Run, see §6 | Local only; no capacity claim. |

## 2. Backend tests added

`tests/test_phase15_operations.py` (24 tests, real DB as the restricted `hrms_app` role, no
external services):

- audit masking at write and read; category and text filters scoped to the company; invalid
  category → 422
- export: HR Admin / manager / employee → 403; company admin gets CSV; the export is audited
- app role cannot UPDATE / DELETE `audit_logs`, `audit_seals`, `audit_purges` (permission denied)
- seals form a chain; verify reports intact, then detects a changed row and a forged seal; seals
  are per company
- retention settings: permission, 365-day minimum, audited; purge removes only whole expired
  sealed ranges and records it; `audit_purge` refuses < 365 days, another company's scope, a
  retention that differs from the setting, and rows inside the period
- operations overview: employee / manager → 403, HR Admin allowed, department filter, > 92-day or
  reversed range → 422, CSV permission and audit entry, counts only the caller's company
- API metrics upsert / aggregation per company; metrics switch and buffer
- job runs: failure recorded with class name only, processed passes recorded, empty passes not
- general rate limit: 429 with `Retry-After`; health exempt; per-user budgets
- platform: company tokens refused on all platform routes; platform operations has counts and no
  employee data; flags need a reason, pause e-mail sending, are audited; incident lifecycle,
  public notice without internal fields, resolved incidents frozen; platform audit verify
- company notification settings: validation (unknown category, foreign placeholder, multi-line
  subject), permission, audit; switching e-mail off keeps in-app; custom subject never contains the
  notification title

`tests/test_phase15_integrations.py` (17 tests; outbound HTTP via httpx MockTransport, AI via a fake
provider — **mocked**):

- catalogue categories and availability; employees refused
- timeout validation (rejected for the timeout field specifically) and use; timeouts reported as
  failures, never success
- circuit breaker suspends, audits, appears in the company-wide log; re-enable resets
- platform pause keeps deliveries queued; inbound payload validation; inbound 503 while paused
- calendar feed: one-time link, token not repeated, approved leave only as "name: on leave"
  (reason not shown, pending leave not shown), wrong token / other company's host → 404,
  department filter, other company's department refused; ICS escaping and line folding
- probation-ending raised only when configured, once (dedupe), payload without names;
  review-due raised once per stage
- new templates listed; probation confirmation = approval → approval → task (no status change)
- AI: approval summary without AI has no names and is logged; grievance stays with a person even
  when the model says otherwise, input wrapped as data; invalid model output never shown;
  delivery explanation needs integration rights and is per company; report request builds a
  valid definition, runs nothing, employees refused

Existing tests updated because behaviour changed intentionally: platform owner permission list
(+3), `deliver_pending` result (+`suspended`), performance-review template reason
(`covered_by_module`).

## 3. Frontend tests added (`src/features/phase15.test.tsx`, 11)

Operations dashboard figures and department filter; error state with retry; audit page category
filter and permission-gated export / verify; verification problems shown; notification settings
payload; incident banner and dismiss; empty banner; grievance routed to a person, report assistant
hidden without `reports:build`; flag switch only through a confirmation with a reason; platform
operations stale-worker warning and company health; workflow flow map (branch targets, escalation).

## 4. E2E (`e2e/phase15.spec.ts`)

1. Company admin: operations dashboard, audit log with category filter, export button and a real
   integrity verification, notification settings, integration catalogue and delivery log.
2. Employee: 403 on overview, overview CSV, audit export, notification settings, delivery log and
   audit verify; active incidents readable; no admin links.
3. Platform owner: company admin token refused on platform APIs; platform operations contains no
   company e-mail addresses; operations / feature switches / incidents screens.

The spec changes no settings (one verification adds an `audit.verified` entry).

## 5. Mocked vs. real

| Area | Mocked | Real (local) |
|---|---|---|
| Outbound webhooks / Slack | yes (httpx MockTransport) | — |
| Inbound webhooks, calendar feed | — | yes (API over HTTP) |
| E-mail | console sender in tests | Mailpit in E2E stack |
| AI provider | fake provider | — (no API key) |
| Database, RLS, permissions, audit function | — | yes (PostgreSQL 16, restricted role) |
| Vendor connectors, SMS, WhatsApp, payments | not tested | not tested (blocked) |

## 6. Load test (operations scenario)

Conditions: local Docker stack (API: 4 uvicorn workers, DB pool 5 per worker, PostgreSQL in Docker
on the same machine), through the nginx frontend container; tenant Acme with 10 095 employees and
about 4 400 audit rows; 10 concurrent clients sharing one token; 30 s per run.

| Run | Result |
|---|---|
| Default limit (1200/min per token) | 8 443 requests: 1 199 × 200, 7 244 × 429 — the general limit works; latency in this run is not meaningful. |
| Limit lifted on the local container, first run right after restart | 1 run failed with a client read timeout during warm-up; the next: 686 requests, all 200, 23 req/s, p50 261 ms, p95 1 489 ms (cold). |
| Limit lifted, warm | **4 014 requests, all 200, ~134 req/s, p50 58 ms, p95 176 ms, p99 314 ms** (overview p50 82 ms / p95 190 ms). |
| Each endpoint alone, 10 clients, 10 s | notification settings 211 req/s; deliveries 188; audit text search 177; audit category 137; overview (30 and 92 days) ~100 req/s, p95 ≈ 205 ms. |
| `reads` scenario (baseline, same conditions) | 88 req/s, p50 84 ms, p95 237 ms. |

The limit override was removed afterwards and the Phase 15 E2E spec re-run (3/3). These figures
compare changes on one machine; they are not a capacity statement for 5 lakh employees or any
production deployment. A cold start after a container restart is noticeably slower for the first
seconds.

## 7. Not tested

- Real partner endpoints, vendor connectors, SMS / WhatsApp / push providers, live AI, Razorpay.
- Subscribing to the calendar feed from Google / Outlook (needs a public HTTPS address).
- The full E2E suite (only the sample above) and multi-node deployments.
