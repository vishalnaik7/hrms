# Phase 17 — Security Review

Scope: all Phase 17 changes, listed in `phase17-architecture.md` §1. The review was done by
reading the code and running the tests. **No external penetration test was done.**

## 1. Tenant isolation

| Check | Result |
|---|---|
| New tables have RLS | `cost_centers`, `org_change_requests`, `privacy_requests` and `legal_holds` all get `rls_tenant` (system or matching tenant) in migration 0037. The RLS suite passes. |
| Explicit tenant filters as well as RLS | Every service query filters `tenant_id == ctx.tenant_id` (defence in depth) |
| References cross-checked | Org changes validate department, location and manager in the same tenant (`_validate_references`). Holds and requests check that the employee belongs to the tenant. The assignee must be a member of the tenant. |
| Cross-tenant tests | `test_phase17_org`, `test_phase17_governance`: globex gets 404 or an empty list for acme ids. E2E: a globex token on the acme host is refused. |
| Platform usage | Read under `rls.elevated(reason)` (audited scope). Returns counts and settings only. The E2E test checks no employee e-mail appears. A company token on the platform host is refused. |

## 2. Authorisation

* New permissions: `org:changes:manage` and `privacy:manage`. They are granted to HR Admin and
  Company Admin only. They are frozen in the migration catalogue and restored on downgrade.
* Checks are on the route **and** in the service (`_require`).
* Employee tokens get 403 on all Phase 17 admin endpoints (backend tests and E2E). Read access
  to cost centres follows `org:read`, the same as departments.
* Workflow insights need `workflows:manage`. Access history needs `audit:read`.
  Classification needs `audit:read` or `privacy:manage`.

## 3. Privileged actions need a reason, and are audited

| Action | Reason | Audit |
|---|---|---|
| Tenant suspend or reactivate | **required** (new, 3–500 characters) | platform audit with the reason |
| Org change batch | required | `org.changes_submitted`, plus `org.change_applied` / `org.change_failed` per change |
| Legal hold place / release | required (matter + reason / release reason) | `legal_hold.placed` / `legal_hold.released` |
| Privacy request close | written outcome required | `privacy_request.updated` |
| Cost centre create / update / assign | — (configuration) | `cost_center.created` / `.updated`, `department.cost_center_changed` |

## 4. Data exposure

* Access history returns actor, action and time, **never field values**.
* The classification registry lists categories only.
* Usage, health and insight endpoints return aggregates only.
* Error groups in workflow insights mask variable parts (numbers, ids, e-mails) before grouping
  (`_error_group`, tested).
* Attrition suppression prevents small-group disclosure under department or location filters.

## 5. Integrity and safety

* Org changes are validated as a whole batch, so nothing is half-saved. Manager loops are
  refused after simulating every change in the batch. Each change is re-validated at apply
  time; a failure is recorded, never half-applied.
* No backdated changes. Corrections stay on the employee record with its own audit.
* Erasure is blocked under legal hold, and retention skips held employees. **No automatic
  deletion** anywhere. Tenant deletion is design only.
* No real payments: billing stays on the simulator in development, Razorpay live mode is
  untouched, and no plan is changed automatically.

## 6. Dependencies and scans

* No new runtime dependencies (backend or frontend).
* `pip-audit`: no known vulnerabilities.
* `npm audit` (all and production): 0 vulnerabilities.
* Ruff and mypy are clean (290 source files); `tsc` is clean.

## 7. Residual risks

* `storage_mb` and `api_requests_monthly` limits are measured but **not enforced**. The UI
  states this.
* The privacy registry is maintained by hand in code. It can drift from new fields unless it
  is reviewed each release.
* The API contract change (tenant status reason) affects platform-console clients only. It is
  documented in the developer guide.
* No staging or production verification (no environment exists).
