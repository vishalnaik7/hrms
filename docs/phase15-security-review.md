# Phase 15 — Security review

Scope: every API, table, worker job and screen added or changed in Phase 15 (see
`phase15-architecture.md`). Method: code review of each new path against the Phase 15 security
requirements, plus the negative tests listed in `phase15-test-report.md`. This is an internal
engineering review, not an external penetration test.

## 1. Tenant isolation

| Control | Evidence |
|---|---|
| Every new tenant table has row-level security; the app role has no `BYPASSRLS` and is not a superuser | `test_rls.py::test_every_tenant_table_has_row_level_security` passes with the 0036 tables; app and tests connect as `hrms_app` |
| `api_metrics` can be written only in system scope (the metrics thread); a company reads only its own rows | RLS `WITH CHECK` system; `test_api_metrics_are_aggregated_and_scoped` |
| Operations overview, delivery log, delivery explanation, notification settings, audit search/export/verify filter by the caller's tenant | `test_operations_overview_counts_only_own_company`, `test_categories_and_search_filter_the_trail`, `test_delivery_explanation_is_per_company` (404 for another company), `test_seals_are_per_company` |
| Calendar feed only on its own company's host and with its token | `test_calendar_feed_token_privacy_and_department_filter`: other host → 404, wrong token → 404, other company's department refused (422) |
| Audit purge cannot reach another company's trail | `audit_purge` checks `app.scope` / `app.tenant_id`; `test_purge_function_refuses_recent_rows_other_companies_and_wrong_retention` |
| No cross-tenant cache | No new cache was added; metrics are keyed by tenant |

## 2. Authorization (RBAC)

| Endpoint group | Required | Negative test |
|---|---|---|
| `/operations/overview` | `operations:read` | employee, manager → 403 |
| `/operations/overview.csv` | `operations:read` + `reports:export` | employee → 403 |
| `/audit-logs/export.csv` | `audit:read` + `audit:export` | HR Admin, manager, employee → 403 |
| `/audit/settings` (PUT), `/audit/verify` | `audit:manage` | HR Admin → 403; employee → 403 |
| `/notifications/company-settings` | `notifications:manage` | employee → 403 |
| `/integrations/deliveries`, `…/explain` | `integrations:manage` (+ assistant use for explain) | HR Admin → 403 |
| `/assistant/ops/report-request` | `reports:build` | employee → 403 |
| `/platform/operations`, `/platform/flags`, `/platform/incidents`, `/platform/audit/verify` | platform scope + the matching platform permission | company admin token → refused (`test_tenant_users_cannot_use_platform_operations`, E2E) |
| `/incidents/active` | any signed-in company user | returns public fields only |
| `/integrations/calendar/{id}.ics` | feed token (no session; calendar apps cannot sign in) | listed in the public-route allowlist with its reason; 30/min per feed |

All new routes are covered by `test_auth_required.py` (no route is public by accident) and
`test_every_route_resolves_its_host_or_is_reviewed`.

## 3. Secrets and sensitive data

- No credentials were added to source. New settings (`INTEGRATION_CIRCUIT_THRESHOLD`,
  `API_METRICS_ENABLED`, `API_RATE_LIMIT_PER_MINUTE`, `DB_SLOW_QUERY_MS`) are not secrets.
- Webhook signing secrets and the feed token are encrypted at rest (existing `secret_store`),
  shown once at creation or rotation, and never returned by list endpoints
  (`test_calendar_feed_token_privacy_and_department_filter` checks the overview).
- Audit metadata masking by key name at write and read (`test_sensitive_metadata_is_masked_at_write_and_read`).
  Values under non-sensitive keys are stored as given; callers must not put secrets under other
  key names (code review found none).
- Worker job runs store the exception class name only; the slow-query log stores SQL text without
  parameters; API metrics store route templates, not paths or query strings.
- Calendar feeds expose only "<name>: on leave" and dates for approved leave — no leave type,
  reason or balance. Platform operations expose counts only.
- AI: approval summaries contain no person names; inputs are wrapped as data; outputs are schema
  validated; the AI never approves, rejects or changes anything (grievances always routed to a
  person, report requests never run or saved).

## 4. Integrity, availability and abuse

- Audit trail is insert-only for the application role (`test_application_role_cannot_change_or_delete_audit_rows`);
  deletion only through `audit_purge` with a minimum of 365 days and the company's own setting.
- Hash-chain verification detects changed rows, forged or missing seals
  (`test_seals_chain_and_verification_detects_changes`).
- General API rate limit per token / IP (`test_general_rate_limit_answers_429_with_retry_after`).
- Circuit breaker stops hammering a failing partner endpoint and alerts the owners.
- Inbound payloads are size- and shape-checked after signature verification.
- Platform switches pause outbound deliveries, inbound webhooks, e-mail and AI during an incident;
  queued work is kept, nothing is reported as delivered.

## 5. Findings

| # | Finding | Severity | Status |
|---|---|---|---|
| F1 | `audit_purge` (SECURITY DEFINER) originally accepted any scope from any caller: a tenant session could have purged another company's sealed, >365-day-old ranges. | High (before release) | **Fixed** in 0036 before release: caller scope and the company's configured retention are checked; covered by a test. |
| F2 | The first masking pattern matched substrings and masked harmless keys (e.g. `salary_structure_id`). | Low (over-masking) | **Fixed**: whole key names only; test asserts the harmless key is kept. |
| F3 | Holiday event UIDs used Python's per-process `hash()`, so calendar apps saw duplicates after restarts. | Low | **Fixed**: SHA-256 based UIDs. |
| F4 | The general rate limit (1200/min per token) will throttle load tests that share one token. | Info | Documented in `scripts/loadtest.py`; set `API_RATE_LIMIT_PER_MINUTE` for load-test environments. |
| F5 | Tamper evidence cannot stop a database superuser; it only detects changes after sealing (rows newer than one hour are not yet sealed). | Info (inherent) | Documented; operational control is restricting the database owner credentials. |
| F6 | The feed token is a bearer secret in a URL (calendar apps require it). Anyone with the link can read the feed until it is rotated. | Info (by design) | Link shown once, rate-limited, rotatable, minimal content. |
| F7 | In-memory API metrics are lost for up to 30 s if a process is killed. | Info | Accepted: metrics are operational, not billing or audit data. |

No open high or medium findings.

## 6. Payment boundary (Phase 13)

Phase 15 did not change payment code, did not reuse any previously exposed credential and did not
enable live payments. The Razorpay live-mode blocker from Phase 13 is unchanged and tracked
separately (`docs/phase13-*`).
