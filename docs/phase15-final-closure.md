# Phase 15 — Final closure

**Status: engineering complete for the agreed scope, verified locally. Live third-party
integrations remain blocked on credentials. Not deployed.**

## Completion criteria

| Criterion | Met | Evidence |
|---|---|---|
| Initial audit done | Yes | `phase15-initial-audit.md` |
| Agreed features implemented | Yes | `phase15-implementation-report.md` §1 |
| Existing functionality not broken | Yes (as tested) | 1350/1350 backend, 197/197 vitest, 35/35 E2E regression sample |
| Tenant isolation and RBAC verified | Yes | Negative tests in `phase15-test-report.md` §2, §4; `phase15-security-review.md` §1–2 |
| Migrations consistent | Yes | Schema-drift test; 0036 round trip on `hrms_test`; dev DB at 0036 |
| Tests pass, build OK | Yes | `phase15-test-report.md` §1 |
| Security review documented | Yes | `phase15-security-review.md` (no open high/medium findings) |
| Integrations labelled | Yes | `phase15-implementation-report.md` §2 |
| Documentation matches results | Yes | Figures copied from the runs on 2026-12-11/12 |

## What is not done, and why

| Item | Reason | Needed to unblock |
|---|---|---|
| Vendor connectors (accounting, ATS, payroll bureau) | No vendor credentials or sandboxes | Choose vendors, provide sandbox accounts |
| Live Slack, SMS, WhatsApp, mobile push | No provider accounts | Provider credentials in the server `.env` |
| Live AI answers | No provider key configured | API key on the server; company opt-in |
| Calendar feed in Google / Outlook | Needs a public HTTPS address | Staging deployment |
| Razorpay live payments | Phase 13 blocker, unchanged | See `phase13-final-closure.md` |
| Capacity statement (e.g. 5 lakh employees) | Only a local load test exists | Production-like environment and a load-test plan |
| Full E2E suite re-run | Sample only (35 tests across 8 specs) | Run before release |

## Operational notes

- Set `API_RATE_LIMIT_PER_MINUTE` for load-test environments (one shared token is throttled at
  1200/min by default).
- The worker must run for audit sealing, retention, delivery retries and job-run records; the
  platform console warns when no periodic pass finished in 30 minutes.
- Audit retention is off until a company sets it (minimum 365 days).
- `probation_months` defaults to 0, so the probation trigger is inactive until a company sets it.

## Next phase

Phase 16 is not started and needs explicit approval.
