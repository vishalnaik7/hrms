# Phase 11 testing report

All results below were produced in this environment on **30 Oct 2026** (Windows laptop, Docker
Desktop: PostgreSQL 17, Redis, MinIO, ClamAV, Mailpit; backend tests against `hrms_test`, end-to-end
tests against the rebuilt Docker stack on port 8080). Nothing here was estimated.

## Summary

| Suite | Command | Result |
|---|---|---|
| Backend (all) | `pytest tests -o addopts="" -q -p no:cacheprovider` | **1124 passed, 0 failed** (6 min 42 s; previous full run in this phase: 1123 passed) |
| Backend lint | `ruff check app` | clean |
| Backend types | `mypy app` (in Docker, see test-environment notes) | **Success: no issues found in 235 source files** (first run found 8 typing errors in new code; fixed) |
| Migrations | upgrade → downgrade → upgrade of 0027–0030 on `hrms_test`; `alembic check` | all passed; no model/migration drift |
| Frontend types | `npx tsc -b` | clean |
| Frontend unit | `npx vitest run` | **31 files, 163 tests passed** |
| Frontend build | `npm run build` | built (existing chunk warnings only) |
| End-to-end | `E2E_ORIGIN=localhost:8080 npx playwright test --workers=2` | see “End-to-end runs” below — **all 59 tests passed, but not in a single run** |
| Load | `scripts/loadtest.py --scenario enterprise` (+ same-session `reads` baseline) | see `docs/load-test-50k.md` (Phase 11 section) |

## New backend tests (Phase 11)

| File | Tests | What it proves |
|---|---|---|
| `test_enterprise_dashboard.py` | 9 | Permission scope (company vs reporting line), plan/permission gating per section, figures from real rows (joiners, leave, projects, requisitions), filter IDs must belong to the company, CSV export permission + formula safety + audit, no cross-tenant figures, no invented AI failure rate. |
| `test_workflow_controls.py` | 11 | Parallel approvals (all / any / rejection closes the rest), approver validation, escalation once then expiry, pause/resume/cancel (permission, tenant, paused approvals cannot be decided or expire, fresh due date on resume), non-employee triggers refuse employee parties, recruitment and project events from real actions (no candidate details), weekly schedule once per week, templates create valid drafts and report blocked ones. |
| `test_cross_module.py` | 5 | Leave → availability (approved only, in window, no type/reason), department change notifies project leads only and reassigns nothing, no-op without the Projects add-on, exit adds one hand-over task and notifies leads, headcount sees open hiring. |
| `test_ai_governance.py` | 6 | Permissions, no key/prompt text in responses, failure rate/latency/tokens from metadata, cost only with admin prices, versioning (no version for no change, validation before mutation), feature switches enforced server-side (no provider call; tools hidden; chat 403), monthly quota 429, per-company configuration. |
| `test_reports_phase11.py` | 7 | New definitions gated by plan + module permission, recruitment funnel without candidate details, project delivery without budget, AI cost only with prices, Excel/PDF runs (formula-safe cells, requester-only download, format audited), PDF row cap message, unknown format refused. |
| `test_notification_center.py` | 4 | Module/read filters on own inbox only (no wildcard injection), recipient delivery status, delivery health is counts-only and permissioned, retry re-queues only failed copies (no double send), per-company. |
| `test_integrations.py` | 10 | Permissions, secrets shown once and never listed/stored in clear/audited, unsafe URLs and unknown events refused, real test result (401 → failing, 204 → ok) with valid signature, outbound delivery once per event with identifiers only, retries/backoff/failure/manual retry and permanent 4xx, disabled connection gets nothing, Slack adapter message, inbound signature/timestamp/replay/foreign host, plan gate and tenant isolation, secret rotation. |
| `test_phase11_concurrency.py` | 4 | **Real threads on committed data:** 6 parallel creates with one name → 1×201 + 5×409; 5 parallel first AI-settings saves → versions 1–5; 8 parallel dashboard reads agree; 2 parallel decisions on a parallel approval step settle it exactly once. |
| `test_workflow_volume.py` | 1 | 300 events dispatched and run once each with one notification each (11.7 s, ~26 runs/s on the test DB from the host). |

Updated existing tests: `test_auth_required.py` (the signed inbound endpoint is the only new public
route).

## Frontend and end-to-end

- `src/features/phase11.test.tsx` (2): dashboard renders live metrics as drill-down links, the
  "waiting too long" count and the not-in-plan / not-available explanations, and hides export without
  permission; integrations page shows a generated secret exactly once.
- `e2e/phase11.spec.ts` (3, live stack): dashboard drill-down to employees; inbound integration —
  secret shown once and absent from the API listing, correctly signed delivery accepted (202), forged
  signature rejected (400), cleanup; an employee cannot open either page.

## End-to-end runs (exactly as executed)

1. Full run 1: **58 passed, 1 failed** — `strength.spec.ts` “not offered on the Foundation plan”: its
   locator `link "Dashboard"` became ambiguous after the new “Enterprise dashboard” navigation link.
   Fixed the test locator (`exact: true`); the spec then passed 7/7.
2. Full runs 2–3: failures in the company-registration tests with **HTTP 429** — the registration
   rate limit (10 per IP per hour) was exhausted by repeated runs. The control was **not** disabled;
   the dev Redis counter `rl:register:ip:…` was cleared between runs.
3. Final full run: **52 passed, 7 failed** — 2 × the same registration 429; 5 × timeouts waiting for
   dialogs/fields in `access.spec.ts` and `admin.spec.ts` on the slow machine (these passed in run 1).
4. Re-run of the failing files (`access.spec.ts`, `admin.spec.ts`, `saas.spec.ts:89`,
   `strength.spec.ts:136`, one worker, counter cleared): **16 passed, 0 failed**.

So every test passed at least once on the final code, but no single full run was clean; the timeouts
are attributed to machine load, not proven otherwise.

## Executed and failed

Backend: none in the final run. End-to-end: see above. During development the following failed and were fixed (all real defects or
wrong test assumptions, recorded in `docs/phase11-gap-matrix.md`): parallel-approval settlement
counted the just-decided approval as pending (session without autoflush); schedule insert counted
`rowcount = -1`; AI settings mutated before validation; dashboard joined task assignees (users) to
employees; leave "awaiting decision" was wrongly limited to the date range; ruff/mypy findings.

## Not executed / blocked

| Item | Why |
|---|---|
| Live AI generation and model tool proposals | No AI provider key in this environment (Phase 10 blocker; unchanged). |
| Live Slack / partner webhook / external inbound sender | No third-party endpoints or credentials. Adapters tested with mocked HTTP; inbound tested end-to-end against the live stack itself. |
| Calendar, e-signature, Razorpay, Twilio, IdP, DNS live checks | Credentials not provided (Phase 9/10 blockers). |
| Performance-management tests | Module not implemented. |
| Load tests on production-like hardware | Only one laptop available; it was ~4× slower than during Phase 9 (same-session baseline recorded). |
