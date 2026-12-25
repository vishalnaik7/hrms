# Phase 17 — SaaS Tenant Administration

## 1. Per-tenant usage (platform console)

`GET /platform/tenants/{id}/usage` requires `platform:tenants:read`. Counts are read in an
elevated, audited database scope, because the platform role cannot read tenant tables directly.

| Block | Content |
|---|---|
| People | Employees (not archived), active users |
| Storage | Stored files and bytes (`stored_files`) |
| API (7 days) | Requests, 5xx, 4xx, server-error rate, average latency, last request |
| Jobs (30 days) | Workflow runs, report runs, payroll runs and integration deliveries, by status |
| Subscription | Status, plan name and code, period end |
| Entitlements | Enabled features; features granted or removed by an override |
| Limits | Used / limit, whether enforced or overridden, and a warning level |
| Health | `ok` / `warning` / `critical`, with an indicator per signal |

The response holds counts and settings only. It contains **no employee or user records**; the
E2E test checks that no `@acme.example.com` address appears.

The tenant detail page shows three cards (Usage, Health, Limits & entitlements) and the
administrative history.

## 2. Administrative history

`GET /platform/tenants/{id}/history` requires `platform:audit:read`. It returns platform audit
entries whose resource is the tenant or its subscription, or whose metadata names the tenant.
Reasons are shown. Values are masked as in the main audit log.

## 3. Reason required for suspension or reactivation

* `PATCH /platform/tenants/{id}/status` now requires `reason` (3–500 characters).
* The reason is stored in the platform audit entry.
* The button stays disabled until a reason is typed.
* This is a contract change; the migration note is in `phase17-api-developer-guide.md` §3.

## 4. Usage figures and warnings (company Subscription page)

Storage and API usage were hard-coded to 0. They are now measured:
* `storage_mb` = sum of stored file sizes;
* `api_requests_monthly` = API requests in the last 30 days.

These two limits are **shown, not enforced**, and the UI says so. Every usage line has
`warning`:

| Level | When | What the company sees |
|---|---|---|
| `ok` | below 80 % | the normal description |
| `near` | 80 % or more | "Near your plan's limit…" (amber) |
| `at_limit` | exactly at the limit | as for near; at the limit itself, enforced limits block new records |
| `over` | above the limit | red. Enforced limits block new records; existing records are kept. |

No plan is changed automatically and no payment is started. Upgrading stays the company's own
action through the existing preview and checkout (simulated in development).

## 5. Entitlement overrides

The existing override API is reused, not duplicated:
* `POST /platform/subscriptions/{id}/overrides` and `/overrides/{oid}/revoke`;
* a reason is required;
* every action is audited.

The usage view now shows which features come from an override.

## 6. Tenant export and deletion — design only (not implemented)

No destructive automation was built. The proposed procedure for a later, separately approved
phase:

1. **Request**: a platform owner records a deletion request with a reason and a
   customer-confirmed reference. A second platform owner approves it (four eyes).
2. **Export**: a background job builds a per-tenant export:
   * employees, documents, payroll records and the audit log;
   * format: CSV/JSON plus files, encrypted, with a short-lived download link.
   * Completion is audited.
3. **Grace period**: the tenant is deactivated (reason required) for at least 30 days, while it
   can still be restored.
4. **Checks before deletion**:
   * no active legal hold;
   * no unpaid invoices;
   * retention obligations for payroll and tax records are met, or those records are kept;
   * the export was downloaded.
5. **Deletion**: an operator runs it explicitly, tenant by tenant. Files are removed from
   object storage; tenant rows are removed in FK order under system scope. A tombstone stays:
   tenant id, deletion date, the approvers, and a hash of the export manifest.
6. **Backups**: they expire with the normal backup retention. They are not edited.

Status: **design**. Nothing in Phase 17 deletes a tenant.
