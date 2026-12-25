# Phase 12 testing report

Run on **31 Oct 2026** in this environment. **No Razorpay test credentials were available**, so
everything below was tested with Razorpay's HTTP API mocked (payload shapes from Razorpay's
documentation). Nothing here proves Razorpay's live behaviour; the live test-mode checks are listed
as blocked at the end.

## Summary

| Suite | Result |
|---|---|
| Backend full (`pytest tests`) | **1134 passed, 0 failed** (before the last fix below; the billing suites were re-run after it: 46 passed) |
| `ruff check app`, `mypy app` (235 files) | clean — mypy found 4 issues in new code, including a real bug (see below), all fixed |
| Migration 0031 | upgrade → downgrade → upgrade on `hrms_test`; `alembic check` no drift; applied to the dev database |
| Frontend `tsc -b`, Vitest | clean; **32 files, 165 tests passed** |
| `npm run build` | OK |
| Playwright on the rebuilt stack (`billing`, `saas`, `navigation` specs, simulator mode) | **13 passed** — existing checkout flows unaffected by the CSP and API changes |
| Served CSP | contains `script-src 'self' https://checkout.razorpay.com` (checked with curl) |

## Prompt scenarios (mocked Razorpay API, `tests/test_razorpay_orders.py` + `tests/test_razorpay.py`)

| # | Scenario | Test | Result |
|---|---|---|---|
| 1 | Successful payment | server verification activates the plan, invoice paid, payment ids stored | passed |
| 1b | Authorized (not yet captured) payment | captured by the backend with the exact amount, then activated | passed |
| 2 | Failed payment | Razorpay status `failed` → payment failed with reason, invoice stays open, plan unchanged | passed |
| 3 | Cancelled checkout | recorded in the audit log only; then retry with the **same order and invoice** succeeds | passed |
| 4 | Invalid payment signature | 422 `invalid_signature`, audited, Razorpay never called, plan unchanged | passed |
| 5 | Invalid webhook signature | 400, stored as rejected, plan unchanged | passed |
| 6 | Duplicate webhook | acknowledged as duplicate, processed once | passed |
| 7 | Duplicate verification | second verify and a later `payment.captured` webhook change nothing; one invoice | passed |
| 8 | Amount / order mismatch | 409 `payment_mismatch`, audited, plan unchanged | passed |
| 9 | Cross-tenant access | another company: verify/retry → 404, empty payment list; employee → 403 | passed |
| 10 | Subscription activation | by verification, and by a signed `order.paid` webhook alone | passed |
| 11 | Renewal and failure | renewal invoice at period end; unpaid after 3 days → past due; paying the invoice through checkout → active, period extended | passed |
| 12 | Refunds | existing Phase 9 tests: platform-only, partial, idempotent, confirmed by signed `refund.processed` | passed |
| — | Server-side pricing | order amount = invoice total from plan pricing; an `amount` sent by the browser is ignored | passed |
| — | Secrets | checkout response contains only `rzp_test_` key id and order id; no secret | passed |
| — | Configuration | live mode refused; `rzp_live_` key refused; missing values refused at start-up | passed |
| — | Frontend | PayDialog shows plan/period/price/tax/total, opens Checkout with public values, verifies on the server; failed checkout reported, no verification, retry offered | passed (Vitest) |

## Defects found while testing

- **Renewal invoices never led to past due with Razorpay** (pre-existing gap): checkout-only providers
  cannot charge off-session, so an unpaid renewal left the company active indefinitely. Fixed with
  `RENEWAL_PAYMENT_DAYS`.
- **Wrong field in the new dunning code** (`Invoice.created_at` does not exist; it is `issued_at`):
  the first test passed only because it set the attribute on the same in-memory object. Found by
  mypy, fixed, test corrected to use the real column.

## Not executed / blocked — needs credentials

| Check required by the prompt | Status |
|---|---|
| Create a real test-mode order with the Razorpay API | **Blocked: no test keys in this environment** |
| Complete Razorpay Checkout with a Razorpay test card / UPI | **Blocked** |
| Backend verification against a real test payment | **Blocked** |
| Receive and validate a real Razorpay webhook | **Blocked**: needs keys and a public URL (tunnel) for the local stack |
| Real test refund | **Blocked** |

Phase 12's completion criterion (live test-mode creation, checkout, verification, webhook and
activation) is therefore **not met yet**. Steps to run these once credentials are supplied are in
`docs/phase12-razorpay-setup.md`.
