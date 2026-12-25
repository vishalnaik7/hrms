# Phase 13 security review — Razorpay billing

Reviewed on **1 Nov 2026** by reading the code and configuration (not earlier docs).

## Credentials

| Check | Finding |
|---|---|
| Exposed secret from an earlier chat | Treated as **compromised**. It is not present anywhere in this environment and must not be reused: the Test API key secret must be **regenerated** in the Razorpay dashboard before any test. |
| Where secrets may live | Only the git-ignored `.env` (repository root for Docker Compose, `backend/.env` for a native run) or a secret manager. `docker-compose.yml` interpolates `${RAZORPAY_*:-}`; it contains no values. |
| `.env` ignored | `.gitignore` lists `.env`, `.env.local`, `*.local`. This folder is **not a Git repository**, so "never committed" cannot be checked with Git here; no `.env` file currently exists. |
| Secrets in the repository | Scan for `rzp_(test|live)_` followed by 12+ characters over source, docs, YAML and examples: **no matches**. Tests use obvious fakes (`rzp_test_key`). |
| Where the backend reads secrets | Only `app/billing/providers/razorpay.py` (HTTP Basic auth to Razorpay; HMAC keys). No other module touches them. |
| Browser exposure | Checkout responses carry the public key id and order id only (asserted in tests). The secret never leaves the backend. |
| Logging | The request log records method, path, status and duration only — no bodies, headers or query strings. Razorpay error messages are Razorpay's `description` field (trimmed), never request data. The live-check script prints a SHA-256 fingerprint of the key id, never a secret. |
| Mode | `RAZORPAY_MODE=live` and `rzp_live_` key ids make the backend refuse to start. |

## Payment integrity

| Threat | Control | Evidence |
|---|---|---|
| Browser chooses the amount | Amount = server invoice total from plan pricing; request has no amount field (extra fields ignored) | `test_order_is_server_priced…` |
| Forged success callback | Checkout signature HMAC-SHA256(key secret, `order|payment`), constant-time compare; failure audited, Razorpay not called | `test_invalid_signature_is_refused_and_audited` |
| Valid signature for another amount/order | Payment fetched from Razorpay with our credentials; order id, amount and currency must match | `test_amount_or_order_mismatch_is_refused` |
| Another company's order | Order looked up within the caller's company; unknown and foreign look identical (404); `billing:manage` required | `test_other_company_cannot_touch_the_order` |
| Double settlement (verify + webhook, duplicates, retries) | Payment row locked; states only move forward; webhook event ids unique; one invoice per purchase | duplicate verification / webhook tests |
| Capture race with Razorpay auto-capture | **Fixed in Phase 13**: a failed capture call re-reads the payment and trusts Razorpay's status (previously the customer saw an error for a successful payment); the re-read is checked again for amount and order | `test_capture_race_with_auto_capture_is_not_an_error` |
| Genuine capture failure | Re-read still `authorized` → result `pending`, nothing activated; Razorpay unreachable → 502 `payment_provider_error`, payment untouched | `test_genuine_capture_failure_never_activates` |
| Unsigned / tampered webhooks | Signature over the raw body with the webhook secret; rejected deliveries stored as `rejected`, 400 | Phase 9 + Phase 12 webhook tests |
| Oversized webhook bodies | Global 1 MB request-body limit | middleware |
| Paid features without payment | Features follow subscription status only; status changes only through verified paths | lifecycle tests |
| Refund abuse | Platform billing staff only; ≤ refundable amount; idempotent receipt; success only via signed webhook | Phase 9 refund tests |

## Frontend

- Content-Security-Policy allows only `https://checkout.razorpay.com` (script), `https://api.razorpay.com`
  and `https://checkout.razorpay.com` (frames), `https://api.razorpay.com` and
  `https://lumberjack.razorpay.com` (connections) and `https://*.razorpay.com` images.
  **Not yet verified against the real Checkout** — if the real modal needs another Razorpay origin, the
  browser console will show a CSP violation during the live test and the policy must be widened to
  that origin only.

## Open items

1. Live test-mode verification (orders, Checkout, webhooks, refunds) — blocked on rotated credentials
   and a tunnel (see `phase13-razorpay-live-test-report.md`).
2. GST rates are not configured; tax lines show 0 until the operator configures them.
3. Off-session renewal charging is not implemented (checkout-based renewals); Razorpay Subscriptions
   would need separate approval.
