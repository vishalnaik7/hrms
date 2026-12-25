# Phase 15 — Implementation report

What was built, where it lives, and how each Phase 15 requirement is met, with the label each
integration carries. Design: `phase15-architecture.md`. Security: `phase15-security-review.md`.
Test evidence: `phase15-test-report.md`.

## 1. Requirement coverage

| # | Area | Status | Notes |
|---|---|---|---|
| 1 | Initial audit | Done | `phase15-initial-audit.md` (baseline: migration 0035, 1309 backend tests). |
| 2 | Integration framework | Done (extended) | Phase 11 framework + categories/catalogue, per-connection timeout, circuit breaker (`suspended`), calendar feed adapter, company-wide delivery log. |
| 3 | Webhooks | Done (extended) | Phase 11 signed delivery, backoff, retry, idempotency kept; added inbound payload validation, timeout handling, platform pause switches, explain-a-failure. |
| 4 | Workflows | Done (extended) | Engine already had branches, multi-level / parallel approvals, delegation, escalation, SLA, versioning. Added probation-ending and review-due triggers, 7 templates, a visual flow map. |
| 5 | Notifications | Done (extended) | Company channel switches and e-mail wording per category; e-mail pause switch. SMS / WhatsApp / push only through configured providers (unchanged); nothing simulates success. |
| 6 | Audit | Done | Masking, 9 categories, text search, CSV export with permission, insert-only table, hash-chained seals, verification, retention through a guarded function. |
| 7 | Operational dashboards | Done | Company operations dashboard (date + department filters, CSV), platform operations. Real DB values only. |
| 8 | AI | Done | Approval summary, query classification, integration error explanation, report-request assistant; existing policy Q&A / chat / drafts gained the platform AI switch. |
| 9 | Platform admin | Done | Operations (tenant health, jobs, failures), feature switches, incidents, platform audit verification. No new tenant-data access. |
| 10 | Performance | Partly verified | Indexes, pagination, per-token rate limit, slow-query log, metrics, `operations` load scenario added. Load test run: see the test report (§6). No capacity claim. |
| 11 | Frontend | Done | 7 new screens / panels, upgrades to audit, integrations and workflow editor; orange branding tokens; loading / empty / error states. |
| 12 | Security | Done | See security review; no open high/medium findings. |
| 13 | Testing | Done | 41 new backend tests, 11 new vitest tests, 3 new E2E tests; mocked vs. live labelled. |
| 14 | Phase 13 boundary | Respected | No payment code changed; no credentials reused; live payments not enabled. |
| 15 | Documentation | Done | Six Phase 15 documents. |

## 2. Integration status labels

| Integration | Label | Basis |
|---|---|---|
| Outbound signed webhooks (HR/payroll, accounting, ATS via webhook) | **Tested locally (mocked endpoint)** | Signature, retries, timeout, circuit breaker tested against an httpx mock transport. No partner system was called. |
| Inbound signed webhooks | **Tested locally** | Real HTTP requests to the API in tests and E2E environment. |
| Calendar feed (iCalendar) | **Tested locally** | Feed served by the API and validated in tests. Not tested in a real calendar app (Google / Outlook) — needs a publicly reachable HTTPS address. |
| Slack incoming webhook | **Sandbox only (mocked)** | Phase 11 adapter; no workspace credentials. |
| E-mail (SMTP / Mailpit) | **Tested locally** | Mailpit in Docker; no production SMTP credentials. |
| SSO (SAML / OIDC) | **Unchanged since Phase 6** | Not re-tested in Phase 15 beyond the regression suite. |
| AI provider (Anthropic) | **Mocked; live blocked** | Fake provider in tests; live calls need an API key on the server. |
| Accounting / ATS / payroll-bureau vendor connectors | **Blocked — not built** | Need vendor credentials and sandbox accounts; documented route is the signed webhook. |
| SMS / WhatsApp / mobile push providers | **Blocked** | Need provider accounts; existing adapters do not report success without one. |
| Razorpay (payments) | **Blocked (Phase 13)** | Unchanged; see `phase13-final-closure.md`. |

## 3. Migration

`backend/migrations/versions/20261211_0036_operations_audit_platform.py` (0035 → 0036):
8 tables, RLS policies, the `suspended` integration status, `REVOKE UPDATE/DELETE/TRUNCATE` on the
three audit tables, the `audit_purge` function and 7 permissions. Round trip (0036 → 0035 → 0036)
verified on the scratch database `hrms_test`; the dev database is only ever upgraded.

## 4. API endpoints

New (company host, all under `/api/v1`):

| Method | Path | Permission |
|---|---|---|
| GET | `/operations/overview` | `operations:read` |
| GET | `/operations/overview.csv` | `operations:read` + `reports:export` |
| GET | `/audit-logs/export.csv` | `audit:read` + `audit:export` |
| GET | `/audit/settings` | `audit:read` |
| PUT | `/audit/settings` | `audit:manage` |
| POST | `/audit/verify` | `audit:manage` |
| GET / PUT | `/notifications/company-settings` | `notifications:manage` |
| GET | `/incidents/active` | signed in |
| POST | `/assistant/ops/approval-summary` | `ai:assistant:use` |
| POST | `/assistant/ops/classify` | `ai:assistant:use` |
| POST | `/assistant/ops/report-request` | `ai:assistant:use` + `reports:build` |
| POST | `/integrations/deliveries/{id}/explain` | `ai:assistant:use` + `integrations:manage` |
| GET | `/integrations/deliveries` | `integrations:manage` |
| GET | `/integrations/calendar/{id}.ics?token=` | feed token (public route, 30/min per feed) |

New (platform host):

| Method | Path | Permission |
|---|---|---|
| GET | `/platform/operations?days=` | `platform:operations:read` |
| GET | `/platform/flags` | `platform:operations:read` |
| PUT | `/platform/flags/{key}` | `platform:flags:manage` |
| GET / POST | `/platform/incidents` | list: `platform:operations:read`; create: `platform:incidents:manage` |
| POST | `/platform/incidents/{id}/updates` | `platform:incidents:manage` |
| POST | `/platform/audit/verify` | `platform:audit:read` |

Changed: `GET /audit-logs` gains `category` and `q`; `POST /integrations/connections` accepts
`timeout_seconds`, and `calendar_feed` with `include` / `department_id`; inbound webhooks answer 503
while paused; every request may answer 429 above the general limit.

## 5. Files

Backend — new:
`app/models/operations.py`, `app/services/audit_integrity_service.py`, `app/services/ops_service.py`,
`app/services/platform_controls_service.py`, `app/services/ai_operations_service.py`,
`app/api/v1/operations.py`, `migrations/versions/20261211_0036_operations_audit_platform.py`,
`tests/test_phase15_operations.py`, `tests/test_phase15_integrations.py`.

Backend — modified:
`app/main.py` (general rate limit, request metrics, routers), `app/core/config.py`,
`app/core/permissions.py`, `app/db/session.py` (slow-query log), `app/models/__init__.py`,
`app/models/integrations.py`, `app/integrations/hub.py`, `app/api/v1/integrations.py`,
`app/api/v1/dashboard.py`, `app/schemas/company.py`, `app/scripts/worker.py`,
`app/services/audit_service.py`, `app/services/notification_service.py`,
`app/services/integration_service.py`, `app/services/workflow_catalog.py`,
`app/services/workflow_service.py`, `app/services/workflow_templates.py`,
`app/services/assistant_service.py`, `app/services/assistant_drafts.py`, `scripts/loadtest.py`;
tests updated for intended changes: `tests/conftest.py`, `tests/test_auth_required.py`,
`tests/test_integrations.py`, `tests/test_platform.py`, `tests/test_workflow_controls.py`,
`tests/test_phase3_engines.py` (lint only).

Frontend — new:
`src/api/phase15.ts`, `src/features/operations/OperationsPages.tsx`,
`src/features/operations/IncidentBanner.tsx`, `src/features/operations/VerifyResult.tsx`,
`src/features/platform-owner/OperationsPages.tsx`, `src/features/phase15.test.tsx`,
`e2e/phase15.spec.ts`.

Frontend — modified:
`src/utils/permissions.ts`, `src/types/api.ts`, `src/api/phase11.ts`,
`src/features/admin/AuditLogPage.tsx`, `src/features/enterprise/Phase11Pages.tsx`,
`src/features/growth/WorkflowPages.tsx`, `src/components/layout/Shell.tsx`,
`src/layouts/AppLayout.tsx`, `src/routes/router.tsx`, `src/features/platform-owner/PlatformPages.tsx`.

## 6. Screens

| Screen | Path | Who |
|---|---|---|
| Operations dashboard | `/admin/operations` | `operations:read` (HR Admin, Company Admin) |
| Notification settings | `/admin/notifications` | `notifications:manage` |
| Audit log (category, search, export, retention, verify) | `/admin/audit` | `audit:read`; export / manage by permission |
| Integrations: catalogue, delivery log with explain, calendar feed, timeout, suspended state | `/admin/integrations` | `integrations:manage` |
| Assistant tools (approval summary, query router, report assistant) | `/assistant/tools` | `ai:assistant:use` |
| Workflow flow map | `/workflows/{id}` | `workflows:manage` |
| Incident banner | every company page | signed-in users |
| Platform operations / feature switches / incidents | `/operations`, `/flags`, `/incidents` on the platform host | platform permissions |

## 7. Configuration added

| Setting | Default | Meaning |
|---|---|---|
| `API_RATE_LIMIT_PER_MINUTE` | 1200 | General per-token / per-IP limit; 0 disables |
| `API_METRICS_ENABLED` | true | Per-minute request metrics |
| `INTEGRATION_CIRCUIT_THRESHOLD` | 20 | Consecutive failures before suspension; 0 disables |
| `DB_SLOW_QUERY_MS` | 500 | Slow-query log threshold |
| Company setting `probation_months` | 0 | Enables the probation-ending trigger |
| Company setting `audit_retention_days` | none | 365–3650, or keep everything |
