# Phase 11 architecture

Phase 11 adds no new infrastructure: the same FastAPI app, PostgreSQL (row-level security), Redis
(cache and rate limits, with in-memory fallback), the existing worker loop and the React SPA. One new
Python dependency: `openpyxl` (Excel exports). Four migrations: `0027`–`0030`.

## Building blocks

```
             ┌────────────── API (FastAPI, tenant from Host + token, RBAC + plan checks) ──────────────┐
 Browser ──► │ /enterprise-dashboard   /workflows/*   /assistant/governance   /reports/library/*       │
             │ /integrations/*         /notifications/*  (+ public signed POST /integrations/inbound/:id)│
             └───────────────┬───────────────────────────────────────────────┬────────────────────────┘
                             │ same transaction                               │
                 business change ──► domain_events (outbox, only if a workflow │ or integration listens)
                                                                              │
             ┌──────────────── worker (system session, narrowed per tenant with RLS) ─────────────────┐
             │ dispatch_events ─► workflow executions (+ parallel approvals, escalation, pause/cancel) │
             │                 └► integration_deliveries (one per event × subscribed connection)       │
             │ run_executions · expire_approvals (escalate once) · raise_scheduled_events (+ weekly/    │
             │ monthly) · deliver_pending (signed HTTP via safe_http, retries) · report runs (CSV/XLSX/ │
             │ PDF) · e-mail / push senders                                                             │
             └─────────────────────────────────────────────────────────────────────────────────────────┘
```

## Unified enterprise dashboard (`enterprise_dashboard_service`)

- One endpoint returns *sections* (workforce, attendance and leave, payroll, recruitment, projects,
  pending approvals, workflows, AI, performance). Each section is computed only if the plan includes
  the module **and** the viewer has the permission that already protects that data; otherwise the
  section carries `reason` (`not_in_plan`, `no_permission`, `not_implemented`).
- Scope: `dashboard:org` → company; `dashboard:team` → the viewer's reporting line (people-based
  sections only). Department/location filters narrow employees (requisitions and projects through
  their department); filter IDs are checked against the caller's company.
- All figures are aggregate SQL over live tables with an explicit `tenant_id` predicate in addition
  to RLS. Results are cached in Redis for 60 s per company + permission set + filter
  (`ENTERPRISE_DASHBOARD_CACHE_SECONDS`).
- Every metric carries a `link` to the existing list screen (drill-down). CSV export
  (`reports:export`) writes exactly the visible figures, formula-safe, and is audited.

## Workflow engine extensions (`workflow_service`, `workflow_catalog`, `workflow_templates`)

- **Parallel approvals:** an approval step may name up to four `additional_approvers`; each gets a
  `workflow_approvals` row (`approver_index` 0–4, unique per execution/step/index). `mode="all"`
  continues when none is pending (one rejection stops the run); `mode="any"` settles on the first
  decision. Remaining approvals are closed as `cancelled`. Decisions lock the approval row and then
  the execution row, so concurrent decisions settle the step exactly once (tested with real threads).
- **Escalation:** `escalate_to` + `escalation_days`. When a pending approval times out it is marked
  `escalated` and a new approval (`approver_index = 10 + i`, `escalated_from_id`) is opened once;
  an escalated approval that times out stops the run as before.
- **Run controls:** `pause` (from queued / waiting), `resume` (back to `paused_from`; approvals due
  within a day get a fresh day), `cancel` (closes pending approvals). Paused runs are never claimed,
  their approvals cannot be decided and do not expire. Completed effects are not undone.
- **Triggers:** `recruitment.stage_changed`, `recruitment.feedback_submitted`,
  `recruitment.offer_accepted`, `project.member_added`, `project.completed`, `schedule.weekly`,
  `schedule.monthly`. Triggers not about an employee (`about_employee=False`) cannot use "employee" /
  "manager" parties or checklist tasks (validated). Recruitment payloads carry only department, stage
  key/kind or the recommendation — never candidate names, ratings or notes.
- **Templates:** five ready-made drafts for the prompt's examples 1–4 (performance review is listed
  as not available). A template only creates a *draft*; an admin validates and publishes it.

## Cross-module hooks

| From | To | Behaviour |
|---|---|---|
| Employee department change | Projects | Owners/managers of the employee's open projects are notified to review assignments (`project_service.on_employee_moved`). Nothing is reassigned automatically. |
| Offboarding started | Projects, offboarding checklist | One "Hand over N open project task(s)" task (idempotent `source_key`) + notification to project leads (`on_employee_exit`). Access ends with account deactivation (existing). |
| Approved leave | Project workload | `away_days_next_14` per member — calendar days of approved leave, never type or reason. |
| Recruitment | Headcount planning | Open requisitions, vacancies and accepted-but-not-handed-over offers per department in the headcount summary. |
| Recruitment / Projects | Workflows, integrations | Events listed above. |
| Hired candidate | Pre-boarding | Existing Phase 10 hand-over (offer row locked `FOR UPDATE`; second hand-over → 409). |

All hooks run in the transaction of the change, respect the target module's plan gate and stay inside
the company.

## AI governance (`ai_governance_service`)

- `ai_settings` gains feature switches (`policy_answers_enabled`, `assistant_actions_enabled`), a
  monthly token quota and administrator-entered prices (`input/output_price_per_mtok`,
  `price_currency`). Switches and quota are enforced in `assistant_service.check_limits`,
  `ask_policy`, `chat` and `assistant_tools._allowed` — never by the UI alone.
- `ai_config_versions` stores each change (settings + prompt version fingerprints, who, when). Prompt
  text is never exposed — only `policy-v1` / `assistant-v1` and a 12-character SHA-256 prefix.
- Monitoring reads `ai_requests` / `ai_tool_calls`: requests, failures (`error_*` outcomes), latency
  p50/p95 (`percentile_cont`), tokens by model and prompt version, tool-call outcomes. Cost is shown
  only when prices are entered and is labelled an estimate.
- The first save of a company's settings is race-safe (`INSERT … ON CONFLICT DO NOTHING` then row lock).

## Reporting (`report_library_service`, `report_exports`)

- Five new library definitions: recruitment funnel, project delivery, payroll summary, workflow runs,
  AI usage and cost. Each needs `reports:read` **and** the module's own read permission and plan
  feature; they aggregate (no candidate names, per-person pay, budgets or AI text).
- `report_runs.format` (`csv` | `xlsx` | `pdf`). Output is produced by the worker from the same rows,
  every cell through `safe_cell`. Excel uses openpyxl write-only mode; PDF (fpdf2, Latin-1 core font)
  is capped at 2,000 rows and fails with a clear message beyond that. Downloads stay requester-only,
  re-check permissions and are audited. Custom report-builder exports accept the same formats.

## Notifications

- Inbox filters: `module` (type prefix, validated `^[a-z_]{2,30}$`, `LIKE` escaped) and `read`
  (`all` / `unread` / `read`); `/notifications/modules` gives counts. Items include the recipient's
  own `email_status` / `push_status`.
- `/notifications/delivery` (`audit:read`): per-channel status counts, "stuck" pending copies and
  failures by type — no titles, bodies or recipients. `/notifications/delivery/retry-failed`
  (`org:settings:manage`) re-queues only failed e-mail copies (bounded retries; never re-sends a sent
  copy). Duplicate notifications on workflow retries remain prevented by `dedupe_key`.

## Integration framework (`app/integrations/hub.py`, `integration_service`)

- `integration_connections` (tenant, provider, name, enabled, non-secret `config`, encrypted
  `secret_encrypted`, `status` unverified/ok/failing, last check) and `integration_deliveries`
  (direction, event type, unique `event_key`, payload of identifiers, status, attempts,
  `next_attempt_at`, response status, error). RLS on both.
- Provider adapters: `webhook` (HMAC-SHA256 signed JSON), `slack` (incoming webhook URL is the
  secret), `inbound` (sender signs with the connection secret; 5-minute timestamp window; replay-safe
  via `integration_webhook_events`; recorded only, no business action yet).
- The outbox writes an event when a workflow **or** an enabled outbound connection subscribes;
  `dispatch_events` fans out deliveries; `deliver_pending` sends them through `safe_http` (https only,
  no private networks, no redirects) with exponential backoff up to `INTEGRATION_MAX_ATTEMPTS` (6).
  2xx = delivered, 408/429/5xx/network = retry, other = permanent failure; the creator is notified once
  a day per failing connection. `status = ok` only after a real successful test or delivery.
- Installation integrations (e-mail, SMS, storage, scanner, AI, payments, push, e-signature, SSO) are
  shown read-only with their configured state — explicitly not a claim of provider acceptance.
- New permission `integrations:manage` (company admins hold all company permissions).

## Data model changes

| Migration | Change |
|---|---|
| 0027 | `workflow_executions.paused_from`; statuses `paused`, `cancelled`. `workflow_approvals.approver_index`, `escalated_from_id`; statuses `escalated`, `cancelled`; unique key now (execution, step, approver_index). Downgrade refuses while such rows exist. |
| 0028 | `ai_settings` governance columns; `ai_config_versions` (RLS). |
| 0029 | `report_runs.format`. |
| 0030 | `integration_connections`, `integration_deliveries` (RLS); permission `integrations:manage` (frozen catalogue). |

All four were upgraded, downgraded and re-upgraded on `hrms_test`; `alembic check` reports no drift.
