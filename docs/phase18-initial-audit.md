# Phase 18 — Initial Audit (before any code change)

Date: 13 December 2026.

**Inputs:**

* `docs/phase17-final-closure.md`
* `docs/competitor-feature-audit.md`
* `docs/feature-gap-analysis.md`
* `docs/future-product-roadmap.md`
* the code itself: models, migrations (head **0039**), services, routers, frontend, tests

**Baseline (12 December 2026, last full runs):**

| Suite | Result |
|---|---|
| Backend | 1393/1393 |
| Vitest | 207/207 |
| E2E | 70/70 |

**Stack used for this phase:** the local Docker stack. The database is on host port 5434 and
the frontend on 8081.

**Shared building blocks reused by every feature:**

| Building block | Location |
|---|---|
| `AuthContext` and permission checks | `app/core/context.py`, `app/core/permissions.py` |
| Reporting-line visibility (`visibility`, `can_view`, `check_reviewer`, `in_reporting_line`), advisory `lock`, `claim_daily_run` | `app/services/approval_service.py` |
| Audit log (`record`, `diff`, value masking) | `audit_service` |
| In-app, e-mail and push notifications with dedupe keys | `notification_service.notify` |
| Domain events for the workflow engine | `workflow_service.emit` |
| Plan gates (`require_feature`) | `app/billing/features.py` |
| Row-level security | Each migration enables RLS with the `rls_tenant` policy (`tenant_id = app.tenant_id`, or system scope) and freezes the RBAC catalogue (`sync_catalogue`) |
| CSV/XLSX/PDF exports | `report_exports` |
| PDF rendering (`fpdf`) | `payslip_pdf` |

## Feature 1 — Configurable leave year

| Item | Finding |
|---|---|
| Existing implementation | The leave year is hard-coded to the calendar year: `leave_service.accrue` (`year_start = date(as_of.year, 1, 1)`), `close_year(year)` (31 Dec → 1 Jan), `balances.taken_this_year` (1 Jan), and `run_jobs` (`close_year(today.year - 1)`). The `LeavePolicy.annual_entitlement` comment says "1 January – 31 December". |
| Missing | Year configuration (calendar, financial or another start month); organisation-level settings with effective dates; transitions such as a short year when switching; a historical record of leave years; admin screen; overlap and backdating validation. |
| API endpoints | None for the leave year. Related: `/leave/types`, `/leave/types/{id}/policies`, `/leave/balances`. |
| Tables | `leave_types`, `leave_policies`, `leave_requests`, `leave_balance_transactions`. There is no leave-year table. |
| Frontend | Leave-type and policy admin in `features/time` (TimeSettingsPage). There is no leave-year UI. |
| Permissions | `leave:manage` to configure; reading the current year is allowed to anyone with leave access. |
| Tenant isolation | New tables are tenant-scoped with RLS; the worker runs in system scope per tenant. |
| Missing tests | Non-calendar years, transitions, overlap validation, history. |
| Plan | Add the `leave_year_configs` table (effective-dated start month) and the `leave_years` table (materialised years with open/closed status). Add a `leave_year_for(day)` resolver. Make accrual, close-year, `taken_this_year` and the worker use the resolved year. Keep calendar-year period keys identical, so existing ledgers and tests are unchanged. Add an admin page. |

## Feature 2 — Leave accrual rules

| Item | Finding |
|---|---|
| Existing implementation | `accrual_frequency` takes `annual`, `monthly` or `none`. Annual accrual is prorated for joiners by joining month; monthly accrual uses cumulative half-day rounding. Jobs are idempotent through the unique index (`employee_id`, `leave_type_id`, `kind`, `period_key`) with `ON CONFLICT DO NOTHING`. Year-end expiry and carry-forward up to `carry_forward_max`, carry-forward expiry, and a daily claim per tenant (`claim_daily_run`) already exist. A manual adjustment (`POST /leave/balances/adjust`) already requires a note (3–500 characters) and writes the `leave.balance_adjusted` audit entry. |
| Missing | Quarterly frequency; joining-date (anniversary) accrual; a choice of proration method; a maximum balance cap; accrual history with cap details; a run log; a manual "run now" trigger; UI for accrual settings and history. |
| API endpoints | `/leave/balances/adjust` and `/leave/ledger` exist. |
| Tables | `leave_policies` and `leave_balance_transactions`. |
| Frontend | The policy form has entitlement, frequency and carry-forward fields only. |
| Permissions | `leave:manage`. Accrual history for one's own record uses the existing leave visibility (self/team/all). |
| Missing tests | Cap, quarterly accrual, anniversary accrual, retry idempotency with history, manual run. |
| Plan | Extend `leave_policies` with `accrual_basis`, `proration`, `max_balance` and the `quarterly` frequency. Add `leave_accrual_events` (unique per employee, type and period: the idempotency anchor and history, including capped amounts) and `leave_accrual_runs`. |

## Feature 3 — Statutory payroll validation

| Item | Finding |
|---|---|
| Existing implementation | `statutory_rule_sets`: effective-dated versions for PF, ESI, PT, LWF, income tax and gratuity, with sources and unconfirmed facts; four-eyes approval (DB check `approved_by <> created_by`); overlap check on approval; `end_rule`; `used_after`, which protects rules used by locked payroll. The engines are pure functions in `app/statutory/` (`pf`, `esi`, `pt`, `lwf`, `fnf.gratuity`). `payroll_settings.statutory_mode` is `external` or `calculated`. `statutory_reports_service.issues` warns about pending rules and missing tax rules. Locked runs keep their figures (snapshot hash). Shipped templates: PF ×2, ESI, PT-Maharashtra, gratuity. All are drafts that list unconfirmed facts; there are no LWF or income-tax templates. |
| Missing | Expert validation of a rule version, separate from four-eyes approval; validation test cases (inputs and expected outputs from an authoritative source) executed against the engines; validation reports; a production gate requiring compliance-expert sign-off before calculated statutory payroll is marked production; recording the validation state on each calculated run. |
| API endpoints | `/payroll/compliance/rules` (CRUD, submit, decision, end) and templates; `/payroll/statutory/*` registers; `/payroll/settings`. |
| Tables | `statutory_rule_sets`, `employee_statutory_profiles`, `statutory_contributions`, `payroll_settings`, `payroll_runs`. |
| Frontend | `features/statutory` (rules and registers). |
| Permissions | `payroll:compliance:manage` and `payroll:compliance:approve` exist. A new `payroll:compliance:validate` permission is held only by Company Admin by default; companies grant it through a custom role to their compliance expert. |
| Constraints | No statutory rate or rule is invented: test cases and their expected values are entered by people, with a source. Nothing claims legal compliance. Historical payroll is never recalculated. |
| Missing tests | Validation cases, runs, sign-off rules (validator ≠ drafter ≠ approver), the production gate, the run label. |
| Plan | Add `statutory_validation_cases`, `statutory_validation_runs` and `statutory_rule_validations`. Add `statutory_production_enabled*` columns on `payroll_settings` and a `statutory_validation` column on `payroll_runs`. Add a validation report endpoint and a UI tab. |

## Feature 4 — Compensation revision cycle

| Item | Finding |
|---|---|
| Existing implementation | `salary_configurations` + `salary_component_lines`: effective-dated monthly pay, where a change is a new row. `employees.annual_ctc`. `arrears_service` recalculates backdated revisions after payroll is locked. `employees:update:compensation` and `payroll:configure` exist. |
| Missing | Revision cycles; eligibility (department, designation, service); proposals as a percentage or fixed amount; approval with separation of duties; applying a revision as a new salary configuration on the effective date; history; letter; audit trail. |
| Tables | Salary and payroll tables only. |
| Frontend | Salary configuration editing in `features/payroll`; no cycle UI. |
| Permissions | New permissions: `compensation:manage` (HR Admin, Payroll Admin) and `compensation:approve` (Finance, Company Admin). Nobody approves their own proposal or their own salary. |
| Plan | Add the `compensation_cycles` and `compensation_proposals` tables. Applying creates salary configurations by scaling fixed component lines and updates `annual_ctc`. Already-locked periods are handled by the existing arrears flow (documented, not automatic). The letter PDF is rendered from the frozen proposal content. |

## Feature 5 — Timesheet approval

| Item | Finding |
|---|---|
| Existing implementation | `time_entries`: per-task minutes logged by project members when `projects.track_time` is on (`project_service.log_time`, `time_entries`, workload). There is no submission, approval or locking. |
| Missing | Weekly timesheets with daily entries; submit; manager approve, or reject with a comment; resubmit; approval history; locking (approved weeks plus a company lock date); notifications; RBAC. |
| Plan | Reuse `time_entries` (no duplicate entry table). Add the `timesheets` table (one per user and week, with status and version) and the `timesheet_settings` table (lock date). Add `time_entries.timesheet_id` and `billable`. `log_time` refuses entries in submitted, approved or locked weeks. New permissions: `timesheets:submit` (self), `timesheets:approve` (reporting line) and `timesheets:manage` (all, unlock, lock date). Gated by the Projects add-on. |

## Feature 6 — Billable hours tracking

| Item | Finding |
|---|---|
| Existing implementation | `projects.budget_amount` and `projects:budget`. There is no billable flag, client, rate or billable report. |
| Plan | Add `projects.client_name` and `billable_default`; `time_entries.billable`; the `billing_rates` table (project and/or person, effective date, currency), managed with `projects:budget` and audited. Reports use **approved timesheets only**: hours by project, employee and client, with amounts only for `projects:budget` holders. |

## Feature 7 — Continuous feedback

| Item | Finding |
|---|---|
| Existing implementation | `review_feedback`: 360 feedback tied to a review, shown aggregated and anonymised. Recognition posts are public kudos. There is no anytime feedback. |
| Plan | Add `feedback_entries` (giver, recipient, relationship, type, visibility `shared` or `manager_only`) and `feedback_requests` (ask someone for feedback; complete or decline). New permission `feedback:give` for everyone. HR reads everything through `performance:read:all`. Reports are aggregated counts only. Feedback has no link to pay, promotion or termination decisions, and no workflow trigger. |

## Feature 8 — Employee–manager 1:1 meetings

| Item | Finding |
|---|---|
| Existing implementation | Nothing exists. |
| Plan | Add `one_on_one_meetings` (series and recurrence, agenda, shared notes, follow-up date), `one_on_one_private_notes` (author only) and `one_on_one_action_items`. Only the manager in the reporting line and the employee see a meeting; HR (`performance:read:all`) sees metadata only, never notes. Reminders are sent by a worker job, de-duplicated per meeting and day. New permission `one_on_ones:use`, held by every role. |

## Feature 9 — Recruitment analytics

| Item | Finding |
|---|---|
| Existing implementation | Enterprise dashboard recruitment section (open requisitions, applications, hires). `report_library._recruitment_funnel`: applications per stage. Data available: `job_requisitions` (status, approved/published times, department), `applications` (source, `assigned_to`, status, `created_at`), `application_events` (stage history with timestamps), `interviews`, `offers` (status, `sent_at`, `responded_at`). |
| Missing | Funnel conversion, interview conversion, time-to-hire, time-to-fill, offer acceptance, source and recruiter performance, department breakdown, date filters, export. |
| Plan | Add `recruitment_analytics_service`, which computes everything from real rows (no new tables). Add `GET /recruitment/analytics` and its export (CSV/XLSX) for `recruitment:read`. Add a frontend analytics page. |

## Feature 10 — Grievance management

| Item | Finding |
|---|---|
| Exact audit status | **MISSING** (audit row 100). The only related code is `ai_operations_service`, which classifies HR queries and routes a "grievance" query to a person. There is no case storage. |
| Plan | Add `grievance_categories` (SLA days, sensitive), `grievance_cases` (reference, complainant, optional respondent, confidential, status machine, assignee, escalation level, SLA due date), `grievance_events` (append-only) and `grievance_messages` (internal or shared with the complainant). New permissions: `grievances:submit` (everyone), `grievances:manage` (HR Admin) and `grievances:confidential` (Company Admin only by default). Managers have no access. Audit metadata never contains the narrative. A worker job escalates on SLA breach. |

## Test approach

Each feature gets a backend test module covering:

* happy paths;
* validation (422);
* RBAC (403/404);
* cross-tenant 404;
* RLS, through the restricted `hrms_app` role used by every test;
* audit rows;
* idempotency.

There are also Vitest component tests, a Playwright `phase18.spec.ts`, and full regression runs of
backend, Vitest and E2E.
