# Plans, subscriptions, billing and entitlements

Phase 2 design. Code lives in [backend/app/billing/](../backend/app/billing/); this document is the
policy reference. Everything here is enforced by the backend; the UI only reflects it.

## 1. Catalogue

| Table | Holds |
|---|---|
| `features` | The feature registry: stable key (`core.employee_directory`), name, category, status, and whether the module is **implemented**. The registry is defined in code ([features.py](../backend/app/billing/features.py)) and synced to the table; the console cannot mark a feature implemented. |
| `plans` | Product identity: code, name, category (product line), status (`draft` / `active` / `archived`), public visibility, display order, current published version. |
| `plan_versions` | Commercial terms: interval (`monthly` / `yearly` / `one_time`), currency, price in **integer minor units**, trial days, limits (employees, admins, users, storage MB, API requests/month; NULL = unlimited). |
| `plan_features` | Which features a version grants, with an optional per-feature quantity. |

Rules:
- At most one **draft** version per plan; published versions are immutable (a database index and the service enforce it).
- Editing a published plan's price, limits or features creates or updates its draft. Customers see nothing until it is published.
- Publishing supersedes the previous version **for new subscriptions only**. Every subscription item and invoice line points at the version it was sold under, so agreed terms and issued invoices never change.
- Archiving hides a plan and blocks new subscriptions. Subscribers keep it. Nothing is deleted.
- Validation (API and database CHECKs): 3-letter currency, price ≥ 0 and ≤ 10¹² minor units, trial 0–365 days (none on one-time plans), non-negative limits, admin limit ≤ user limit, known active features, at least one feature to publish.
- Category = product line. A subscription holds at most one live plan per category: one HRMS **base** plan (`hrms`) plus optional **add-ons** (`recruitment`, `projects`, …). Limits come from the base plan.

The migration seeds the example catalogue (Foundation, Strength, Growth, Recruitment Pro/Advanced,
Project Management Basic/Pro/Advanced) with illustrative INR prices, and an unlisted **Enterprise
(custom)** plan with no limits.

## 2. Subscriptions

One `subscriptions` row per tenant (current state) with `subscription_items` (base + add-ons, each
with the price agreed at the time) and an append-only `subscription_events` history. Billing mode:

- **provider** — self-service; charged through the payment provider.
- **manual** — managed by the platform owner under an agreement; no invoices or charges. Companies that existed before Phase 2 were moved to Enterprise/manual so nothing they used was blocked.

New companies start a trial on `DEFAULT_TRIAL_PLAN_CODE` (Foundation) at registration, in provider mode.

### State machine

All transitions are declared once in [lifecycle.py](../backend/app/billing/lifecycle.py) and every change goes through it.

```mermaid
stateDiagram-v2
  [*] --> trialing: registration
  trialing --> active: paid
  trialing --> expired: trial ends unpaid
  trialing --> cancelled: cancel
  active --> past_due: renewal payment failed
  past_due --> active: payment succeeded
  past_due --> grace_period: PAST_DUE_DAYS later
  grace_period --> active: payment succeeded
  grace_period --> expired: GRACE_PERIOD_DAYS later
  active --> cancel_at_period_end: cancel
  cancel_at_period_end --> active: resume
  cancel_at_period_end --> cancelled: period ends
  active --> cancelled: cancel now
  cancelled --> active: reactivate / paid
  expired --> active: reactivate / paid
  active --> suspended: suspend (any state)
  suspended --> active: unsuspend (restores previous state)
```

### Access policy per state

| State | Feature access | Notes |
|---|---|---|
| trialing, active, past_due, cancel_at_period_end | **full** | past_due keeps working while payment is retried |
| grace_period, cancelled, expired | **read-only** | data stays visible (and exportable); writes are refused |
| suspended | **none** | platform action, reason required |

The subscription and billing pages stay reachable in every state so an admin can pay or restart.
Data is never deleted because a subscription ends. Phase 1 tenant **deactivation** is separate and
stronger: it blocks sign-in entirely.

### Changes

| Request | Policy |
|---|---|
| Switch plan during a trial | Immediate, free; the trial continues |
| Pay during a trial / restart after cancelled, expired, past due | Checkout for the chosen plan; a new period starts when payment succeeds |
| **Upgrade** (higher monthly-equivalent price) | Checkout; applied only after a verified payment. Unused time on the current paid period is credited pro rata by elapsed seconds, rounded down, capped at the new charge |
| **Downgrade** | Scheduled for the end of the period; applied by the billing job before the renewal invoice |
| Usage above the target plan's limits | Warned with the numbers; needs explicit acknowledgement. Existing records are kept; new ones of that kind are blocked until usage is below the limit |
| Cancel | Active: at period end (resumable). Trial: immediately |
| Add-ons | Platform owner only (not self-service yet) |
| Platform manual change / cancel / reactivate / suspend / unsuspend / trial extension | Reason required, audited as platform events; manual changes create no charge. Trials can be extended up to 90 days ahead |
| Overrides | Per-tenant grant/removal of a feature or a different limit, with reason and optional expiry; revocable; audited |

Every mutating endpoint accepts an `Idempotency-Key` header; it is stored on the resulting
subscription event (unique per subscription), so retries and double clicks return the first result.

## 3. Entitlements

[entitlements.py](../backend/app/billing/entitlements.py) is the single decision point. A feature is
allowed only if every check passes, evaluated in this order (first failure is the reason):

| # | Check | Denial code |
|---|---|---|
| 1 | Tenant active | `TENANT_INACTIVE` |
| 2 | Subscription exists and its state grants access (read-only states refuse writes) | `SUBSCRIPTION_INACTIVE` |
| 3 | A live plan item or an unexpired override grants it, and no override removes it | `FEATURE_NOT_INCLUDED` (with public plans that would include it) |
| 4 | The module is implemented | `FEATURE_NOT_IMPLEMENTED` |
| 5 | The user's role has the feature's permissions (when a user is given) | `PERMISSION_DENIED` |
| — | A specific write within plan limits (see usage) | `USAGE_LIMIT_EXCEEDED` |

Routes declare `Depends(require_feature(key, write=...))` next to their permission checks; denials are
`403 entitlement_denied` with `{reason, feature_key, limit, usage, upgrade_plans}`. Decisions are read
from the database on each request (three small indexed queries), so plan, subscription and override
changes take effect immediately. `GET /company/entitlements` returns every decision for the UI.

Currently implemented and gated: `core.employee_directory` (employees, dashboards) and
`core.org_structure`. Every other registered feature reports "coming soon".

## 4. Usage and limits

| Limit | Counts | Enforcement |
|---|---|---|
| `employees` | Employee records with `archived_at IS NULL` (any status) | Per-tenant gauge in `usage_counters`, changed in the same transaction as the insert/archive with one conditional `UPDATE … WHERE quantity < limit RETURNING`. Row locking makes concurrent creates queue and re-check, so N parallel requests cannot overshoot (tested with 8 parallel creates near the limit). A rolled-back insert rolls back its reservation |
| `admins` | Active Company Admin memberships | Subscription row locked, then counted |
| `users` | Active memberships | Subscription row locked, then counted |
| `storage_mb`, `api_requests_monthly` | — | Stored on plans; enforced when the documents module and public API exist |

Gauges are reconciled against the authoritative tables by the billing job each pass (and by
`POST /platform/billing/reconcile-usage`), correcting drift from writes that bypass the services
(seed scripts, manual SQL). Usage views read the gauge, never count all records per request.

## 5. Payments

### Provider abstraction

[providers/](../backend/app/billing/providers/) defines `create_customer`, `create_checkout_session`,
`charge` (renewals), `retrieve_payment_status`, `refund`, `verify_webhook` and `parse_webhook`
(normalised events: `payment.succeeded`, `payment.failed`, `payment.refunded`). Subscription logic
uses only this interface. **No real provider adapter exists yet.**

The `mock` adapter (`BILLING_PROVIDER=mock`, refused in production) simulates a provider:
checkout opens a page labelled *Simulated payment*; choosing success or failure makes the backend
build a webhook signed exactly like a real one and send it through the normal verification and
processing path. Renewals settle with `MOCK_RENEWAL_OUTCOME`. Every invoice and payment it produces
has `is_simulated = true`, is badged in the UI, and is excluded from revenue.

### Checkout

1. One transaction: open invoice (sequence number `INV-<year>-NNNNNN`, frozen line descriptions, integer totals, tax at `BILLING_TAX_RATE_BP`), pending payment, `checkout_started` event.
2. After commit, the provider is called (never inside a transaction). On failure the invoice is voided, the payment marked failed, and the API returns `502 payment_provider_error`; nothing else changes.
3. The subscription changes only when a verified `payment.succeeded` arrives. A browser redirect proves nothing.

### Webhooks (`POST /api/v1/webhooks/billing/{provider}`)

- Signature verified (mock: HMAC-SHA256 over `timestamp.body`, 5-minute tolerance, constant-time compare). Invalid deliveries are stored as `rejected` without payload and answered 400.
- Stored under unique `(provider, event_id)` and committed before processing. Redeliveries of processed/ignored events are acknowledged with no effect; failed ones are reprocessed.
- Processing failures are recorded (`attempts`, `last_error`), answered 500 so the provider retries, and retried by the billing job.
- Ordering: payments move forward only (pending → succeeded/failed, failed → succeeded, succeeded → refunded); a late failure for a settled payment is ignored; a renewal failure older than the last applied event cannot move an active subscription to past due. Amount or currency mismatches are ignored and audited.
- No card data is ever received or stored.

### Background job

`python -m app.scripts.billing_jobs [--loop 300]` (the `billing-worker` compose service). Idempotent,
single-runner via a PostgreSQL advisory lock, one transaction per subscription: trial expiry,
past-due → grace → expired, scheduled cancellations, scheduled downgrades, renewal invoices (once per
period) and off-session charges, manual-term rollovers, webhook retries, usage reconciliation.

## 6. Reporting

`GET /platform/billing/overview` separates three kinds of money:

- **Collected (30 days)** — succeeded *real* payments only.
- **Contracted MRR/ARR (estimate)** — agreed prices of paying, provider-billed subscriptions with at least one real paid invoice (yearly ÷ 12; one-time excluded). Excludes trials, manual billing and simulated payments.
- **Simulated payments** — shown separately, never revenue.

## 7. API

| Method | Path | Who |
|---|---|---|
| GET | `/plans` | public |
| GET/POST | `/platform/plans` · GET/PATCH `/platform/plans/{id}` · POST `…/publish`, `…/archive` | `platform:plans:manage` |
| PATCH | `/platform/plan-versions/{id}/features` (drafts only) | `platform:plans:manage` |
| GET | `/platform/features` | `platform:plans:manage` |
| GET | `/platform/subscriptions`, `/platform/subscriptions/{id}`, `…/invoices`, `/platform/billing/overview` | `platform:billing:read` |
| POST | `/platform/subscriptions/{id}/change-plan`, `cancel`, `reactivate`, `suspend`, `unsuspend`, `extend-trial`, `notes`, `overrides`, `overrides/{oid}/revoke` · `/platform/billing/reconcile-usage` | `platform:subscriptions:manage` |
| GET | `/company/subscription`, `…/usage`, `…/invoices`, `…/preview?plan_code=` | `billing:read` (Company Admin, Finance) |
| POST | `/company/subscription/change-plan`, `checkout`, `cancel`, `resume` | `billing:manage` (Company Admin) |
| GET/POST | `/company/subscription/simulated-checkout/{ref}` | `billing:manage`, mock provider only, never in production |
| GET | `/company/entitlements`, `/company/entitlements/{key}` | any member |
| POST | `/webhooks/billing/{provider}` | provider (signature) |
