# Phase 12 payment flow (Razorpay Orders + Checkout)

## Sequence

```
Admin (browser)            ConnectHiveCRM backend                         Razorpay
───────────────            ──────────────────────                         ────────
choose plan ──POST /company/subscription/checkout (plan_code only)──►
                           check billing:manage + company + plan
                           price from plan version (+ proration credit, tax rules)
                           invoice (open) + payment (pending)  [one DB transaction]
                           ──POST /v1/orders {amount, currency, receipt}──────────►
                           ◄──────────────────────────── order_id ─────────────────
                           store payments.provider_order_id (unique)
◄── checkout {key_id, order_id, amount, currency, plan, period, subtotal, tax, total}
open Checkout.js ───────────────────────────────────────────────────────────────►  (card/UPI)
◄──────────── razorpay_order_id, razorpay_payment_id, razorpay_signature ────────
──POST /company/billing/checkout/verify──►
                           order belongs to this company?            (else 404)
                           signature = HMAC_SHA256(key_secret, order|payment)? (else 422, audited)
                           ──GET /v1/payments/{id}────────────────────────────────►
                           order, amount, currency match?              (else 409, audited)
                           authorized → POST /v1/payments/{id}/capture
                           captured → apply_payment_event(payment.succeeded)
                              payment succeeded, invoice paid, subscription activated/upgraded
◄── {status: succeeded}
                           ◄── webhook order.paid / payment.captured (signed) ─────
                           signature over raw body, event id stored once,
                           same apply_payment_event → "ignored: already succeeded"
```

Either path alone activates the plan — the server verification (works without inbound webhooks) or
a signed webhook — and both are idempotent: the payment row is locked and only moves forward
(`pending → succeeded/failed`, `failed → succeeded` on retry, `succeeded → refunded`).

## Failure, cancellation, retry

- **Failed attempt:** Razorpay keeps the order open. The browser reports it
  (`/payments/{id}/checkout-failure`, audit only). If the backend verifies a payment whose Razorpay
  status is `failed`, the payment is marked failed with Razorpay's reason; the **invoice stays open**.
- **Cancelled checkout:** recorded in the audit log; nothing changes.
- **Retry:** `/payments/{id}/retry` returns the same order again — no second invoice or order.
- **Pending:** a payment Razorpay has not captured yet is shown as pending; it settles by webhook or a
  later verification.

## Subscription lifecycle (existing engine, unchanged rules)

| Situation | Behaviour |
|---|---|
| New subscription / trial conversion | Checkout as above; activated only after verification or a signed webhook. |
| Upgrade | Prorated checkout; plan changes on payment. |
| Downgrade | Scheduled for the end of the period; no payment. |
| Renewal | The worker issues a renewal invoice at period end. Razorpay Orders cannot charge off-session, so the admin pays it (*Pay* on the invoice → `/invoices/{id}/pay`). |
| Failed / unpaid renewal | After `RENEWAL_PAYMENT_DAYS` (3) unpaid → past due; after `PAST_DUE_DAYS` → grace period; then expired (existing dunning). Paying the invoice restores active and extends the period. |
| Cancellation | At period end or immediately (existing). |
| Paid features | Follow the subscription status only; never a browser report. |

## Invoices, tax and refunds

- Invoices are created once per checkout (and reused on retry) with sequential numbers, customer and
  tax snapshot, tax lines from configured rates (none ship — the operator configures GST), payment
  reference and PDF.
- Refunds: platform billing staff only (`POST /platform/payments/{id}/refunds`), amount ≤ refundable,
  Razorpay API call with our refund id as receipt, `succeeded` only on the signed `refund.processed`
  webhook, audited. Tenants see refunds in their payment history.

## Webhook events

| Event | Effect |
|---|---|
| `order.paid`, `payment.captured` | payment succeeded (matched by order id) |
| `payment.failed` | payment failed (invoice stays open for retry) |
| `payment.authorized` | recorded, no change (capture follows) |
| `refund.processed` / `refund.failed` | refund outcome |
| `payment_link.*` | Phase 9 links still understood |
| `subscription.*` | not used — renewals are ConnectHiveCRM invoices, not Razorpay Subscriptions |

Every delivery: signature over the raw body with the webhook secret (invalid → 400, stored as
rejected), event id unique (duplicate → acknowledged, not reprocessed), processing status stored,
failures retried by the worker.
