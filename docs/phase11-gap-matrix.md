# Phase 11 gap matrix

Status key: **Complete** (existed before Phase 11, verified in code) · **Partial** · **Missing** ·
**Blocked** · **Needs credentials**. The "Plan" column is the Phase 11 increment that addresses it;
final statuses are in the closing table at the end of this file.

## A. Unified enterprise dashboard

| # | Requirement | Before Phase 11 | Plan |
|---|---|---|---|
| A1 | HR employee metrics | Complete (company dashboard, analytics) | Reuse in unified view |
| A2 | Recruitment pipeline metrics | Partial (inside the module only) | Inc. 2 |
| A3 | Project progress / resource allocation | Partial (per project) | Inc. 2 |
| A4 | Attendance and leave analytics | Complete (analytics) | Reuse, with filters |
| A5 | Payroll summaries | Partial (payroll run screens) | Inc. 2, `payroll:read` only |
| A6 | Performance indicators | Blocked — no performance module (`implemented=False`) | Shown as "not available"; Phase 12 |
| A7 | AI automation activity | Partial (AI usage endpoint) | Inc. 2 |
| A8 | Pending approvals / escalations | Partial (per module inboxes) | Inc. 2 |
| A9 | Role-based, company/department/location/date filters | Missing for cross-module | Inc. 2 |
| A10 | Exportable, drill-down | Missing | Inc. 2 |

## B. Workflow automation

| # | Requirement | Before | Plan |
|---|---|---|---|
| B1 | Multi-step workflows | Complete | — |
| B2 | If/else conditions | Complete (branch/goto) | — |
| B3 | Approval chains | Complete (sequential approval steps) | — |
| B4 | Parallel approvals | Missing | Inc. 3 |
| B5 | Time-based triggers / scheduled workflows | Complete (wait step, scheduled triggers) | Add a recurring schedule trigger, Inc. 3 |
| B6 | Escalation rules | Missing (timeout = expire) | Inc. 3 |
| B7 | Retry and failure handling | Complete | — |
| B8 | Execution history | Complete | — |
| B9 | Pause / resume / cancel | Partial (workflow level only) | Run level, Inc. 3 |
| B10 | Example workflows 1–5 | Partial (1, 2 buildable; 3, 4 lack triggers; 5 needs performance module) | Triggers + templates, Inc. 3–4 |

## C. Cross-module integration

| # | Requirement | Before | Plan |
|---|---|---|---|
| C1 | Hired candidate → onboarding after approval | Complete (Phase 10 hand-over) | Emit workflow event, Inc. 4 |
| C2 | Department change → project/resource assignments | Missing | Inc. 4 (notify project owners; no silent reassignment) |
| C3 | Approved leave → project availability | Missing | Inc. 4 |
| C4 | Exit → asset recovery and access revocation | Partial (asset tasks; access revoked on deactivation) | Project/task hand-over tasks, Inc. 4 |
| C5 | Recruitment → headcount planning | Missing | Inc. 4 |
| C6 | Source of truth / no duplicates | Complete (unique keys, candidate dedupe, hand-over guard) | Concurrency test for hand-over, Inc. 4 |
| C7 | Performance module integration | Blocked (module missing) | Phase 12 |

## D. AI governance

| # | Requirement | Before | Plan |
|---|---|---|---|
| D1 | Usage tracking | Complete | — |
| D2 | Model/provider configuration | Partial (environment only, shown read-only) | Show; changing provider stays an operator setting |
| D3 | Token and cost monitoring | Partial (tokens; no cost) | Inc. 5 (cost only from admin-entered prices) |
| D4 | Request/response audit metadata | Complete (no text stored) | — |
| D5 | Feature-level permissions / enablement | Partial (one company switch) | Inc. 5 |
| D6 | Rate limits and quotas | Partial (daily limit) | Monthly token quota, Inc. 5 |
| D7 | Prompt and configuration versioning | Partial (prompt version on each request) | Config history, Inc. 5 |
| D8 | Failure and latency monitoring | Partial (avg latency) | p50/p95, failure rate, Inc. 5 |
| D9 | Human approval for sensitive actions | Complete (tool proposals need confirmation) | — |

## E. Reporting and exports

| # | Requirement | Before | Plan |
|---|---|---|---|
| E1 | Employee, attendance, leave reports | Complete | — |
| E2 | Recruitment funnel report | Missing in library | Inc. 6 |
| E3 | Project delivery report | Missing in library | Inc. 6 |
| E4 | Payroll summary report | Partial (payroll register) | Inc. 6 |
| E5 | Performance reports | Blocked (module missing) | Phase 12 |
| E6 | Workflow execution / AI usage reports | Missing | Inc. 6 |
| E7 | CSV / Excel / PDF | CSV only | Inc. 6 |
| E8 | Background processing, history, audit, isolation, field permissions | Complete | — |

## F. Notifications

| # | Requirement | Before | Plan |
|---|---|---|---|
| F1 | In-app, e-mail, push, preferences, read/unread, history | Complete | — |
| F2 | Retry and delivery status | Partial (tracked, not visible) | Inc. 7 |
| F3 | User and role targeting | Complete (workflows, announcements) | — |
| F4 | No duplicates on workflow retry | Complete (`dedupe_key`) | Test kept |
| F5 | Category filter / admin delivery health | Missing | Inc. 7 |

## G. Integration framework

| # | Requirement | Before | Plan |
|---|---|---|---|
| G1 | Configuration, encrypted credentials | Partial (per integration) | Inc. 8 |
| G2 | Connection status / health checks / enable-disable | Partial | Inc. 8 (one registry) |
| G3 | Webhook registration, signatures, retries, failure logs | Partial (workflow webhooks) | Outbound subscriptions + inbound signed endpoint, Inc. 8 |
| G4 | Provider adapters | Complete for e-mail, SMS, storage, e-signature, AI, payments | Registry over them |
| G5 | Live third-party integrations | Needs credentials | Documented blocker |

## H. Security and audit — Inc. 9 (review + tests of every new endpoint)
## I. Performance and scalability — Inc. 10 (load test of dashboard, reports, workflow dispatch)

---

## Increment log

| Inc. | Scope | Evidence |
|---|---|---|
| 1 | Audit (`docs/phase11-audit.md`) and this matrix | — |
| 2 | Unified enterprise dashboard: scoped, gated sections, filters, drill-down, CSV export, cache | `tests/test_enterprise_dashboard.py` (9) |
| 3 | Workflows: parallel approvals, escalation, run pause/resume/cancel, recruitment/project/schedule triggers, templates; migration 0027 | `tests/test_workflow_controls.py` (11), existing workflow suites |
| 4 | Cross-module: leave → project availability, department change → project leads, exit → project hand-over task, recruitment → headcount; dashboard allocation join fixed (task assignees are users) | `tests/test_cross_module.py` (5) |
| 5 | AI governance: feature switches, monthly quota, prices → cost estimate, p50/p95, config history with prompt fingerprints; migration 0028 | `tests/test_ai_governance.py` (6) |
| 6 | Reports: 5 new definitions, Excel/PDF output for library and custom reports; migration 0029 | `tests/test_reports_phase11.py` (7) |
| 7 | Notifications: module/read filters, recipient delivery status, delivery health, failed e-mail retry | `tests/test_notification_center.py` (4) |
| 8 | Integration framework: adapters (webhook, Slack, inbound), encrypted secrets, tests, outbound delivery with retries and log, inbound signed endpoint; permission `integrations:manage`; migration 0030 | `tests/test_integrations.py` (10) |
| 9 | Security: race-safe creates (integration names, first AI settings save), inbound rate limit, public-route allowlist, real-thread concurrency tests | `tests/test_phase11_concurrency.py` (4), `test_auth_required.py` |
| 10 | Performance: enterprise load scenario; dashboard entitlement checks loaded once (~60 → 3 queries) and no employee sub-select for whole-company views; workflow volume check | `docs/load-test-50k.md` (Phase 11 section), `tests/test_workflow_volume.py` |
| 11 | Frontend: enterprise dashboard, integrations admin (incl. delivery health), AI governance card, workflow templates + run controls + parallel/escalation editor, notification filters, report formats, project workload/availability, headcount pipeline | `src/features/phase11.test.tsx` (2), `e2e/phase11.spec.ts` (3) |

## Closing status

| Area | Requirement | Final status | Notes |
|---|---|---|---|
| A | Unified dashboard (HR, recruitment, projects, attendance/leave, payroll, AI, approvals) | **Complete** | Live queries, per-section plan + permission gate, role scope, filters, drill-down, export. |
| A6 | Performance indicators | **Blocked** | No performance module (feature `implemented=False`); shown as "not available". |
| B | Multi-step, if/else, approval chains, retries, history | Complete (pre-existing) | — |
| B4 | Parallel approvals | **Complete** | all / any; concurrent decisions tested with threads. |
| B5 | Time-based / scheduled | **Complete** | Existing date triggers + new weekly/monthly schedules. |
| B6 | Escalation | **Complete** | One escalation per approval, then expiry stops the run. |
| B9 | Pause / resume / cancel | **Complete** | Workflow level (existing) and run level (new). |
| B10 | Example workflows | **Partial** | 1–4 as templates; 2 relies on the leave module for the manager decision and attendance update; 5 blocked (performance module). |
| C1 | Hired candidate → onboarding | Complete | Phase 10 hand-over + `recruitment.offer_accepted` event. Hand-over row lock prevents duplicates (second attempt → 409). |
| C2 | Department change → project assignments | **Complete** | Notifies project leads; no automatic reassignment by design. |
| C3 | Approved leave → project availability | **Complete** | Days only, never type/reason. |
| C4 | Exit → asset recovery and access revocation | **Complete** | Asset tasks (existing) + project hand-over task; access ends with deactivation (existing). |
| C5 | Recruitment → headcount planning | **Complete** | Counts per department. |
| C7 | Performance integration | **Blocked** | Module missing. |
| D | AI governance (usage, config, tokens/cost, audit metadata, feature permissions, quotas, versioning, failure/latency, human approval, tenant enablement) | **Complete** | Cost only from admin-entered prices; provider/model remain installation settings. Live AI generation still **needs credentials** (no API key in this environment). |
| E | Reports: recruitment, projects, payroll, workflows, AI; CSV/Excel/PDF; background; history; audit | **Complete** | PDF capped at 2,000 rows. |
| E5 | Performance reports | **Blocked** | Module missing. |
| F | Notification center | **Complete** | In-app, e-mail, push (existing), filters, delivery status, health, retry, dedupe. |
| G | Integration framework | **Complete** | Config, encrypted secrets, status, webhooks (out + in), signatures, retries, failure log, health/tests, enable/disable, adapters. |
| G5 | Live third-party integrations | **Needs credentials** | Verified with mocked HTTP and the live stack's own inbound endpoint only. |
| H | Security and audit | **Complete for Phase 11 surface** | Every new endpoint: server-side permission + plan checks, tenant filters + RLS, audit entries, no secrets/prompt text in responses or logs; tests per area. |
| I | Performance and scalability | **Partial** | Load-tested on one laptop (numbers and caveats in `docs/load-test-50k.md`); the machine was ~4× slower than during Phase 9, so absolute numbers are not comparable to Phase 9. Not tested on production-like hardware. |

### Not done / remaining for Phase 12

- Performance management module (goals, reviews) and everything that depends on it (A6, B10-5, C7, E5).
- Live verification of AI generation, Slack, partner webhooks, calendar and e-signature providers
  (credentials needed), plus the Phase 9 provider blockers.
- Business actions for inbound webhooks (they are verified and recorded only).
- Load testing on production-like infrastructure, separate worker processes per queue, and
  query-level tuning of the dashboard's attendance and approvals sections under higher concurrency.
- Project calendar/timeline views and adding project members from the UI (Phase 10 carry-over).


Final verification (30 Oct 2026): backend 1124 passed; mypy and ruff clean; Vitest 163 passed; build OK; Playwright — all 59 passed across runs (final full run 52/59 with 2 rate-limit 429s and 5 timeouts, all 7 re-run green). Details: `docs/phase11-testing-report.md`.
