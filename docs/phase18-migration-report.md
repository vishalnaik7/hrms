# Phase 18 — Migration report

* **Migration:** `backend/migrations/versions/20261213_0040_phase18_features.py`
* **Revision:** `0040`
* **Down revision:** `0039`

No historical migration was modified.

## Contents

### New tables

There are 23 new tables. Each has a `tenant_id` foreign key with `ON DELETE CASCADE`, an index on
`tenant_id`, RLS enabled and the `rls_tenant` policy.

| Area | Tables |
|---|---|
| Leave | `leave_year_configs`, `leave_years`, `leave_accrual_runs`, `leave_accrual_events` |
| Statutory validation | `statutory_validation_cases`, `statutory_validation_runs`, `statutory_rule_validations` |
| Compensation | `compensation_cycles`, `compensation_proposals`, `compensation_events` |
| Timesheets | `timesheets`, `timesheet_events`, `timesheet_settings`, `billing_rates` |
| Feedback and 1:1s | `feedback_requests`, `feedback_entries`, `one_on_one_meetings`, `one_on_one_private_notes`, `one_on_one_action_items` |
| Grievances | `grievance_categories`, `grievance_cases`, `grievance_events`, `grievance_messages` |

### New columns on existing tables

All new columns are nullable or have a server default, so existing rows are valid without a
backfill.

| Table | Columns |
|---|---|
| `leave_policies` | `accrual_basis` (default `leave_year`), `proration` (default `joining_month`), `max_balance` |
| `payroll_runs` | `statutory_validation` (NULL for every existing run: history is not rewritten) |
| `payroll_settings` | `statutory_production_enabled` (default false), `statutory_production_enabled_by`, `statutory_production_enabled_at`, `statutory_production_note` |
| `projects` | `client_name`, `billable_default` (default false) |
| `time_entries` | `billable` (default false), `timesheet_id` (foreign key with `SET NULL`, indexed) |

### Constraints

The migration adds check constraints for every status, kind or enum column. It also adds these
named rules:

| Constraint | Rule |
|---|---|
| `ck_leave_year_configs_first_of_month` | A leave year config starts on the 1st |
| `ck_timesheets_monday` | A timesheet week starts on a Monday |
| `ck_timesheets_not_self` | The approver is not the timesheet owner |
| `ck_compensation_proposals_four_eyes` | The approver is not the proposer |
| `ck_billing_rates_target` | A rate names a project or a person |
| `ck_feedback_requests_not_self` | A user cannot request feedback from themselves |
| `ck_grievance_cases_respondent` | The respondent is not the complainant |
| `ck_grievance_cases_escalation` | Escalation level is between 0 and 3 |
| `ck_one_on_one_meetings_pair` | The two participants differ |
| `ck_one_on_one_meetings_duration` | Duration is between 5 and 480 minutes |

The existing `ck_leave_policies_accrual` constraint is replaced to allow `quarterly`.

### Unique keys

| Key | Protects |
|---|---|
| `leave_accrual_events` (`employee`, `leave type`, `period_key`) | Idempotent accrual |
| `timesheets` (`tenant`, `user`, `week_start`) | One sheet per user and week |
| `compensation_proposals` (`cycle`, `employee`) | One proposal per employee and cycle |
| `grievance_cases` (`tenant`, `reference`) | Unique case references |
| `billing_rates` (`tenant`, `project`, `user`, `effective_from`) with `NULLS NOT DISTINCT` | One rate per target and date |
| Unique names | Cycles, categories, leave year dates |

### Indexes

Composite indexes match the list and filter queries:

* timesheet status and week;
* grievance status and due date, assignee, complainant;
* 1:1 manager, employee, due and series;
* feedback requester and responder;
* validation runs per rule;
* accrual events per employee.

### RBAC catalogue

The catalogue is synced with 11 new permissions and their default role grants.

## Downgrade

The downgrade:

1. Restores the previous RBAC catalogue and removes the new permissions and grants.
2. Restores the old accrual check constraint, mapping any `quarterly` policy to `monthly` so the old
   constraint holds. This is documented in the code.
3. Drops the new columns and foreign keys.
4. Drops the 23 tables.

Downgrading loses Phase 18 data by design. It must never be run on a database whose Phase 18 data
matters.

## Verification (13 December 2026)

| Check | Where | Result |
|---|---|---|
| `alembic upgrade head` (0039 → 0040) | Fresh scratch database `hrms_p18_scratch` | OK |
| `alembic downgrade 0039` | Same scratch database | OK; `alembic current` = 0039 |
| `alembic upgrade head` again | Same scratch database | OK; `alembic current` = 0040 (head) |
| RLS on the new tables after upgrade | Scratch database (`pg_class.relrowsecurity` and `pg_policy`) | 23/23 RLS enabled, 23/23 `rls_tenant` policies |
| Scratch database removed afterwards | — | `DROP DATABASE hrms_p18_scratch` |
| Test database built from migrations | `hrms_test`, every pytest session | 0040 applied (all suites ran on it) |
| Dev database upgrade, **upgrade only** | `hrms` through the rebuilt `migrate` image (`docker compose up -d --build`) | 0039 → 0040. `alembic_version` = 0040. Existing data intact (60,135 employees present after the upgrade). Never downgraded |

The dev DB was not reset, and no data was deleted.

**Not done:** no staging or production database was touched. Deployment is out of scope.
