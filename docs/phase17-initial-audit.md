# Phase 17 — Initial Audit (Enterprise Maturity, Analytics & SaaS Growth)

Date: 2026-12-12 · Baseline: Phase 16 (`16.0.0`) · Alembic head verified: **0036** (`alembic heads`).

Method: I read the Phase 15 and 16 documents and inspected the routers (`app/api/v1/*`), the
services, models, billing/entitlement code, the migrations, and the frontend features
(`frontend/src/features/*`). Each requirement is classified as:

* **Implemented**: present and working, with tests.
* **Partial**: some of it exists; the gap is named.
* **Missing**.
* **Blocked (infra)**: needs infrastructure this machine does not have.
* **Blocked (credentials)**: needs external credentials.

## 1. Enterprise HR analytics

People analytics is `GET /people-analytics` in `analytics_service.py`. The enterprise
dashboard is `GET /enterprise-dashboard` in `enterprise_dashboard_service.py`.

| Capability | Status | Evidence / gap |
|---|---|---|
| Headcount trend (monthly) | Implemented | `headcount_trend` section, with a documented definition |
| Department / location / employment-type distribution | Implemented | `breakdown` section, with k-anonymity suppression |
| Joiners and exits | Implemented | `movement` section |
| **Attrition rate** | **Partial** | Exit *counts* exist. No attrition *rate* (exits ÷ average headcount) and no annualised figure. |
| **Retention** | **Missing** | No cohort retention: the share of employees counted at the start who are still counted at the end. |
| Recruitment funnel | Implemented | Enterprise dashboard `recruitment` section (stages, offers, hires) |
| Attendance / absenteeism | Implemented | `attendance` section: present, late, absent on working days |
| Leave utilisation | Implemented | `leave` section, by type, with suppression |
| Payroll cost | Implemented | Enterprise dashboard `payroll` section, permission-gated |
| Overtime | Implemented | `overtime` section |
| Tenure distribution | Implemented | `tenure` section |
| Performance distribution | Implemented | Enterprise dashboard `performance` section |
| Training / learning | Implemented | Enterprise dashboard `learning` section |
| Diversity reporting | **Deliberately not implemented** | Not explicitly authorised, and gender/diversity data handling needs a legal basis. Phase 17 keeps it off. See §11. |
| Tenant scope, RBAC, department/date filters, metric definitions | Implemented | `ANALYTICS_READ` permission, plan feature gate, per-section module gates, `DEFINITIONS` dict |
| Export, background processing | Implemented | Enterprise dashboard CSV export. Report-library runs are background jobs. |

## 2. Report builder

Report builder (`/report-builder`) and report library (`/reports/library`).

| Capability | Status |
|---|---|
| Saved reports, clone, sharing (owner + shared roles) | Implemented (`/report-builder/reports`, `/sharing`) |
| Filters, group-by, aggregations, sort, column selection | Implemented (validated `preview` with Pydantic) |
| Date ranges | Implemented (filters on date fields) |
| Scheduled definitions (daily, weekly, monthly) | Implemented (`report_library_service._next_run`, idempotent scheduled runs) |
| CSV / XLSX / PDF export | Implemented (`report_exports.FORMATS`) |
| Execution history, background jobs | Implemented (`/report-builder/exports`, `/reports/library/runs`) |
| Restricted fields | Implemented (per-field permission checks on the sources) |

**Conclusion:** no report-builder gap needs new code in Phase 17.

## 3. Employee experience (ESS)

| Capability | Status |
|---|---|
| Profile completion indicator | Implemented (`ess_service`: `profile_completion`) |
| Document expiry reminders | Implemented (`reminder_service`: `document_expiry` at 30, 7 and 3 days) |
| Personal HR activity timeline | Implemented (`/me/timeline`) |
| Self-service request history | Implemented per module (leave, expenses, travel, profile corrections). There is no single combined list. **Partial**, documented. |
| Notification preferences | Implemented (`NotificationPreference`, plus Phase 15 company category settings) |
| Dashboard customisation | **Missing**. Deferred: low value against the risk to the existing dashboard. |
| Mobile / responsive, accessible states | Implemented (E2E mobile project; earlier phases' accessibility work) |

## 4. Organisation management

| Capability | Status |
|---|---|
| Department hierarchy and visualisation | Implemented (`parent_department_id`, cycle check, `/org/chart`) |
| Manager relationships, cycle prevention | Implemented (`manager_chain_contains`) |
| Positions / job levels | Implemented (`designations.level`). Headcount scenarios hold planned positions. |
| **Cost centres** | **Missing** |
| Organisation change history | **Partial**: per employee only (`/org/employees/{id}/assignments`). No company-wide history. |
| **Future-dated transfers** | **Missing**: assignments take effect "today" only |
| **Bulk organisation updates** | **Missing** (no bulk transfer API) |

## 5. Workflow intelligence

Phase 15 engine.

| Capability | Status |
|---|---|
| Execution history, retry, step records | Implemented (`/workflows/runs`, `/runs/{id}/retry`) |
| SLA analytics, delegate decisions | Implemented (`/workflows/sla`) |
| **Run performance and failure diagnosis** | **Missing**: no per-workflow success rate, duration percentiles, failing steps or grouped errors |
| **Approval bottlenecks by step** | **Partial**: SLA is per workflow, not per approval step |
| **Version comparison** | **Missing**: `workflow_versions` exist, but there is no API to list or compare them |
| Replay | Implemented as `retry`. It is limited to failed runs and re-uses idempotency keys. No new replay feature is added. |

## 6. SaaS tenant administration

| Capability | Status |
|---|---|
| Platform overview with cross-tenant counts | Implemented (`/platform/overview`, `/platform/operations/overview`) |
| Subscriptions and plans | Implemented (`/platform/subscriptions`) |
| Suspension / reactivation | Implemented (`/platform/tenants/{id}/status`, subscription suspend). The **reason is optional**, which is a gap. |
| **Per-tenant usage**: employees, storage, API calls, jobs, entitlements | **Missing** on the tenant detail page |
| **Tenant administration history** | **Partial**: platform audit log exists, but it cannot be filtered by tenant |

## 7. Plans and entitlements

| Capability | Status |
|---|---|
| Central feature registry (`billing/features.py`) and plan feature mapping | Implemented |
| Plan-based visibility (`require_feature`), limits (`LIMIT_KEYS`, `USAGE_LIMIT_EXCEEDED`) | Implemented |
| Tenant overrides (`TenantEntitlementOverride`, honoured by `entitlements.py`) | Implemented: `POST /platform/subscriptions/{id}/overrides` and `/overrides/{oid}/revoke`, reason required, audited. (The first draft of this audit missed it; it was corrected during M5.) |
| **Usage warning thresholds** | **Missing**: usage is shown, but nothing warns as a tenant nears a limit |
| **Storage and API usage figures** | **Partial**: `usage.report` returns a hard-coded 0 for `storage_mb` and `api_requests_monthly` |
| Upgrade / downgrade preview | Implemented (`/company/subscription/preview`) |

## 8. API and developer experience

| Capability | Status |
|---|---|
| `/api/v1` versioning; consistent error envelope `{error: {code, message, details, request_id}}` | Implemented (`main.py`) |
| Request correlation (`X-Request-ID`) | Implemented |
| Pagination (`Page[T]` with `page` / `page_size`) | Implemented |
| OpenAPI | Implemented. Off in production unless enabled (Phase 16). |
| Idempotency, webhook signing | Implemented (integrations, billing webhooks) |
| **Developer guide**: deprecation policy, troubleshooting | **Missing** (documentation) |

## 9. AI-assisted HR intelligence

| Capability | Status |
|---|---|
| Assistant with tenant-scoped retrieval, permission-limited tools, confirm/reject of tool calls, governance switches, usage audit, prompt-injection framing ("untrusted data") | Implemented (Phases 10, 11, 15) |
| Report explanation (`/assistant/drafts/report-summary`), ops classification and approval summaries | Implemented |
| Live model answers | **Blocked (credentials)**: no AI provider key. Deterministic fallbacks are labelled. |
| New AI insight features | Not added: there is no provider to evaluate them with, and the prompt forbids fabricated evaluations. Reuse only. |

## 10. Data governance

| Capability | Status |
|---|---|
| Audit trail with hash chain, retention, export | Implemented (Phase 15) |
| Sensitive-field controls (bank reveal, compensation permissions, masked statutory IDs) | Implemented |
| **Data classification registry** | **Missing** (no machine-readable catalogue) |
| **Employee data access history** | **Partial**: audit rows exist, but no per-employee view |
| **Privacy request tracking** (access, correction, erasure, export) | **Missing** |
| **Legal hold** | **Missing** |
| Tenant export readiness / deletion workflow | **Missing**. Phase 17 provides a **design** only. No destructive automation. |

## 11. Performance

* **Phase 16 bottleneck:** attendance records on the 50k tenant had p50 364 ms and p95 837 ms.
  It must be analysed with `EXPLAIN (ANALYZE, BUFFERS)` before any index is added.
* Capacity on production hardware: **Blocked (infra)**. There is no staging environment.

## 12. External dependencies (unchanged from Phase 16)

These are **Blocked (credentials/infra)**:
* AI provider, Razorpay (test mode only), SMTP, SMS, Slack, S3, IdP and Sentry;
* a staging environment.

## 13. Phase 17 implementation scope (decided from this audit)

| # | Work item | Milestone |
|---|---|---|
| 1 | Attrition-rate and retention sections in people analytics, with definitions, suppression and tests | M2 |
| 2 | Cost centres (CRUD, department mapping) | M3 |
| 3 | Scheduled (future-dated) and bulk org changes: validation, apply job, cancel, company-wide change history | M3 |
| 4 | Workflow insights (success rate, duration p50/p95, failing steps, grouped errors, step bottlenecks) and version list/compare | M4 |
| 5 | Platform tenant usage and per-tenant admin history; reason **required** for status changes | M4 |
| 6 | Real storage and API usage figures; usage warnings at 80 % and 100 % (overrides already exist and are reused) | M5 |
| 7 | API developer guide (versioning, errors, pagination, idempotency, webhooks, deprecation, troubleshooting) | M5 |
| 8 | Data classification registry and API; employee data-access history; privacy requests with legal hold | M6 |
| 9 | Attendance query analysis and index/keyset fix, measured before and after | M7 |
| 10 | UI for items 1–6 and 8, using existing components and branding | M2–M6 |

Not in scope, with reasons:
* diversity analytics (needs authorisation and a legal basis);
* dashboard customisation;
* new AI features (no provider; no evaluation possible);
* a destructive tenant deletion (design only);
* a second workflow engine (prohibited).
