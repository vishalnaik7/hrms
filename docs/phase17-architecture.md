# Phase 17 — Architecture

Phase 17 adds features to the existing modular monolith. It adds no new services, engines or
dependencies. Every new table is tenant-scoped and has an RLS policy. Every new endpoint sits
behind the existing RBAC catalogue and plan entitlements.

## 1. What was added and where

| Area | Backend | API | UI |
|---|---|---|---|
| Attrition and retention | `analytics_service._attrition` (new section in the existing people-analytics response) | `GET /analytics/people` (unchanged contract, one more section) | `features/strength/AnalyticsPage.tsx` → `Attrition` |
| Cost centres | `models/governance.CostCenter`, `departments.cost_center_id`, `org_admin_service` | `/org/cost-centers`, `PUT /org/departments/{id}/cost-center` | `/admin/org-changes` |
| Scheduled and bulk org changes | `OrgChangeRequest`, `org_admin_service.submit / cancel / apply_due` | `/org/changes`, `POST /org/changes/{id}/cancel` | `/admin/org-changes` |
| Due-change job | `scripts/worker.py` periodic pass → `org_admin_service.apply_due` | — | — |
| Workflow insights | `workflow_insights_service` (read-only) | `/workflows/insights`, `/workflows/bottlenecks`, `/workflows/{id}/versions`, `/workflows/{id}/compare` | Workflows → **Insights** tab |
| Tenant usage and history | `tenant_admin_service` | `GET /platform/tenants/{id}/usage`, `GET /platform/tenants/{id}/history` | Platform tenant detail page |
| Reason for tenant status | `TenantStatusUpdate.reason` is now required | `PATCH /platform/tenants/{id}/status` | Button disabled until a reason is typed |
| Measured usage and warnings | `billing/usage.py` (`_storage_mb`, `_api_requests_30d`, `UsageLine.warning`) | `warning` field added to usage lines | `UsageMeter` messages and colour |
| Privacy and data governance | `PrivacyRequest`, `LegalHold`, `governance_service` | `/privacy/*` | `/admin/privacy` |
| Retention respects legal hold | `verification_service.apply_retention` + `governance_service.not_held` | — | — |
| Attendance list performance | `attendance_service.list_attendance` (deferred join) + migrations 0038/0039 | unchanged | unchanged |

## 2. Data model (migration 0037)

* `cost_centers`: `code` is unique per tenant, plus `name`, `description` and `status`.
  `departments.cost_center_id` is a nullable FK with `ON DELETE SET NULL`.
* `org_change_requests`:
  * `changes` (JSONB, only the fields being changed) and `previous` (recorded when applied);
  * `effective_date`, `reason` and `batch_id`;
  * `status`: scheduled → applied | cancelled | failed, plus `failure_reason`.
  * Indexes: due changes (tenant, status, date), per employee, per batch.
* `privacy_requests`:
  * `reference` (`PRQ-000001`, unique per tenant);
  * `request_type`: access, correction, erasure, export, restriction or objection;
  * `status`, `received_on`, and `due_on` (a check enforces `due_on >= received_on`);
  * `resolution` and `assigned_to`.
* `legal_holds`:
  * `employee_id` with `ON DELETE RESTRICT`, so an employee on hold cannot be removed;
  * `matter`, `reason`, and who placed and released the hold;
  * a partial index on active holds.
* RLS on all four tables uses the standard `rls_tenant` policy: system scope, or tenant scope
  with the matching `app.tenant_id`.
* The RBAC catalogue gains two permissions. Both go to HR Admin; Company Admin has every
  permission. The previous catalogue is restored on downgrade.
  * `org:changes:manage`
  * `privacy:manage`
* Migrations 0038 and 0039 add indexes only (details in `phase17-performance-report.md`).

## 3. Org changes (no second engine)

Applying a change re-uses the existing employee path. Nothing parallel was built:
* `employee_service._validate_references`: department, location and manager must exist, be
  active and belong to the tenant;
* `record_assignment`: the per-employee assignment history;
* the workflow event `employee.department_changed`: existing workflows react as before;
* `project_service.on_employee_moved`;
* audit `org.change_applied`.

Validation runs on the whole batch before anything is saved:
* employees must be in the tenant and not archived;
* no duplicate employees in the batch;
* no backdating;
* no clash with an already scheduled change on the same date;
* references must be valid;
* the **manager graph is simulated with all changes in the batch**, so a loop created by two
  rows together is refused.

At apply time the worker re-runs the validation, inside a savepoint per change. A change that
has become invalid in the meantime (for example, its department was archived) is marked
`failed` with a reason and audit `org.change_failed`. It is never half-applied.

## 4. Read-only intelligence

Nothing in `workflow_insights_service` writes. Its figures come from:
* `workflow_runs`, `workflow_run_steps` and `workflow_approvals`;
* `workflow_versions` for the structural diff.

Changes are still made by a person in the editor and published as a new version. This keeps
the rule that AI or analytics never change an active workflow silently.

## 5. API developer guide

See `phase17-api-developer-guide.md`. It covers versioning, errors, request IDs, pagination,
idempotency, webhooks, the deprecation policy and troubleshooting.
