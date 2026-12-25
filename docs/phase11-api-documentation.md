# Phase 11 API

All endpoints are under `/api/v1`, need a company host and a bearer token unless marked public, and
return the standard error envelope (`{"error": {"code", "message", "details", "request_id"}}`).
Permissions and plan features are enforced on the server. The OpenAPI schema at `/api/docs` lists
request and response shapes in full.

## Enterprise dashboard

| Method | Path | Access | Notes |
|---|---|---|---|
| GET | `/enterprise-dashboard` | `dashboard:org` (company) or `dashboard:team` (reporting line) | Query: `start`, `end` (≤ 366 days, default last 30), `department_id`, `location_id` (must belong to the company). Returns `scope`, period and `sections[]` with `metrics[]` (`key`, `label`, `value`, `unit`, `secondary`, `link`) and `series[]` (`points: [label, value][]`), or `available=false` + `reason`. |
| GET | `/enterprise-dashboard/export` | as above + `reports:export` | Same query; formula-safe CSV of the visible figures; audited (`enterprise_dashboard.exported`). |

## Workflows (additions)

| Method | Path | Access | Notes |
|---|---|---|---|
| GET | `/workflows/templates` | `workflows:manage` | Templates with `available` / `reason` (`not_in_plan`, `not_implemented`). |
| POST | `/workflows/templates/{key}` | `workflows:manage`, plan | Creates a **draft** workflow (201). 409 with the reason code if unavailable. |
| POST | `/workflows/runs/{id}/pause` · `/resume` · `/cancel` | `workflows:manage`, plan | 409 `invalid_transition` when not allowed. Audited. |
| GET | `/workflows/catalog` | `workflows:manage` | Triggers now include `about_employee`. |
| POST | `/workflow-approvals/{id}/decision` | named approver | New: 409 `run_paused` while the run is paused. Items in `/workflow-approvals` include `escalated`. |

Approval step definition (new optional fields):

```json
{"type": "approval", "approver": {"kind": "manager"}, "title": "…", "timeout_days": 7,
 "additional_approvers": [{"kind": "role", "role_id": 3}], "mode": "all",
 "escalate_to": {"kind": "user", "user_id": "…"}, "escalation_days": 3}
```

New triggers: `recruitment.stage_changed` (fields `department_id`, `stage_key`, `stage_kind`),
`recruitment.feedback_submitted` (`department_id`, `recommendation`), `recruitment.offer_accepted`
(`department_id`), `project.member_added` (`department_id`, `location_id`, `project_role`),
`project.completed` (`department_id`), `schedule.weekly` (Mondays), `schedule.monthly` (1st).

## AI governance

| Method | Path | Access | Notes |
|---|---|---|---|
| GET | `/assistant/governance?days=30` | `ai:usage:read`, `ai.policy_assistant` plan | Provider/model (no key), settings, prompt version fingerprints, requests, failures, `latency_ms.p50/p95`, tokens, `estimated_cost` (null without prices), quota, by outcome, by model, tool calls. |
| PATCH | `/assistant/governance` | `ai:knowledge:manage` | Any of `policy_answers_enabled`, `assistant_actions_enabled`, `daily_request_limit`, `monthly_token_quota`, `input_price_per_mtok`, `output_price_per_mtok`, `price_currency` (ISO 4217). A change creates a new version; no change → no version. |
| GET | `/assistant/governance/history` | `ai:usage:read` | Versions with settings, prompt fingerprints, who and when. |

Behaviour changes: `POST /assistant/chat` → 403 `ai_feature_disabled` when actions are off; tools are
hidden; `POST /assistant/policy-questions` returns passages without generation when answers are off;
both return 429 when the monthly token quota is used up. `GET /assistant/status` includes
`actions_enabled`.

## Reports

| Method | Path | Notes |
|---|---|---|
| POST | `/reports/library/runs` | Body adds `format`: `csv` (default), `xlsx`, `pdf`. |
| POST | `/reports/library/saved/{id}/run` | Optional body `{"format": "xlsx"}`. |
| POST | `/report-builder/reports/{id}/export?format=xlsx` | Custom reports in any format. |
| GET | `/reports/library/runs/{id}/download` | Content type and extension follow the run's format. |

New definition keys: `recruitment_funnel`, `project_delivery`, `payroll_summary`, `workflow_runs`,
`ai_usage` (see `GET /reports/library/definitions` for columns, filters and availability).

## Notifications

| Method | Path | Access | Notes |
|---|---|---|---|
| GET | `/notifications?module=leave&read=unread` | own inbox | `module` = type prefix; `read` = `all` / `unread` / `read`. Items include `email_status`, `push_status`. |
| GET | `/notifications/modules` | own inbox | `[{module, total, unread}]`. |
| GET | `/notifications/delivery?days=7` | `audit:read` | Counts by channel and status, stuck pending, failures by type. |
| POST | `/notifications/delivery/retry-failed?days=7` | `org:settings:manage` | Re-queues failed e-mail copies; returns `{"queued": n}`; audited. |

## Integrations

| Method | Path | Access | Notes |
|---|---|---|---|
| GET | `/integrations` | `integrations:manage` | `system[]` (installation integrations, read-only), `providers[]`, `events[]`, `connections_available`, `connections[]` (never secrets). |
| POST | `/integrations/connections` | `integrations:manage`, `workflows.workflow_automation` | `{provider, name, config, secret?}`. Webhook: `config.url` (https, public), `config.events` (1–30). Slack: `secret` = incoming-webhook URL. Inbound: no config. Response includes a generated `secret` once and, for inbound, `endpoint`. 409 `duplicate_name`. |
| PATCH | `/integrations/connections/{id}` | same | `name`, `config`, `enabled`, `secret` (entered secrets only). Config/secret changes reset status to `unverified`. |
| POST | `/integrations/connections/{id}/rotate-secret` | same | Generated secrets; new one shown once. |
| POST | `/integrations/connections/{id}/test` | same | Sends a real `integration.test` event; returns `{ok, status, message}`. 409 `not_testable` for inbound. |
| DELETE | `/integrations/connections/{id}` | same | Deletes the connection and its delivery log. |
| GET | `/integrations/connections/{id}/deliveries?status=failed` | same | Paged delivery log (no payload bodies). |
| POST | `/integrations/deliveries/{id}/retry` | same | Failed outbound event deliveries only. |
| POST | `/integrations/inbound/{id}` | **public**, signed | Headers `X-CHCRM-Timestamp` (unix seconds, ±5 min) and `X-CHCRM-Signature: v1=<hex HMAC-SHA256(secret, "<timestamp>.<body>")>`; JSON body with `event_id` and `event`. 202 `accepted` / `duplicate`; 400 for anything else (no detail); 429 above 120/min per endpoint. Host must be the connection's company. |

Outbound webhook request: `POST <url>` with headers `X-CHCRM-Delivery`, `X-CHCRM-Timestamp`,
`X-CHCRM-Signature` (same scheme) and body:

```json
{"delivery_id": "evt:123:<connection>", "event": "leave.approved", "event_label": "Leave request approved",
 "company": "Acme", "occurred_at": "2026-10-30T10:00:00+00:00",
 "subject": {"type": "leave_request", "id": "…"}, "employee_id": "…",
 "data": {"department_id": "…", "leave_type_id": "…", "days": 2.0, "start_date": "2026-11-02"}}
```

## Other changed responses

- `GET /projects/{id}/workload` rows include `away_days_next_14`.
- `GET /headcount/summary` includes `recruitment_pipeline[]` and `recruitment_pipeline_unavailable`.
- `GET /workflows/runs*` include `paused_from`; run statuses add `paused`, `cancelled`.
