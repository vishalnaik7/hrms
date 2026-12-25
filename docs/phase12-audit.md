# Phase 12 audit — existing billing and Razorpay code

Audited on **31 Oct 2026** from the code (not the UI or earlier docs).

## What already exists (Phases 2, 9, 11)

| Area | Where | State |
|---|---|---|
| Plans, versions, prices, features, limits | `billing/plans_service.py`, `pricing.py`, `features.py` | Complete. Prices are server-side per plan version (minor units, currency). |
| Subscriptions and lifecycle | `billing/subscription_service.py`, `lifecycle.py`, `jobs.py` | Complete state machine: trialing, active, past_due, grace_period, cancel_at_period_end, cancelled, expired, suspended. Worker pass handles trials, renewals, dunning, grace, expiry and scheduled changes. Upgrade = checkout; downgrade = scheduled at period end. |
| Invoices | `billing/billing_service.py` (`create_invoice`, `next_invoice_number`), `invoice_pdf.py` | Complete: sequential numbers, lines, customer snapshot, tax snapshot, PDF (fpdf2), statuses. |
| Tax | `billing/tax.py`, `tax_rates`, `billing_tax_profiles` | Configurable rates and buyer tax profiles (GSTIN). **No rates ship** — the operator must enter them. |
| Payments | `models/billing.py` `Payment` | One row per checkout attempt: our `provider_reference` (unique per provider), `provider_payment_id`, amount, currency, status pending/succeeded/failed/refunded, refunded amount, `is_simulated`. |
| Webhooks | `billing/webhook_service.py`, `payment_webhook_events` | Signature verified first, event stored by provider event id (unique → idempotent), processed in the same transaction, failures kept for retry by the worker. |
| Refunds | `billing_service.request_refund`, `refunds` table, platform API | Platform billing staff only; amount ≤ refundable; succeeded only on a signed `refund.processed` webhook; audited. |
| Provider abstraction | `billing/providers/__init__.py` | `mock` (simulated, refused in production) and `razorpay`. |
| Razorpay adapter (Phase 9) | `billing/providers/razorpay.py` | **Payment Links** checkout (hosted page + redirect), HMAC webhook verification over the raw body, link reconciliation, refunds. Tested only with constructed payloads; never against Razorpay. |
| Phase 11 | `integration_service`, notifications | Generic integration framework; not involved in payments. |

## Gaps against the Phase 12 prompt

- Checkout uses Payment Links, not **Orders + Razorpay Checkout** with a backend
  `razorpay_signature` verification. There is no verification endpoint and no order id stored.
- Webhook parsing knows `payment_link.*`; it does not map `order.paid`, `payment.captured`,
  `payment.authorized` or `payment.failed` for **orders**.
- No `RAZORPAY_MODE`; nothing prevents live keys from being used.
- `docker-compose.yml` hard-codes `BILLING_PROVIDER: mock`, so the local stack cannot use Razorpay.
- Tenant billing UI shows invoices but not payment history, failed/pending payments or refunds;
  no tenant endpoint lists payments.
- Razorpay Subscriptions (`subscription.*` events) are not used: renewals are invoiced and paid
  through a new checkout. Adopting Razorpay Subscriptions would duplicate the existing lifecycle and is
  out of scope (documented).
- **No Razorpay test credentials are present** in this environment (no `backend/.env`, no root `.env`).
  Live test-mode verification is impossible until an authorized developer supplies them locally.
