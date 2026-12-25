# Phase 18 — Architecture

Date: 13 December 2026. Scope: the ten features audited in `docs/phase18-initial-audit.md`.

Phase 18 builds on the existing modular monolith (FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 17 with
row-level security, Redis, a worker process, React + TanStack Query). It adds no new runtime
dependencies, services or infrastructure, and no table duplicates an existing one.

## Building blocks reused

| Concern | Reused component |
|---|---|
| Tenant isolation | `tenant_id` on every new table, the `rls_tenant` policy (company scope or system scope) and the restricted `hrms_app` role (NOBYPASSRLS) |
| Permissions | The `Perm` catalogue and default roles (`app/core/permissions.py`), frozen into migration 0040 with `sync_catalogue` |
| Reporting line | `approval_service.in_reporting_line`, `check_reviewer`, `visibility`, `can_view`, and the advisory `lock` for serialised writes |
| Audit | `audit_service.record`, with metadata limited to identifiers, statuses and counts |
| Notifications | `notification_service.notify` with `dedupe_key`; bodies never carry confidential text |
| Plan gates | `require_feature` (leave, payroll, projects, performance reviews, recruitment); grievances are not gated by plan |
| Exports | `report_exports.write` (CSV, XLSX, PDF) and `file_response` |
| PDFs | `fpdf`, the same library as payslips (revision letters) |
| Worker | `app/scripts/worker.py` `periodic`: leave jobs (existing), 1:1 reminders and grievance escalation (new) |
| Frontend | `@/components/ui`, `@/components/feedback` (Tabs, toast, ConfirmDialog), the `Dialog` component, `useAuth().can/canAny`, `guarded` + `feature` route wrappers, and the existing nav |

## Feature design

### 1–2. Leave year and accrual rules (`leave_year_service`, `leave_service`)

* `leave_year_configs` holds effective-dated start months (1st of the month only, enforced by a check
  constraint). `leave_year_service.year_for(day)` resolves the leave year from these configs. A
  change of start month creates a shorter **transition year**.
* `leave_years` materialises each year with an open/closed status. Year-end close and carry-forward
  run per resolved year, not per calendar year.
* `leave_policies` gains three columns:
  * `accrual_frequency` now also accepts `quarterly`;
  * `accrual_basis` (`leave_year` or `joining_date`);
  * `proration` (`joining_month`, `days` or `none`);
  * `max_balance` (the cap).
* **Idempotency.** Every credit is keyed by (`employee`, `leave type`, `period_key`). Two guards apply:
  * the unique index on the ledger;
  * a unique `leave_accrual_events` row per period, written with `ON CONFLICT DO NOTHING`.

  The accrual job also skips periods already in either table (pre-Phase-18 ledger rows count). A
  worker retry or a manual "run now" therefore never credits twice. This was observed in the E2E
  run: a second manual run credited 0.
* `leave_accrual_runs` logs each scheduled or manual run with its counts and any error.
* `leave_accrual_events` records entitled and credited amounts per period and whether the cap applied.

### 3. Statutory payroll validation (`statutory_validation_service`)

* **No statutory rates in code.** Rules stay in the existing `statutory_rule_sets` (maker-checker,
  `unconfirmed` flag). Phase 18 adds evidence on top of them:
  * `statutory_validation_cases`: worked examples with inputs, expected outputs and a cited source,
    entered by people;
  * `statutory_validation_runs`: runs of the **real** engines on those cases, pinned to a hash of the
    rule parameters;
  * `statutory_rule_validations`: a named expert's outcome (validated or rejected), with
    qualification, scope and evidence.
* **Separation of duties.** The validator must differ from whoever drafted, submitted or approved the
  rule (403 `self_validation`). `validated` needs a passing run on the current parameter hash; any
  change to the parameters makes it stale.
* **Production gate.** `payroll_settings.statutory_production_enabled` can only be switched on (with
  `payroll:compliance:validate` and a note) when every approved rule version in force has a current
  validation; otherwise the request fails with 409 `validation_incomplete`.
* **Historical runs untouched.** `payroll_runs.statutory_validation` (`validated` or `unvalidated`)
  is written only when a run is calculated. Existing runs keep NULL and are never recalculated.
* Every API answer carries a disclaimer: validation records people's statements and is not a
  certification of legal compliance.

### 4. Compensation revision cycle (`compensation_service`)

* `compensation_cycles` (draft, open, closed, applied or cancelled) define eligibility filters and a
  budget %. `compensation_proposals` (draft, submitted, approved, rejected, applied or withdrawn) are
  unique per cycle and employee. `compensation_events` is an append-only history.
* **Authorised approval.** Decisions need `compensation:approve`. The approver must differ from the
  proposer and from the employee: 403 `self_approval` and 403 `own_compensation`, and the DB check
  `decided_by <> proposed_by`.
* **Apply.**
  * Refused while any proposal is undecided (409 `pending_decisions`), or when the effective date
    falls in a locked payroll period (409 `period_locked`).
  * Each approved proposal becomes a **new effective-dated `salary_configurations` row** (the existing
    table); past configurations and payroll runs are untouched.
  * A revision letter is frozen as JSON and rendered to PDF on demand.

### 5–6. Timesheets and billable hours (`timesheet_service`)

* Weekly `timesheets` (Monday start, check constraint) group the existing `time_entries`, which gain
  `billable` and `timesheet_id`. Projects gain `client_name` and `billable_default`.
  `timesheet_events` records each transition. `timesheet_settings.lock_before` sets a company lock
  date.
* Logging time (the existing `project_service.log_time`) is refused in a submitted or approved week
  or before the lock date: 409 `week_locked` or 409 `period_locked`.
* Approval goes through the reporting line (`timesheets:approve`) or company-wide
  (`timesheets:manage`). Self-approval is refused (403, and the DB check `decided_by <> user_id`).
  An approved week can be reopened only with a reason.
* **Billable hours come from approved weeks only.** Time in draft, submitted or rejected weeks is
  reported separately as `not_yet_billable_minutes`. Amounts need `projects:budget` and come from
  `billing_rates`, with the most specific rate winning; minutes without a rate are reported as
  unrated, never estimated.

### 7–8. Continuous feedback and 1:1s (`feedback_service`, `one_on_one_service`)

* **Feedback storage.**
  * `feedback_entries`: kind, visibility (`shared` or `manager_only`), and a relationship derived on
    the server.
  * `feedback_requests`: who asked whom, about whom, and the request status.
* **Feedback and decisions.** No workflow, review, compensation or termination code reads feedback,
  and no domain event is emitted. The summary endpoint returns counts only, with the notice "not used
  to decide pay, promotion or employment".
* **1:1 storage.**
  * `one_on_one_meetings`: the manager–employee pair, recurrence, agenda and shared notes.
  * `one_on_one_action_items`: action items; open ones carry over within the series.
  * `one_on_one_private_notes`: one note per author, unique per meeting and author.
* **Private notes.** The API returns a private note only to its author. HR with
  `performance:read:all` gets a meeting summary without any notes or agenda.
* **Reminders.** The worker sends 1:1 reminders, deduplicated per meeting.

### 9. Recruitment analytics (`recruitment_analytics_service`)

* Read-only and computed from the existing `applications`, `application_events`, `offers`,
  `interviews`, `job_requisitions` and `recruitment_stages`. Nothing is stored, simulated or hard-coded.
* Holders of `recruitment:read` get company scope; a hiring manager without it gets their own
  requisitions only.

### 10. Grievance management (`grievance_service`)

* **Tables.**
  * `grievance_categories`: SLA days and a `sensitive` flag; sensitive categories force
    confidentiality.
  * `grievance_cases`: a `GRV-YYYY-NNNNN` reference allocated under an advisory lock, the status
    machine, priority, due date and escalation level (0–3).
  * `grievance_events` and `grievance_messages`: each carries a complainant-visibility or internal
    flag.
* **Access model.**
  * Handlers hold `grievances:manage`. Confidential cases need `grievances:confidential`, or being
    the assignee.
  * The named respondent can never handle or see the case (`conflict_of_interest`).
  * The complainant sees only their own case, without internal messages and events, and with
    handler names masked as "Case handler".
  * No grievance data appears in the employee directory, manager views, dashboards or notifications.
    Notification bodies carry the reference only.
* **Escalation.** The worker escalates overdue open cases (level ≤ 3, new due date, priority raised
  from level 2), deduplicated.

## Frontend

The Phase 18 screens are in `src/features/phase18/`, with the API client in `src/api/phase18.ts`.

| Route | Screen | Access |
|---|---|---|
| `/leave/year` | Leave year configuration and runs (manage only), and accrual history | `leave:*` |
| `/payroll/statutory/validation` | Rules in force, worked-example runs, expert review, production gate, cases | statutory and compliance permissions |
| `/compensation`, `/compensation/cycles/:id` | Cycles, budget tiles, eligible list, propose/submit/approve/apply | `compensation:manage` or `compensation:approve` |
| `/revision-letters` | The employee's own revision letters (PDF) | — |
| `/timesheets` | My week, Approvals, Billable hours, Billing rates and Settings tabs | Each tab is shown by permission |
| `/feedback` | Received, Given, Give feedback, Requests, My team and Company tabs | Team and company tabs by permission |
| `/one-on-ones`, `/one-on-ones/:id` | Meeting list, scheduling, and a detail view with agenda, action items, shared notes and private note | — |
| `/recruitment/analytics` | Funnel, sources, time to hire/fill, offers, interviews, requisitions; CSV/XLSX/PDF export | — |
| `/grievances`, `/grievances/:id` | My grievances and raise form, handler queue and report, categories, and the case view | — |

Additional frontend changes:

* The leave policy form gains the quarterly frequency and the accrual year, proration and maximum
  balance fields.
* Nav entries are added under the existing sections.
* No logo or brand change was made. The orange palette comes from the existing `brand-*` tokens.
