# Phase 17 — Final Closure

Date: 2026-12-12 · Migrations: head **0039** (0037 schema + RLS + permissions; 0038 and 0039
indexes).

## 1. Status

| Status | Value |
|---|---|
| Engineering complete | **Yes**, for the scope decided in `phase17-initial-audit.md` §13 |
| Locally verified | **Yes**: backend 1393/1393, vitest 207/207, E2E 70/70, tsc, build, ruff, mypy, audits |
| Staging verified | **No**: no staging environment |
| Production ready | **No**: no staging run, no production infrastructure or credentials, no external penetration test |
| Production deployed | **No**: not authorised by the Phase 17 prompt |

## 2. Delivered

1. Attrition rate (monthly, period, annualised) and retention, with definitions and suppression.
2. Cost centres and the department-to-cost-centre mapping.
3. Scheduled and bulk organisation changes:
   * batch validation, including simulated reporting loops;
   * the worker applies due changes and re-validates them;
   * cancel, and a company-wide history.
4. Workflow intelligence:
   * success rate, p50/p95 durations, failing steps and grouped errors;
   * approval bottlenecks per step;
   * version list and structural comparison;
   * all read-only.
5. Platform tenant administration:
   * usage, health, limits and entitlements;
   * per-tenant administrative history;
   * a reason is required to suspend or reactivate a company.
6. Measured storage and API usage; usage warnings at 80 % and at or over the limit.
7. API developer guide, including the deprecation policy and the documented contract change.
8. Data governance:
   * classification registry;
   * employee access history (no values);
   * privacy requests;
   * legal holds, which retention and erasure respect.
9. Attendance list performance, measured before and after (migrations 0038 and 0039).
10. UI for items 1–6 and 8, using the existing components and the orange branding.

## 3. Not delivered, with reasons

* Diversity analytics: not authorised, and it needs a legal basis.
* Dashboard customisation: deferred.
* New AI features: no provider to evaluate them; live AI is **BLOCKED (credentials)**.
* Tenant export and deletion: **design only**; nothing destructive.
* Keyset pagination for attendance: it would change the API contract.
* Enforcing the storage and API limits: they are shown only.

## 4. Known issues and risks

* The 0038 index analysis was first done as the DB owner, which bypasses RLS. 0039 corrects it.
  Future analysis must run as `hrms_app` (see the performance report).
* The privacy classification registry is maintained by hand.
* The tenant-status `reason` requirement breaks old platform-console clients. It is documented.
* All external integrations are still blocked: AI, Razorpay live verification, SMTP, SMS,
  Slack, S3, IdP and Sentry.

## 5. Approval needed for anything further

* Production deployment needs separate, explicit approval.
* Phase 18 has **not** been started.
