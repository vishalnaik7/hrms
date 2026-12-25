# Phase 1 integration report

Checked on **6 December 2026**. For every integration: what the code does (read in the source), what
the automated tests prove (they use documented payload shapes with mock HTTP transports or the
built-in simulators, never a live provider), what is still unproven, and what is needed to close it.

**Credentials present on this machine: none.** `RAZORPAY_*`, `TWILIO_*` and `ANTHROPIC_API_KEY` are
unset, there is no repository `.env`, and no HTTPS tunnel tool (ngrok/cloudflared) is installed.
Nothing below was run against a live provider, and no status here claims a live result.

| Integration | Code | Automated tests (mock/simulator) | Live status |
|---|---|---|---|
| Razorpay (test mode) | Complete | 83 pass (`test_razorpay`, `test_razorpay_orders`, `test_billing_security`, `test_billing_units`, `test_webhooks`) | **Blocked** — no test keys, no tunnel for webhooks |
| Twilio SMS / OTP | Complete | 23 pass (`test_twilio`, `test_sso_otp`) | **Blocked** — no Twilio account |
| AI provider (Anthropic) | Complete, off by default | 34 pass (`test_assistant*`, `test_ai_governance`) | **Blocked** — no API key |
| E-signature | Abstraction + simulated provider only | 10 pass (`test_esignature`) | **Blocked** — no provider chosen |
| GST engine | Engine complete, no rates shipped | 5 pass (`test_tax_invoices`; rounding also in `test_billing_units`) | **Blocked** — no validated tax rules |
| Custom domains | Complete (DNS TXT verification) | 19 pass (`test_domains`) | **Blocked** — needs a real domain, DNS and TLS |

Together these suites run **174 tests, all passing** (one run, 36 s).

## A. Razorpay

| Check | Where | Result |
|---|---|---|
| Checkout order creation | `billing/providers/razorpay.py` (Orders API), `test_razorpay_orders.py` | Verified with mock transport; unique receipt makes retries idempotent |
| Payment verification | server-side `fetch payment` + order match | Verified (mock) |
| Signature validation (checkout) | HMAC-SHA256 of `order_id|payment_id`, `hmac.compare_digest` | Verified |
| Webhook signature validation | HMAC of the **raw** body with the webhook secret, constant-time compare | Verified, incl. tampered body and wrong secret |
| Duplicate webhooks | `x-razorpay-event-id` dedupe in the webhook service | Verified |
| Subscription activation | `order.paid` / `payment.captured` → paid invoice → subscription active | Verified (mock) |
| Failed payments | `payment.failed` → invoice stays open, dunning for checkout-only renewals | Verified (mock) |
| Refunds | permission + reason + confirmation + Idempotency-Key; partial; pending until `refund.processed` | Verified (mock) |
| Audit records | billing events and audit entries for payments/refunds | Verified |
| Live keys refused | `RAZORPAY_MODE=test` requires `rzp_test_` keys; `live` mode refused without approval | Verified (settings tests) |

**Not proven:** a real test-mode order, Checkout popup, verification, signed webhook from Razorpay
and activation (Phase 12/13 remain blocked for the same reason).

**Manual verification steps** (see `docs/phase12-razorpay-setup.md`, `docs/phase13-razorpay-live-test-report.md`):
1. Create Razorpay **test** keys and a webhook secret; put them only in the git-ignored repo-root `.env`
   (`BILLING_PROVIDER=razorpay`, `RAZORPAY_MODE=test`, `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`,
   `RAZORPAY_WEBHOOK_SECRET`).
2. Expose the API over HTTPS (ngrok or cloudflared) and register `…/api/v1/billing/webhooks/razorpay`
   for `order.paid`, `payment.captured`, `payment.failed`, `refund.processed`, `refund.failed`.
3. `docker compose up -d --build`; run `python -m app.scripts.razorpay_live_check` (built in Phase 13).
4. Buy a plan with a Razorpay test card; check the invoice is paid, the subscription active, the
   webhook event stored once; resend the webhook from the dashboard and check it is ignored as a duplicate;
   use a failing test card and check nothing activates; refund and check the refund completes.

## B. Twilio SMS / OTP

| Check | Result |
|---|---|
| OTP generation | 6 random digits; only an HMAC bound to the challenge id is stored; never logged — verified |
| Delivery | Twilio Messages API adapter (form-encoded, Basic auth); `accepted` ≠ delivered; signed status callback (`X-Twilio-Signature`) — verified with mock API |
| Expiry | `OTP_TTL_SECONDS` — verified |
| Retry limits | `OTP_MAX_ATTEMPTS` wrong codes use up the challenge — verified |
| Rate limiting | per number and per IP, plus resend cooldown — verified |
| Invalid OTP | same generic error; no account enumeration on sign-in — verified |
| Provider failure | send errors recorded as failed delivery; feature reports "setup required" when `SMS_BACKEND=none` — verified |
| Configuration validation | `SMS_BACKEND=twilio` without SID/token/sender refuses to start; `console` refused in production — verified |

**Not proven:** a real SMS delivered and a real Twilio status callback.
**Manual steps:** set `SMS_BACKEND=twilio`, `TWILIO_ACCOUNT_SID`, `TWILIO_AUTH_TOKEN`, and
`TWILIO_MESSAGING_SERVICE_SID` or `TWILIO_FROM_NUMBER` in `.env`; expose the API over HTTPS for the
status callback; verify a phone number from the profile page and sign in with the code.

## C. AI provider

| Check | Result |
|---|---|
| Key configuration | `AI_PROVIDER=anthropic` requires `ANTHROPIC_API_KEY` at start-up; default `none` |
| Company opt-in | the provider is used only when the installation has a key **and** the company enabled it |
| Model configuration | environment setting, shown read-only in AI governance |
| Request/response handling | caller text wrapped as data; JSON answers validated against a schema; invalid output and refusals are not shown |
| Timeout / retries | `AI_TIMEOUT_SECONDS`, `AI_MAX_RETRIES` (SDK retries 408/409/429/5xx); timeout → template fallback |
| Token and cost tracking | tokens per request; cost only from administrator-entered prices (no invented prices) |
| Tenant quotas | daily request limit and monthly token quota per company |
| Fallback | without a key the app works; drafts return a labelled template ("not AI output") |

**Not proven:** a live model call. **No live AI response was fabricated.**
**Manual steps:** set `AI_PROVIDER=anthropic`, `ANTHROPIC_API_KEY` (and optionally `AI_MODEL`); enable AI
for one company in its settings; run a policy question and a job-description draft; check the AI
usage page shows tokens and latency.

## D. E-signature

The provider abstraction (`integrations/esignature.py`) covers document creation from a stored
employee document, signature request, status updates, provider webhook handling, storage of the
completed document (scanned like any upload), audit history and failed/declined requests. Only the
**simulated** provider exists; it has no legal effect and production start-up refuses it.
**No real provider was chosen or invented.** To close: choose a provider (e.g. one with an Indian
e-sign/Aadhaar option if required), obtain sandbox credentials, implement its adapter behind the
same interface, and add webhook signature verification for it.

## E. GST engine

`billing/tax.py`: supply type from the seller's and buyer's country/region — `same_region` (the
shape of CGST + SGST), `other_region` (IGST) and `cross_border`; effective-dated tax components per
country with an approval note; each component `taxable × rate_bp / 10 000` rounded half up to the
minor unit; tax snapshots frozen on the invoice; refunds reverse against the invoice's frozen
amounts. Tests use **fixture rates only**.

**No statutory rates ship and no legal compliance is claimed.** To close: have a tax professional
supply and approve the GST components (rates, HSN/SAC applicability, place-of-supply rules,
e-invoicing/IRN if turnover requires it), enter them as effective-dated components, and review
generated invoices before charging customers.

## F. Custom domains

| Check | Result |
|---|---|
| Tenant domain mapping | `tenant_domains` rows; one primary per company |
| Ownership verification | TXT `_chcrm-challenge.<host>` = `chcrm-domain-verification=<token>`, compared in constant time; periodic re-checks |
| DNS verification | resolver lookup with distinct results: ok / not found / mismatch / DNS error |
| Domain-to-tenant routing | only **verified** domains route (`ALLOW_CUSTOM_DOMAINS`); unknown hosts → 404 `unknown_tenant` |
| Invalid domains | malformed names, IP literals, platform/reserved names refused before any lookup |
| Cross-tenant isolation | a hostname belongs to one company (unique); a token issued on one host is refused on another (401, logged) |
| TLS | terminated in front of the app (load balancer / ingress). Not handled in code |

**Needs real infrastructure:** a domain you control, the TXT and CNAME records, and certificates
for custom domains (e.g. an ingress with on-demand ACME such as Caddy or cert-manager, or a managed
load balancer). Steps are in `docs/production-readiness.md` §7.

## Missing credentials and decisions (summary)

| Needed | For |
|---|---|
| Razorpay test key id, key secret, webhook secret + HTTPS tunnel | Razorpay live test-mode verification |
| Twilio account SID, auth token, messaging service or sender number | live SMS/OTP |
| Anthropic API key (and company opt-in) | live AI answers and drafts |
| E-signature provider choice + sandbox credentials | real e-signature |
| Validated GST components from a tax professional | charging tax |
| A real domain, DNS access and TLS setup | custom domains in production |
