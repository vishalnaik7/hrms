# Phase 15 — Architecture

Enterprise integrations, automation and platform intelligence, built on the existing FastAPI /
PostgreSQL (RLS) / React stack. Nothing here is a separate service: every feature is a module of the
existing API, worker and web app. See `phase15-initial-audit.md` for what already existed (Phases 11
and 14) and why each addition was chosen.

## 1. Data model (migration `0036`)

| Table | Scope (RLS) | Purpose |
|---|---|---|
| `audit_seals` | tenant rows: that tenant; platform rows (`tenant_id` NULL): platform scope; worker: system | Hash chain over consecutive audit-log id ranges, one chain per scope (`scope` = tenant id or `platform`). Unique `(scope, seq)`. |
| `audit_purges` | as above | Record of every retention removal (through which seal, rows removed, retention used). |
| `worker_job_runs` | system / platform only | One row per failed worker pass, per pass that processed something, and per periodic pass. Error = exception class name only. Kept 14 days. |
| `api_metrics` | read: tenant (own rows) / platform / system; write: system only | Per-minute request counts per route template and status class (count, total ms, max ms). Kept 30 days. |
| `platform_feature_flags` | read: everyone; write: platform / system | Platform-wide switches (`ai_generation`, `outbound_deliveries`, `inbound_webhooks`, `email_delivery`). Missing row = on. |
| `platform_incidents`, `platform_incident_updates` | read: everyone; write: platform / system | Incidents with a public message and a timeline. |
| `notification_category_settings` | tenant only | Per company and category: e-mail on/off, push on/off, optional subject and intro paragraph. |

Other changes in `0036`:

- `integration_connections.status` may be `suspended` (circuit breaker).
- `REVOKE UPDATE, DELETE, TRUNCATE` on `audit_logs`, `audit_seals`, `audit_purges` from the
  application role `hrms_app`: the trail is insert-only for the application.
- `audit_purge(scope, through_seq, retention_days)`: a `SECURITY DEFINER` function, the only path
  that deletes audit rows. It refuses retention under 365 days, refuses a seal whose rows are inside
  the retention period, refuses a caller whose RLS scope is not `system` or that tenant, and refuses
  a retention value that differs from the company's own setting. Every call writes an
  `audit_purges` row.
- Seven new permissions (`audit:export`, `audit:manage`, `operations:read`,
  `notifications:manage`, `platform:operations:read`, `platform:flags:manage`,
  `platform:incidents:manage`), synced into the RBAC catalogue. HR Admin gains `operations:read` and
  `notifications:manage`; Company Admin and Platform Owner hold all of their scope's permissions.

The downgrade reverses all of it (`suspended` connections become `failing` and disabled).

## 2. Audit trail

```
request / service ──record()──► audit_logs (INSERT only; sensitive keys masked first)
                                     │
worker periodic ──seal_all()──► audit_seals  (rows older than 1 h, ≤ 20 000 per seal,
                                     │        digest = sha256(prev | scope | seq | range | count | rows_digest))
admin "Verify" ──verify()─────► recompute every unpurged range and the chain
worker periodic ──apply_retention()──► SELECT audit_purge(...)  (whole expired seals only)
```

- **Masking** (`audit_service.mask`): keys named password, secret, token, API key, OTP, card / account
  number, PAN, Aadhaar, passport, CTC, authorization, cookie (with any prefix such as `client_`) are
  replaced by `•••` at any depth, both when written and when read. Values are never parsed for
  secrets; the rule is by key name.
- **Categories**: authentication, access, employees, payroll, approvals, workflows, integrations,
  exports, administration — action-prefix rules evaluated in SQL, so filtering and pagination stay
  in the database.
- **Export**: CSV, at most 50 000 rows, requires `audit:read` + `audit:export`; the export is itself
  audited (with its filters) before the file is streamed.
- **Tamper evidence**: verification detects changed rows, missing rows, a broken chain or a changed
  seal. It cannot prevent a database superuser from changing data; it makes such a change visible.

## 3. Operations dashboard

`GET /operations/overview` aggregates the company's own rows for a 1–92 day window (default 30):
workflow runs by status and the most failing workflows, approvals (pending, past SLA, escalated,
decided on time), integration connection states, webhook delivery success, notification e-mail /
push status, failed background jobs (report runs, imports, payroll batches, malware scans, workflow
runs) and the API summary (requests, 5xx rate, daily trend, slowest routes). The department filter
applies to workflow runs and approvals. All figures are `COUNT`/`SUM` queries on indexed columns;
nothing is cached across companies. CSV export requires `reports:export` and is audited.

It does not repeat the Phase 14 enterprise dashboard (people, payroll, leave KPIs); it covers
platform operations only.

## 4. Request metrics and worker job runs

- The HTTP middleware calls `ops_service.observe(tenant, method, route template, status, ms)`: an
  in-memory counter keyed by minute. Every 30 s a daemon thread flushes it with one upsert per key
  (`count += n`, `max = greatest(...)`). The route template (`/api/v1/employees/{id}`) is stored,
  never the concrete path or query string. Disabled with `API_METRICS_ENABLED=false`.
- Worker jobs are wrapped with `@ops_service.tracked(name)`; the platform console shows runs,
  failures, processed counts and a "stale" warning when no periodic pass finished in 30 minutes.

## 5. Platform controls

- **Feature flags** are checked at the point of work: `deliver_pending` (outbound), the inbound
  endpoint (answers 503 so senders retry), `send_pending_emails`, and AI generation in the assistant,
  drafts and AI-ops. Switched off, work is paused and kept, never dropped and never reported as sent.
  Every change needs a reason and is audited.
- **Incidents**: the platform opens and updates incidents; `GET /incidents/active` gives signed-in
  company users the public fields only (no internal author e-mails), shown as a banner.
- **Platform operations** lists per-company counts (users, employees, requests, errors, failed
  deliveries / e-mails / pushes / workflow runs) and a health label. It never returns employee or
  user records: tenant data access by the platform is unchanged from earlier phases.

## 6. Integrations

- Provider catalogue with categories (HR/payroll, accounting, calendar, e-mail, messaging, identity,
  storage, ATS, documents, AI, billing, custom) and an availability per category: installation
  integration, built-in adapter, through signed webhooks, or not available. No vendor connector is
  claimed.
- Per-connection timeout (2–30 s, default 10); a timeout is a retryable failure.
- Circuit breaker: after `INTEGRATION_CIRCUIT_THRESHOLD` (default 20) consecutive failures the
  connection is disabled with status `suspended`, audited and the owners are notified; re-enabling
  resets it to `unverified`.
- Inbound payload validation (event id / name pattern, `data` must be an object of ≤ 50 keys) on top
  of the existing signature, timestamp window and replay protection.
- **Calendar feed** (`calendar_feed` provider): an iCalendar (RFC 5545) feed of company holidays
  and/or approved leave, optionally one department. The link contains a random token shown once
  (compared in constant time); leave entries carry only "<name>: on leave" and the dates, never the
  type or reason. Rate-limited to 30 reads per minute per feed.
- Company-wide delivery log (`GET /integrations/deliveries`) with retry and an "explain" action.

## 7. Workflows

The engine (Phases 8 and 11) already had conditions, branches, multi-level and parallel approvals,
delegation, escalation, SLA, retries, versioning, history and audit. Phase 15 adds:

- Scheduled triggers `employee.probation_ending` (company setting `probation_months`; raised 14 days
  ahead, once per employee and end date) and `performance.review_due` (self / manager stage due
  within 3 days).
- Templates: offboarding handover, expense finance review (> 25 000), asset acknowledgement,
  document expiry reminder, self-review and manager-review reminders, probation confirmation
  (manager approval → HR approval → HR task). Templates create drafts; approvals never change an
  employee's status by themselves.
- A read-only flow map in the editor (trigger → steps, branch targets, jumps, approvals and
  escalation).

## 8. AI-assisted operations

`ai_operations_service` reuses the existing provider adapter, company opt-in, limits and usage log.
For each task it builds a deterministic answer first (the fallback), then asks the model only when
AI is configured, the company opted in and the `ai_generation` flag is on. Input is wrapped as data
(`<input>…</input>`); output must validate against a Pydantic model or the fallback is shown and the
outcome logged as `invalid_output`.

| Endpoint | Data given to the model | Guarantees |
|---|---|---|
| approval summary | counts, ages, workflow names of the caller's own pending approvals | no person names; decides nothing |
| classify query | the caller's text | grievances (keyword rule) always go to a person, whatever the model says |
| explain delivery | provider, event, attempts, HTTP status, error text | needs `integrations:manage`; own company only |
| report request | the caller's report catalogue | definition validated and compiled; never run or saved |

## 9. Rate limiting and performance controls

- General API limit: `API_RATE_LIMIT_PER_MINUTE` (default 1200) per bearer token, or per client IP
  without a token; `429` with `Retry-After`. Health checks are exempt. Existing per-endpoint limits
  (sign-in, registration, AI, feeds) are unchanged.
- Slow-query log: statements slower than `DB_SLOW_QUERY_MS` (default 500) are logged as SQL text
  only (first 500 characters); parameters are never logged.
- Existing pool limits, pagination, background exports and indexes from Phase 1 / Phase 14 apply.
  The new tables are keyed for their access paths (`(scope, seq)`, `(bucket, scope, method, route,
  status_class)`, job/time).
