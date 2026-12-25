# Phase 13 — Razorpay TEST-mode live test report

Date: **1 Nov 2026**. Environment checked before testing:

| Prerequisite | State | How it was checked |
|---|---|---|
| Rotated test credentials in a local `.env` | **Missing** — neither `.env` (repository root) nor `backend/.env` exists | file presence and variable-name check only; no value was read or printed |
| `BILLING_PROVIDER=razorpay`, `RAZORPAY_MODE=test` | **Not set** (stack runs the development simulator) | same |
| HTTPS tunnel or test deployment for webhooks | **Not available** — no `cloudflared` or `ngrok` installed, no deployment | `command -v` |
| Browser interaction with Razorpay Checkout | Possible (Playwright), but needs the above | — |

Because the first two prerequisites are missing, **no request was sent to Razorpay** in this phase.
Nothing below was simulated and reported as live.

## Results

| # | Test | Executed? | Result | Evidence | Blocker |
|---|---|---|---|---|---|
| 3.1 | Start the app in Razorpay test mode | No | — | — | no rotated credentials |
| 3.2 | Real order via Orders API, server amount/currency | No | — | — | credentials |
| 3.3 | Order id saved against the tenant payment | No (live) | Mocked: passed | `test_order_is_server_priced…` | credentials |
| 3.4 | No secret reaches the frontend | No (live) | Mocked + code review: passed | security review | credentials |
| 4.1 | Successful Checkout with a Razorpay test method | No | — | — | credentials |
| 4.2 | Failed test payment | No | — | — | credentials |
| 4.3 | Cancelled Checkout | No | — | — | credentials |
| 4.4 | Payment retry | No | — | — | credentials |
| 5 | Backend verification of a real payment (order, payment, signature, amount, currency, ownership, status, capture) | No | — | — | credentials |
| 6.1 | Real webhook, valid signature | No | — | — | credentials + tunnel |
| 6.2 | Invalid signature rejected (real endpoint) | No (live) | Mocked: passed | webhook tests | tunnel |
| 6.3 | Duplicate event ignored | No (live) | Mocked: passed | webhook tests | credentials + tunnel |
| 6.4 | Event updates payment, invoice, subscription | No (live) | Mocked: passed | `test_webhook_alone_activates…` | credentials + tunnel |
| 6.5 | Retry after a temporary processing failure | No (live) | Mocked: passed (Phase 9 `retry_failed`) | `tests/test_webhooks.py` | credentials + tunnel |
| 7 | Test refund and webhook reconciliation | No | — | — | credentials + tunnel |
| 5b | Capture race / genuine capture failure | No (live) | Mocked: passed (2 tests) | `test_capture_race…`, `test_genuine_capture_failure_never_activates` | credentials |
| 8 | Lifecycle (activation, renewal checkout, failed renewal, dunning/grace, recovery, cancellation, upgrade, scheduled downgrade) | No (live) | Mocked/simulator: passed | `test_razorpay_orders.py`, `test_subscriptions.py` | credentials for the Razorpay-specific parts |

## Prepared for the live run

- `python -m app.scripts.razorpay_live_check` (inside the backend container) — creates a ₹1.00 test
  order with the real adapter, reads it back and checks amount, currency, receipt and status. Refuses
  to run unless test mode and an `rzp_test_` key are configured. Verified on the host and **inside the
  rebuilt backend container** only for its refusal path (exit code 2) — it has not talked to Razorpay.
- Step-by-step runbook: `docs/phase13-final-closure.md` → *How to finish Phase 13*.

## Verdict

Real payment, backend verification of a real payment, real webhook delivery, refunds and
subscription activation through Razorpay: **BLOCKED** (no rotated test credentials, no HTTPS tunnel).
All mocked and simulator-based regressions pass (see `phase13-final-closure.md`).
