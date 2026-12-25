# Phase 11 audit — what already exists

Audited on **30 Oct 2026** by reading the code (services, models, migrations, routers, tests), not
the UI or earlier docs. The repository is not a Git repository, so there is no commit history to
compare against; the evidence is the code and the recorded test runs of Phases 9 and 10.

## Baseline evidence

| Item | Evidence |
|---|---|
| Phase 9 | `docs/phase9-gap-matrix.md`, `docs/production-readiness.md`; providers (Razorpay, Twilio, IdP, DNS) **blocked on credentials**, everything else verified with tests and a 50k load test (`docs/load-test-50k.md`). |
| Phase 10 | `docs/phase10-gap-matrix.md`; last run: backend 1,067 passed, Playwright 56/56, Vitest 161, mypy and ruff clean. Live AI generation blocked (no key). |
| Database | 26 Alembic migrations (`backend/migrations/versions`), 190+ tables, row-level security on every tenant table (`hrms_app` role). |
| Tests | 75 backend test modules, Vitest unit tests, Playwright suite against the Docker stack. |

## Module inventory relevant to Phase 11

### Dashboards and analytics
- `dashboard_service`: company, team, self and admin dashboards (headcount, joiners/leavers,
  department and location buckets), Redis-cached.
- `analytics_service.people`: people analytics with sections for headcount, attrition, leave,
  attendance, overtime, expenses and assets; each section is gated by plan feature + permission and
  small groups are suppressed (k-anonymity).
- **Not present:** a single management view that combines recruitment, projects, payroll, workflow,
  AI and approval data; department/location/date filters across modules; drill-down links.

### Workflow engine (`workflow_service`, `workflow_catalog`, Phase 8/9)
- Versioned definitions (draft → publish → pause/resume → archive), transactional event outbox
  (`domain_events`), idempotent dispatch, step-by-step execution with commit per step.
- Steps: notify, email, create checklist task, approval, wait, audit, start another workflow,
  **branch (if/else)**, goto, signed webhook, SMS.
- Retries with exponential backoff, permanent-failure handling, manual retry, owner notified on
  failure, approval timeouts (expiry stops the run), scheduled triggers (overdue onboarding tasks,
  asset return due, expiring documents), execution history with per-step records.
- 14 triggers: employee created / department changed / joined, onboarding started / task overdue,
  offboarding started, leave submitted / approved, expense submitted / approved, asset assigned /
  return due, document expiring, started by another workflow.
- **Not present:** parallel approvals, escalation (timeouts only expire), pause/resume/cancel of an
  individual *run* (only whole workflows), recruitment and project triggers, ready-made templates.

### Cross-module links already in place
- Hired candidate → pre-boarding record → employee (Phase 10 hand-over, after approved offer).
- Leave approval → attendance summaries; asset return → completes the offboarding "return asset"
  task; offboarding can add asset-recovery tasks (`asset_service.add_offboarding_tasks`).
- Project workload view (Phase 10) — **does not** account for approved leave.
- Headcount planning (`headcount_service`) — **does not** use open job requisitions.
- Department change publishes `employee.department_changed` — nothing reacts in projects.
- Offboarding does not touch project membership or open task assignments.

### Reporting and exports
- Report library (Phase 7): fixed definitions (directory, joiners/leavers, leave, attendance,
  onboarding, assets, travel, expenses), validated filters, queued worker runs, formula-safe CSV,
  private download, retention, schedules, run history (`report_runs`).
- Custom report builder (Phase 8/9): catalog-only fields, sensitivity (`compensation`), sharing by
  role, cross-source measures.
- Payroll register/exports exist in `payroll_service`; recruitment and project reports exist inside
  their modules (Phase 10).
- **Not present:** recruitment funnel / project delivery / payroll summary / workflow / AI usage in
  the report library; Excel and PDF output (CSV only). `fpdf2` is already a dependency; no Excel
  library is installed.

### Notifications
- `notifications` table with in-app, e-mail (queued, retries with backoff, `email_status`) and Web
  Push (`push_status`) channels, per-category preferences, digests, `dedupe_key` uniqueness
  (prevents duplicates on workflow retries), read/unread, inbox paging, role targeting through
  workflows and announcements.
- **Not present:** filtering the inbox by category/module, delivery status shown to the recipient,
  an admin delivery-health view.

### Integrations
- Encrypted credential storage (`app.core.secrets`, Fernet), e-signature config with connection
  test, SSO (OIDC/SAML), SMS (Twilio), e-mail providers, S3/MinIO, ClamAV, Web Push, Razorpay,
  idempotent inbound webhooks (`integration_webhook_events`, `payment_webhook_events`), SSRF-safe
  outbound HTTP (`safe_http`), signed workflow webhooks.
- **Not present:** one place that lists every integration with status/health and enable/disable;
  reusable outbound webhook subscriptions (each with its own secret, retry policy and delivery
  log) independent of a workflow; inbound generic webhooks with signature validation.

### AI (Phase 10)
- `AiSettings` (company opt-in, daily request limit), `AiRequest` audit rows (kind, status,
  provider, model, prompt version, tokens, latency, feedback — never text), `AiToolCall`
  proposals with human confirmation, usage endpoint (tokens by day).
- **Not present:** per-feature enablement (policy Q&A vs. assistant actions), monthly token quota,
  cost estimate, failure-rate and latency percentiles, a record of prompt/configuration versions and
  of who changed the AI configuration.

### Performance management
- Plan features `performance.goal_management` and `performance.performance_reviews` exist in the
  catalogue with **`implemented=False`**; there are no tables, services or pages. Phase 11 objectives
  that depend on it (performance indicators, performance reports, review workflow) cannot be met
  without building a new module — out of Phase 11's integration scope; see the gap matrix.

### Security baseline
- Tenant resolved from the host and token (never a client tenant id), RLS on all tenant tables,
  server-side RBAC (`require`, `ctx.has`), plan entitlements (`require_feature`) checked on the
  backend, audit log, login/OTP/AI rate limits (Redis with in-memory fallback), body size limit,
  CSRF header on cookie refresh, malware-scanned uploads, background jobs run per tenant with RLS
  context and the owner's permissions re-checked at run time (reports).

### Performance baseline
- `docs/load-test-50k.md`: 50,001-employee company — reads 142 req/s at 20 clients (p95 264 ms),
  custom report preview p95 533 ms. Phase 10 endpoints were not load-tested.
