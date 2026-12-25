# Phase 12 gap matrix

Status before Phase 12 → plan. Final statuses are in the closing table.

| # | Requirement | Before | Plan |
|---|---|---|---|
| 1 | Env-only credentials, `.env.example`, `.env` git-ignored | Partial (no `RAZORPAY_MODE`; compose forces mock) | Add `RAZORPAY_MODE=test`, refuse non-test keys, compose passes values from a git-ignored `.env` |
| 2 | Startup validation, no silent mock fallback | Partial | Validator: provider razorpay needs all three secrets, `rzp_test_` key id, mode test |
| 3 | Server-priced order creation | Partial (Payment Links) | Razorpay **Orders API**; amount from the invoice built from plan pricing |
| 4 | Checkout in billing UI with plan, price, period, tax, total, status | Partial (redirect to hosted link) | Razorpay Checkout.js (key id + order id only), summary before paying, success/failure/cancel/retry |
| 5 | Backend payment verification | Missing | Signature `HMAC(key_secret, order_id|payment_id)` + server fetch of the payment (order, amount, currency, status, capture) + tenant ownership |
| 6 | Webhooks | Partial (links) | `order.paid`, `payment.captured`, `payment.authorized`, `payment.failed`, `refund.processed/failed` for orders; existing signature + idempotency |
| 7 | Lifecycle (new, renewal, failure, retry, grace, cancel, expiry, up/downgrade) | Complete (provider-agnostic) | Reuse; renewal invoices paid through the new checkout |
| 8 | Invoices, tax, PDF, no duplicates | Complete | Reuse; payment reference on invoice |
| 9 | Refunds | Complete (platform staff) | Reuse; reconcile with order-based payments |
| 10 | DB: unique order/payment ids, indexes | Partial | `payments.provider_order_id` unique; unique `provider_payment_id` per provider |
| 11 | Billing dashboard: plan, status, renewal, payments, invoices, failed/pending, refunds | Partial | Tenant payments endpoint + UI |
| 12 | Live test-mode verification | **Needs credentials** | Blocked until an authorized developer adds test keys locally |

## Closing status (31 Oct 2026)

| # | Requirement | Status | Evidence / notes |
|---|---|---|---|
| 1 | Env-only credentials, `.env.example`, `.env` ignored | **Complete** | `RAZORPAY_MODE` added; compose reads values from the git-ignored root `.env`; no key anywhere in the repository |
| 2 | Start-up validation, no silent mock fallback | **Complete** | Missing values, `rzp_live_` keys or live mode stop the backend with a clear message |
| 3 | Server-priced order creation | **Complete (mocked)** | Orders API with the invoice total; browser amount ignored |
| 4 | Checkout UI (plan, price, period, tax, total, status; success/failure/cancel/pending/retry) | **Complete (mocked)** | PayDialog + Payments card + Pay on open invoices; CSP allows only Razorpay Checkout |
| 5 | Backend verification (signature, order, amount, currency, status, ownership) | **Complete (mocked)** | `/company/billing/checkout/verify` |
| 6 | Webhooks (signature, raw body, event ids, idempotency, status, retries) | **Complete (mocked)** | `order.paid`, `payment.captured/failed/authorized`, `refund.*`; `subscription.*` not applicable |
| 7 | Lifecycle | **Complete** | Existing engine + renewal dunning for checkout-only providers (new) |
| 8 | Invoices and tax | **Complete** | Existing; no duplicate invoice on retry; **GST rates must be configured by the operator** |
| 9 | Refunds | **Complete (mocked)** | Existing Phase 9 platform refunds, now matched for order payments |
| 10 | DB uniqueness and indexes | **Complete** | Migration 0031 |
| 11 | Billing dashboard | **Complete** | Plan, status, renewal, invoices, payments (pending/failed/refunds) from backend records |
| 12 | **Live test-mode verification** | **Blocked — needs credentials** | No Razorpay test keys or public webhook URL in this environment |

**Phase 12 is not complete by its own definition** until item 12 is executed with real test-mode
credentials.
