# Phase 15: initial audit

Date: 11 December 2026. Written before any Phase 15 code change.

## Baseline

| Item | State |
|---|---|
| Last migration | 0035 (loans, arrears, settlement). Dev DB `hrms` is at 0035 |
| Backend tests | 1309 passing (Phase 3 run of 7 Dec 2026) |
| Frontend | vitest 186 passing; `tsc -b` and build clean; 61 + 2 E2E tests at last full run |
| App DB role | `hrms_app` (NOBYPASSRLS); every tenant table has policy `rls_tenant` |
| Not a git repository | Changes are tracked in these documents |

Phase 15 overlaps heavily with Phase 11:
- integration framework, webhooks, notification center, workflow parallel approvals and escalation, and AI governance.

It also overlaps with Phase 14:
- approval delegation, SLA report, and AI drafts.

Most of the Phase 15 list exists. The plan below extends those modules and adds no parallel ones.

## 1. Integration framework

| Requirement | Status | Where |
|---|---|---|
| Tenant-specific configuration | Complete | `integration_connections` (RLS), `app/services/integration_service.py` |
| Secure credential storage | Complete | `app/core/secrets` (encrypted); secrets shown once, never returned |
| Connection testing | Complete | `POST /integrations/connections/{id}/test` |
| Enable / disable | Complete | `enabled` flag |
| Status and health | Partial | `status`, `consecutive_failures`, last check. No automatic circuit breaker |
| Retry and failure handling | Complete | Worker `deliver_pending`; backoff 1, 2, 4 … 60 minutes; max attempts setting |
| API timeout | Partial | Fixed 10 s in `hub._post`; not configurable per connection |
| Webhook verification | Complete | HMAC-SHA256 over `timestamp.body`, 5-minute window (`hub.verify_inbound`) |
| Idempotency | Complete | Unique `(connection_id, event_key)`; inbound unique `(integration, provider, event_id)` |
| Activity logs | Complete | `integration_deliveries` + audit entries |
| Admin only | Complete | `integrations:manage` |
| Categories (HR/payroll, accounting, calendar, e-mail, identity, storage, ATS) | **Missing** | Providers have no category. Installation integrations (e-mail, SMS, storage, scanner, AI, payments, push, SSO, e-signature) are listed read-only |
| Calendar integration | **Missing** | No calendar feed or calendar provider |
| Accounting, HR/payroll, ATS adapters | **Missing** | The generic signed webhook can feed them; inbound events are recorded only, with no business action |
| Live third-party verification | **Needs credentials** | Still blocked, as in Phase 11 |

## 2. Webhooks

| Requirement | Status |
|---|---|
| Tenant-aware registrations, event subscriptions | Complete |
| Signed delivery, signature verification | Complete |
| Exponential backoff, delivery status, failed history, manual retry | Complete. Retry is per delivery |
| Idempotency keys | Complete (`X-CHCRM-Delivery` = `evt:{event}:{connection}`) |
| Event payload validation | Partial. Outbound payloads are built from allowlisted identifiers. Inbound checks only `event_id` and `event`: no size, type or format rules |
| Delivery monitoring | Partial. Per connection only. There is no company-wide view of failures or success rate |

## 3. Workflow automation

| Requirement | Status |
|---|---|
| Visual configuration | **Partial.** Form-based step editor with validation and a text preview. No diagram of the flow |
| Conditional branches, multi-level, parallel approvals | Complete (Phase 8, Phase 11) |
| Delegation, escalation | Complete (Phase 14 delegation; Phase 11 escalation) |
| Scheduled and event triggers | Complete (30 triggers, weekly and monthly schedules) |
| SLA tracking | Complete (`due_at`, reminders, `sla_report`) |
| Retry and recovery, versioning, history, audit | Complete |
| Example: onboarding | Template `onboarding_documents_it` |
| Example: leave approval | Template `long_leave_hr_review` |
| Example: performance review | Template `performance_review` (approvals, not reminders) |
| Example: offboarding, expense approval, asset allocation, document expiry reminder, performance-review reminder | **Missing** templates. The triggers exist |
| Example: employee confirmation | **Missing.** There is no probation-end date or trigger. Employees have a `probation` status only |

## 4. Notifications

| Requirement | Status |
|---|---|
| In-app, e-mail, push, read/unread, delivery status, retry, preferences, digests | Complete |
| Scheduled reminders | Complete (reminder rules, workflow reminders) |
| Configurable templates | **Missing.** E-mail subjects come from a fixed category map in code |
| Tenant-specific notification settings | **Missing.** Preferences are per user; a company cannot turn a channel off for a category |
| SMS, WhatsApp | SMS through configured provider (OTP only). No WhatsApp provider; not added (no credentials) |

## 5. Audit

| Requirement | Status |
|---|---|
| Authentication, role, permission, employee, payroll, approval, workflow, integration and admin events | Complete (actions such as `auth.login`, `role.updated`, `user.role_changed`, `employee.*`, `payroll.*`) |
| Export and download events | Partial. Most exports are audited; **settlement reports are not** (Phase 3 open item) |
| Tenant-scoped access, filters | Complete: filters by resource, action, actor and date. No free-text or category search |
| Masking | Partial. Only `annual_ctc`, `password`, `password_hash` and `token` are redacted generically |
| Audit export | **Missing** |
| Retention configuration | **Missing** |
| Tamper resistance | **Missing.** The app role has UPDATE and DELETE on `audit_logs`, and nothing detects change. No app code updates or deletes audit rows, so these rights can be revoked |

## 6. Operational dashboards

| Requirement | Status |
|---|---|
| Workflow success / failure, pending approvals, SLA | Partial: workflow screens and SLA report, not one operations view |
| Integration health, webhook success, notification delivery | Partial: integrations page, notification delivery health |
| Background job failures | **Missing.** Worker failures go to logs only. Failed report runs, imports and payroll jobs are visible only per module |
| API error trends, system performance | **Missing.** No request metrics are stored |
| Enterprise dashboard (Phase 11) | Complete for HR metrics. Not duplicated |

## 7. AI

| Requirement | Status |
|---|---|
| Policy Q&A (RAG, citations, RBAC, tenant isolation) | Complete (Phase 10) |
| Analytics summaries | Complete (`report_summary` draft, Phase 14) |
| Workflow and approval summaries | **Missing** |
| Employee query classification | **Missing** |
| Integration error explanations | **Missing** |
| Natural-language report assistance | **Missing** |
| Injection protection, structured output, timeout, fallback, tokens, cost, usage audit, human review | Complete in the draft framework (`assistant_drafts.py`); new kinds reuse it |
| Live AI generation | **Needs credentials** (`AI_PROVIDER=none` here). Template fallbacks are labelled |

## 8. Platform administration

| Requirement | Status |
|---|---|
| Tenant list and detail, status changes, platform audit | Complete |
| Tenant-level feature controls | Complete (entitlement overrides with reason) |
| Tenant health, usage statistics | Partial: counts only |
| Job, integration, failed webhook and failed notification monitoring | **Missing** |
| Global feature flags (kill switches) | **Missing** |
| Incidents | **Missing** |
| No default access to employee data | Complete (RLS platform scope; `test_platform_scope_sees_billing_but_no_employee_data`) |

## 9. Performance

| Requirement | Status |
|---|---|
| Indexes, pagination, pool limits | Complete: pool 10 + 20, timeout 30 s; FK indexes (0033) |
| Background exports | Complete (report runs) |
| Tenant-aware caching | Complete. Enterprise dashboard keys include the tenant |
| Rate limiting | Partial: login, registration, OTP, inbound webhooks and others. **No general per-user API limit** |
| Worker concurrency | Complete: SKIP LOCKED claims |
| Query performance monitoring | **Missing:** no slow-query log or per-route latency store |
| Load tests | Phase 9 and 11 scenarios (`backend/scripts/loadtest.py`). None for operations views |

## 10. Phase 13 payment boundary

The Razorpay live verification is still blocked: no rotated test keys and no HTTPS tunnel. Phase 15 does not touch payment code.

## 11. Plan (agreed scope)

| Inc. | Content |
|---|---|
| 1 | This audit; architecture document |
| 2 | Migration 0036. Audit tamper resistance: revoke UPDATE/DELETE, insert-only hash-chained seals, retention purge through one controlled function. Worker job runs; API metrics; platform feature flags; platform incidents; notification templates and company channel settings; probation and retention settings; new permissions |
| 3 | Integrations: categories, per-connection timeout, circuit breaker, inbound payload validation, company-wide delivery monitor, iCalendar feed adapter (approved leave and holidays) |
| 4 | Workflows: 6 new templates, probation-ending trigger for confirmation, visual flow map |
| 5 | Notifications: company templates and channel settings |
| 6 | Audit: search, category filter, wider masking, CSV export (permission + audited), retention, seal verification; audit settlement report exports |
| 7 | Operations dashboard (tenant) and platform operations console: job runs, API metrics, health, flags, incidents |
| 8 | AI: approval summary, query classification, integration error explanation, report request (NL → validated report definition) |
| 9 | Performance: general API rate limit, slow-query log, operations load scenario |
| 10 | Frontend for all of the above |
| 11 | Tests, security review, documents |

**Out of scope (no credentials, so they cannot be tested):**
- live Slack, partner, accounting, ATS, HR or payroll API adapters;
- WhatsApp;
- SMS beyond the existing provider;
- live AI generation;
- Razorpay.

These stay labelled "needs credentials" or "not available".
