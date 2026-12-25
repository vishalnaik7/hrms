# Phase 3: database design

Migration: `backend/migrations/versions/20261207_0035_loans_arrears_settlement.py` (revision **0035**, down-revision 0034). No earlier migration was changed.

Verified on a scratch database (`hrms_p3scratch`): upgrade → downgrade → upgrade round trip, and `alembic check` reports "No new upgrade operations detected". The development database `hrms` was not downgraded.

## New tables (15), all tenant-scoped with RLS policy `rls_tenant`

| Table | Purpose | Key constraints |
|---|---|---|
| `loan_types` | Loan and advance products (`kind` loan/advance), eligibility, interest method, protected net %, shortfall policy, approval stages | unique (tenant, kind, code); advances interest-free (check) |
| `employee_loans` | One application/loan or advance; frozen `terms` and `eligibility` at submission; outstanding principal/interest | status check; `recover_in_full_period_id` for F&F |
| `loan_installments` | Versioned repayment schedule (`schedule_version`); superseded rows kept | status check |
| `loan_transactions` | Insert-only ledger: disbursement, payroll_recovery, manual_repayment, early_closure, settlement_recovery, reversal | unique `idempotency_key`; unique (loan, run) for payroll recovery; unique `reverses_id` |
| `salary_arrears` | Arrear header, lifecycle, totals, messages | four-eyes `approved_by <> calculated_by`; rejection needs reason |
| `salary_arrear_lines` | Per month, per component: paid, revised, difference, explanation, wage tags | FK to the locked `payroll_run_items` row (RESTRICT) |
| `payroll_batch_jobs` | Worker-processed arrears batches | status check |
| `settlement_policies` | Company exit/settlement policy versions (JSON params validated by `SettlementPolicyParams`) | four-eyes; one approved version per effective date |
| `exit_clearances` | Department no-dues per exit; checklist; proposed recovery; history | unique (record, department); reject/waive need comments |
| `payroll_case_files` | Supporting documents (scanned `stored_files`) | subject type check |
| `fnf_settlements` | Settlement header, totals, payout period/run item, payment | HR ≠ calculator; final approver ≠ calculator and ≠ finance; one live settlement per exit |
| `fnf_settlement_items` | Statement lines with source, formula, policy, period, taxable part | manual items need a reason; taxable ≤ amount |
| `gratuity_calculations` | Calculation from an approved rule, or `unavailable` | exempt ≥ 0 |
| `leave_encashment_policies` | Company encashment policy per leave type | four-eyes; divisor check |
| `leave_encashments` | Exit/annual encashments | one live exit encashment per type; one annual per year; four-eyes |

## Changes to existing tables (additive)

| Table | Change |
|---|---|
| `payroll_adjustments` | `source` widened (arrears, settlement, leave_encashment, loan); `source_id`, `source_key`; unique live `source_key` (idempotency) |
| `offboarding_records` | resignation/notice dates, requested last day, notice required/waived days, waiver reason and approver, disablement, exit comments; reason `death`; checks |
| `approval_records` | subject types for loans, arrears, settlements, clearances, encashments, gratuity |
| `leave_balance_transactions` | kind `encashment` (debit keyed `enc-…`, credit-back `encr-…`) |
| `statutory_rule_sets` | kind `gratuity` |
| permissions catalogue | 22 new permissions synced; role grants (see the security audit) |

## Downgrade

Downgrade maps new values back (adjustment source → manual, `encashment` ledger rows → adjustment, `death` → other), deletes Phase 3 approval records and gratuity rule rows, restores the old checks and catalogue, and drops the new tables. **Downgrading deletes Phase 3 data**: back up first; never downgrade production.

## Money and history

Every amount is `Numeric(14,2)` (`MONEY`) and every calculation uses `Decimal`. Approved payroll items are never updated by Phase 3: arrears read `input_snapshot`, and settlements and arrears pay through new adjustments in an open period.
