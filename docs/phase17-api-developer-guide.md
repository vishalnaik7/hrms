# ConnectHiveCRM HRMS — API Developer Guide

For developers who integrate with the HRMS API. It describes how the API behaves today. It
makes no promise about future features.

## 1. Base URL and tenant

* The base path is `https://<company>.<domain>/api/v1`. The company is resolved from the
  host name.
* A token issued for one company is refused on another company's address.
* The platform console uses its own address (`admin.<domain>`). It accepts only platform
  tokens.

## 2. Authentication

* Sign in with `POST /auth/login` (`email`, `password`). The response carries a short-lived
  `access_token`. The refresh cookie is renewed with `POST /auth/refresh`.
* Send `Authorization: Bearer <access_token>` on every call.
* Permissions decide what each call returns. A missing permission returns **403**, never an
  empty success.

## 3. Versioning and deprecation policy

* Every endpoint lives under `/api/v1`. Within v1, changes are **additive**: new endpoints,
  new optional request fields, and new response fields. Clients must ignore unknown response
  fields.
* A breaking change within v1 is made only when it is needed for security or correctness. It
  is announced in the release notes with:
  * what changes;
  * why;
  * how to migrate;
  * the date it takes effect.
* Removed or renamed endpoints are kept for at least one release with a documented
  replacement.
* **Phase 17 change (documented exception):** `PATCH /platform/tenants/{id}/status` now
  **requires** `reason` (3–500 characters). Before, it was optional.
  * Why: privileged actions must carry a reason in the audit record.
  * Migration: send a reason. A request without one returns `422 validation_failed`.
  * Who is affected: only platform-console clients. The bundled UI was updated in the same
    release.

## 4. Errors

Every error uses the same envelope:

```json
{"error": {"code": "validation_failed", "message": "…", "details": [{"field": "items.0.manager_id", "message": "…"}], "request_id": "…"}}
```

| Status | Typical `code` | Meaning |
|---|---|---|
| 400 / 422 | `bad_request`, `validation_failed` | The input is invalid. `details` lists each field. |
| 401 | `unauthenticated` | The token is missing or expired. Refresh it, or sign in again. |
| 403 | `forbidden`, `entitlement_denied` | Missing permission, or the plan does not include the feature (`details` gives the reason, e.g. `FEATURE_NOT_INCLUDED`) |
| 404 | `not_found` | The record does not exist **in this company**. Other companies' records always look absent. |
| 409 | `conflict`, `legal_hold`, … | The state does not allow the action, e.g. cancelling an applied change, or completing an erasure under legal hold |
| 429 | `rate_limited` | Wait for the number of seconds in `Retry-After` |
| 5xx | `internal_error` | Retry later with back-off. Quote the `request_id` to support. |

## 5. Request IDs

* Each response carries `X-Request-ID`. You may send your own (up to 64 characters);
  otherwise one is generated.
* The same ID appears in the error body and in the server logs. Quote it when asking for help.

## 6. Pagination

* List endpoints take `page` (from 1) and `page_size` (usually at most 100, default 25 or 50).
* They return `{items, total, page, page_size, pages}`.
* Keep the same filters and sort while paging. Lists that sort by a non-unique value (for example
  attendance by date and name) break ties by the record id, so a page does not repeat or skip
  rows when other values are equal.

## 7. Idempotency

* Endpoints that move money or create billing records accept `Idempotency-Key` (8–80
  characters). A retry with the same key returns the original result and performs nothing new.
* Scheduled org changes are validated as a whole batch. A failed request saves nothing, so you
  can simply retry it.
* Workflow runs are de-duplicated per event. Retrying a failed run re-uses the run's step
  idempotency keys. External actions are never replayed without that check.

## 8. Outgoing webhooks

* Events are posted as JSON with these headers:
  * `X-CHCRM-Delivery`: a unique delivery id; use it to de-duplicate.
  * `X-CHCRM-Timestamp`: Unix seconds.
  * `X-CHCRM-Signature: v1=<hex>`.
* The signature is `HMAC-SHA256(secret, timestamp + "." + raw_body)`.
* Verify the signature with a constant-time comparison. Reject timestamps older than 5 minutes.
* Answer with a `2xx` within the configured timeout. Other answers are retried with back-off and
  appear in the company's delivery log.

## 9. Phase 17 endpoints

| Endpoint | Permission |
|---|---|
| `GET/POST /org/cost-centers`, `PATCH /org/cost-centers/{id}`, `PUT /org/departments/{id}/cost-center` | Read: `org:read`. Write: `org:changes:manage` |
| `GET/POST /org/changes`, `POST /org/changes/{id}/cancel` | `org:changes:manage` |
| `GET /privacy/classification` | `audit:read` or `privacy:manage` |
| `GET/POST /privacy/requests`, `PATCH /privacy/requests/{id}` | `privacy:manage` |
| `GET/POST /privacy/legal-holds`, `POST /privacy/legal-holds/{id}/release` | `privacy:manage` |
| `GET /privacy/employees/{id}/access-history` | `audit:read` |
| `GET /workflows/insights`, `/workflows/bottlenecks`, `/workflows/{id}/versions`, `/workflows/{id}/compare?from=&to=` | `workflows:manage` |
| `GET /platform/tenants/{id}/usage` / `/history` | `platform:tenants:read` / `platform:audit:read` |

## 10. Troubleshooting

| Symptom | Likely cause |
|---|---|
| 401 straight after sign-in | Wrong host: the token belongs to another company's address |
| 403 `entitlement_denied` | The company's plan does not include the module. See Subscription. |
| 404 for a record you can see in another company | Expected: records never cross companies |
| 409 `legal_hold` when closing an erasure request | Release the hold first, with a reason |
| 422 on `/org/changes` | Read `details`. Backdated dates, reporting loops and duplicate employees are refused. |
| 429 | Back off for `Retry-After` seconds; do not retry in a tight loop |
| Webhook signature mismatch | Sign the **raw** body bytes, not re-serialised JSON |

OpenAPI (`/api/docs`) is available in development. In production it is off unless it is
enabled explicitly.
