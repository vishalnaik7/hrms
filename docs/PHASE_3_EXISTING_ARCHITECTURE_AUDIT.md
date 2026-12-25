# Phase 3: audit of the existing architecture (Stage 0)

Date: **7 December 2026**. This audit was done before any Phase 3 code was written, by reading the repository: `backend/app`, `backend/migrations`, `frontend/src` and the tests.

## 0. Corrections to the Phase 3 prompt

| Prompt says | Repository shows |
|---|---|
| "Existing database migrations go up to migration 0032" | The head is **0034**: 0033 (foreign-key indexes, Phase 1) and 0034 (statutory payroll, Phase 2). Phase 3 therefore starts at **0035** |
| Employee lifecycle and "resignation workflow" exist | There is an **offboarding checklist** (`offboarding_records` / `offboarding_tasks`) with an exit date, a reason category, tasks and finalisation. There is **no resignation request flow**: no notice date, no notice period and no last-working-day approval. These are added in Phase 3 |
| Workflow engine handles approvals with delegation | The workflow engine (Phase 8/11/14) runs automation with approval steps, but its docstring forbids changing payroll: "Workflows cannot change … payroll". Domain approvals (leave, expenses, payroll) use `approval_service` with `approval_records`; payroll uses role-based **approval stages**. Delegation (`approval_delegations`) applies to personal approvals only, never to roles |

## 1. Relevant existing models

| Area | Tables | Notes for Phase 3 |
|---|---|---|
| Employee | `employees` (status `probation/active/on_notice/exited`, `date_of_joining`, `employment_type`, department, designation, manager) | Tenure, eligibility and manager scope come from here |
| Exit | `offboarding_records` (exit_date, reason_category resignation/termination/retirement/contract_end/mutual/other, status, finalised), `offboarding_tasks` | **Reused as the exit record** and extended. `exit_date` is the last working day already used by payroll proration |
| Salary | `pay_components` (kind, calculation, `statutory_bases` tags from Phase 2, taxable), `salary_configurations` (effective-dated, never edited after use) and `salary_component_lines` | The wage bases for gratuity, leave encashment and notice pay come from component tags (`basic_da` etc.) |
| Payroll | `payroll_periods`, `payroll_runs` (status machine, fingerprint, `LOCKED` = approved/payment_processing/paid), `payroll_run_items` (lines, messages, **`input_snapshot`**, hash), `payroll_adjustments` (one-off earnings/deductions consumed by the next run, `statutory_bases`, `taxable`), `payroll_payments`, `payslips` | The arrears engine recalculates from `input_snapshot`. Loans, arrears and settlements pay through adjustments and run lines. Payment confirmation reuses `record_payment` |
| Statutory | `statutory_rule_sets` (four-eyes, effective-dated), `employee_statutory_profiles`, `statutory_contributions` | Gratuity rules become a new rule kind in the same store. PF/ESI/PT/LWF/TDS on Phase 3 amounts come from the Phase 2 run step, never a second engine |
| Leave | `leave_types` (`is_paid`), `leave_policies`, `leave_requests`, `leave_balance_transactions` (insert-only ledger, kinds opening/accrual/consumption/adjustment/carry_forward/expiry/reversal) | Encashment becomes a new ledger kind, `encashment` |
| Expenses | `expense_claims` (approved → payroll reimbursement through `add_expense_adjustment`) | Pending reimbursements on exit are taken from here |
| Assets | `assets`, `asset_assignments` | The asset-clearance check lists unreturned assignments |
| Approvals | `approval_records` (insert-only, `subject_type` check), `payroll_run_approvals`, `approval_delegations` | Reused for loan, advance, arrears and settlement history |
| Files | `stored_files` with ClamAV scan and `ensure_servable` | Supporting documents |
| Notifications | `notifications` (in-app, e-mail, push queues) | `notification_service.notify` |
| Audit | `audit_logs` via `audit_service.record` | Every financial action |

**Not present anywhere:** loans, advances, arrears, notice pay, clearance by department, settlement, gratuity, leave encashment. A search for loan, advance, arrear, gratuity, encash, settlement and clearance in `app/models` finds only the Phase 2 `home_loan` tax field and the comment on adjustment tags.

## 2. Existing APIs that Phase 3 touches

- `/api/v1/payroll/*`: settings, components, salary, periods, runs (calculate/submit/approve/cancel/payments/export), adjustments, payslips.
- `/api/v1/offboarding` (checklist API in `hr` / `checklists`): records, tasks, finalise.
- `/api/v1/leave/*`: types, policies, balances, ledger and adjustments.
- `/api/v1/expenses/*`, `/api/v1/assets/*`.
- `/api/v1/payroll/compliance|statutory|tax` (Phase 2).

## 3. Existing frontend pages

- `features/payroll/PayrollPages.tsx`: payroll settings, components, salary, periods, runs and run detail, adjustments, payslips.
- `features/hr/ChecklistPages.tsx`: onboarding/offboarding list and detail.
- `features/statutory/StatutoryPages.tsx`: compliance rules (four-eyes), registers.
- `features/people/PeoplePages.tsx`: declarations; `features/expenses`, `features/time` (leave).
- Patterns: TanStack Query, `guarded([...perms])`, `feature("key", ...)`, the `canAny` helper, `Card/Table/Dialog` components, vitest with mocked API modules, Playwright E2E against the Docker stack.

## 4. Services and reusable building blocks

| Building block | Where | Reused for |
|---|---|---|
| `approval_service.check_reviewer / visibility / can_view / record / lock / user_for_employee` | `services/approval_service.py` | Self vs team vs all scope, no self-approval, advisory locks, history |
| Role-based approval stages | `payroll_service._approve_stage` | Configurable loan, advance and settlement approval chains |
| Delegation lookup | `workflow_service._delegators` | A delegate may decide a manager stage for the delegator |
| Deterministic engine | `payroll_engine.calculate`, `PayInputs.snapshot()`, `round_money` | Arrears recalculation of locked periods, estimate of unpaid salary |
| Statutory step | `statutory_payroll.apply` (tags + taxable on adjustments) | PF/ESI/PT/LWF/TDS on arrears, encashment, gratuity and notice pay when paid |
| Rule store | `statutory_rules_service` + `app/statutory/rules.py` | Gratuity rule kind with sources, unconfirmed points and four-eyes approval |
| Worker | `app/scripts/worker.py` loop, `process_pending_runs` | Arrears batches |
| Exports | `report_exports.write(fmt, …)` (CSV/XLSX/PDF, capped) | Phase 3 reports and the settlement statement |
| Notifications, audit, files | `notification_service`, `audit_service`, `file_service` | Throughout |

## 5. Permissions today

There are no loan, advance, arrears or settlement permissions. Related permissions:
- `offboarding:read/manage`;
- `payroll:read/configure/process/approve`;
- `leave:manage`;
- `expenses:reimburse`;
- `payroll:compliance:manage/approve`.

The system roles are Company admin, HR admin, HR executive, Manager, Payroll admin, Finance and Employee. The catalogue is frozen in each migration through `sync_catalogue`.

## 6. Migration conventions

- One file per revision: `YYYYMMDD_NNNN_slug.py`, with a docstring explaining the change.
- Frozen `CATALOGUE` / `PREVIOUS_CATALOGUE` for RBAC.
- RLS enabled per new table with the `rls_tenant` policy (system scope or `app.tenant_id`).
- Check constraints are named through `op.f`.
- Downgrades never delete business rows; they map new statuses back.
- The test `test_phase1_hardening` compares models with the migrated schema.

## 7. Tests

- Backend: 1,277 tests (pytest, a real Postgres `hrms_test`, fixtures in `tests/conftest.py`).
- Frontend: vitest 181. E2E: 61 Playwright tests.

## 8. Integration conflicts and risks found

| # | Finding | Consequence for Phase 3 |
|---|---|---|
| 1 | `create_salary` **refuses** a salary configuration starting inside an approved period (`period_locked`) and tells the user to record an adjustment | Arrears must **not** insert backdated configurations. The arrears engine takes the revised structure as input, recalculates locked periods from their stored `input_snapshot`, and optionally creates the new configuration from the first unlocked day |
| 2 | Payroll includes an exited employee only if `exit_date >= period start` | A settlement paid in a later period would be skipped. The run must also include employees with a pending settlement, arrears or encashment adjustment in that period |
| 3 | `payroll_adjustments.source` check allows only manual/correction/reversal/expense | Must be widened (arrears, loan, settlement, leave_encashment) with an idempotency key |
| 4 | `approval_records.subject_type` and `leave_balance_transactions.kind` are check-constrained | Must be widened by the migration |
| 5 | The statutory step computes net after PF/ESI/PT/TDS; nothing caps further deductions | Loan and advance recoveries are applied **after** the statutory step, capped by a minimum net pay policy |
| 6 | Run approval links adjustments, overtime and payslips in one transaction | Recoveries, arrears and settlements must be committed in that same transaction (idempotent), never at calculation time |
| 7 | Workflow engine cannot change payroll | Financial approvals use stage lists like payroll, not the workflow engine. Workflow events are still emitted for automation |
| 8 | Offboarding finalisation can deactivate the user | The employee may lose access to the settlement statement. This is documented; HR can download the statement for them |
| 9 | **Legal sources unreachable:** indiacode.nic.in, labour.gov.in and pib.gov.in answered HTTP 403 to automated fetches, and incometax.gov.in did not resolve (checked 7 Dec 2026) | Gratuity rules, the effect of the Code on Social Security 2020, and the tax exemptions for gratuity and leave encashment **cannot be verified** here. They ship as draft templates with their open points, and calculations are unavailable until a compliance approver approves a rule |

## 9. Recommended architecture

1. **One recovery ledger for loans and advances.**
   - The tables `employee_loans`, `employee_loan_installments` and `employee_loan_transactions` carry a `kind` of `loan` or `advance`.
   - The two products stay separate in workflow: separate types and policies, permissions, endpoints, screens and reports.
   - Recovery itself is one engine. The prompt forbids a second payroll engine, and two deduction paths could double-deduct.
2. **Payroll recovery step** after the statutory step inside `process_run`.
   - It adds `LOAN-…`/`ADV-…` deduction lines capped by the policy's minimum net pay.
   - The shortfall policy is partial, defer or manual review.
   - The ledger is written **only when the run is approved**: unique per (loan, run), so a retried run never deducts twice.
   - Loan state joins the run fingerprint, so a manual repayment after calculation forces recalculation.
3. **Arrears.** For each affected locked item, rebuild `PayInputs` from `input_snapshot`, substitute the revised structure from the effective date and the current unpaid days, recalculate, and store per-component original, revised and difference.
   - Approved arrears become tagged, taxable adjustments in a chosen open period. PF/ESI/PT/LWF/TDS are then calculated by Phase 2 in the month paid.
   - Attribution of arrears to the original months for PF/ESI is flagged for compliance review.
4. **Exit.** Extend `offboarding_records` with resignation date, notice date, requested and approved last day, required and waived notice. Add department **clearances** configured in a versioned **settlement policy**.
5. **F&F.** `fnf_settlements` + `fnf_settlement_items`.
   - Items come from the engines: notice pay, leave encashment, gratuity, approved arrears, pending reimbursements, outstanding loans and advances, and manual items with reasons.
   - Final approval turns items into payroll adjustments (and full-recovery flags on loans) in a payout period. The final salary, statutory deductions and TDS come from that run.
   - Payment status follows the existing payroll payment record.
6. **Gratuity.** A new `gratuity` kind in `statutory_rule_sets`, with a draft template, four-eyes approval and a pure calculator.
7. **Leave encashment.** Effective-dated, four-eyes `leave_encashment_policies` per leave type; `leave_encashments` records with an `encashment` ledger entry.
8. **Batch jobs.** A `payroll_batch_jobs` table, processed by the worker in chunks.

## 10. Legal validation requirements

| Topic | Needs | Status at audit |
|---|---|---|
| Gratuity: eligibility, continuous service, wages, 15/26 formula, ceiling, death/disablement, fixed-term employees under the Code on Social Security 2020 | Official Act / Code text and notifications | **Not verified** (sites refused) |
| Leave encashment: statutory minimums (state Shops & Establishments Acts, Factories Act), salary basis and divisor | State laws plus company policy | Company policy only. Statutory minimums **not verified** |
| Tax treatment: exemptions u/s 10(10), 10(10AA); TDS on arrears; relief u/s 89 | Income-tax Act / Income-tax Act 2025 | **Not verified**. Exempt portions are entered by an approver with a reason; otherwise the whole amount is treated as taxable and flagged |
| Notice pay and permitted deductions from final pay (Payment of Wages Act / Code on Wages) | Official text | **Not verified**. Only policy-defined, approved deductions; asset recovery is off unless enabled |
| Payment timelines for final settlement | Code on Wages | **Not verified**. Not enforced; the settlement shows days since the last working day |

## 11. Stage plan and complexity

| Stage | Content | Complexity | Depends on |
|---|---|---|---|
| 1 | Migration 0035 and models | High | Audit |
| 2–3 | Loan types and eligibility, application, stage approvals, disbursement, schedule engine, operations | High | 1 |
| 4 | Advances (same ledger, own flow) and payroll recovery step | High | 2–3 |
| 5 | Arrears engine and batches | High | 1, payroll snapshot |
| 6 | Exit details and clearances | Medium | 1 |
| 7 | Gratuity rule kind and calculator | Medium | Phase 2 rule store |
| 8 | Leave encashment policies, ledger | Medium | Leave ledger |
| 9 | F&F engine | High | 4–8 |
| 10 | Payroll hooks (run inclusion, approval, payment) | High | 4, 5, 9 |
| 11 | Frontend HR and ESS | High | APIs |
| 12 | Notifications and reports | Medium | all |
| 13–14 | Tests, performance, documents | High | all |
