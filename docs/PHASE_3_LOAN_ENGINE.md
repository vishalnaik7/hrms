# Phase 3: loan engine

Code: `backend/app/settlement/loans.py` (pure), `backend/app/services/loan_service.py`, `backend/app/services/settlement_payroll.py`.

## Lifecycle

draft → submitted → under_approval → approved → (ready_for_disbursement) → disbursed → closed. A loan can be rejected or cancelled before it is disbursed.

- **Eligibility** is checked against the type's policy, one check at a time with an explanation. The checks are: status, employment type, department, designation, tenure, minimum and maximum amount, salary multiple, installments, open items, and whether the schedule leaves the protected net pay. An ineligible application cannot be submitted (422 `not_eligible`). The terms are frozen at submission, so later policy changes affect only new applications.
- **Approval stages** are configured per type. Each stage is one of: the manager (or the manager's active delegate), holders of listed roles, or any holder of the approve permission within their reach. Nobody approves their own application, and nobody approves two stages of the same one. The final stage may grant a lower amount or different installments.
- **Disbursement** needs a payment reference and an idempotency key, and the disburser cannot be the applicant. The schedule (version 1) is created from the disbursed amount. Nothing is marked disbursed without a recorded reference.

## Schedules

| Method | Formula |
|---|---|
| none | principal ÷ n; the last installment absorbs rounding |
| simple (flat) | interest = P × r × n/12, spread evenly |
| reducing (EMI) | EMI = P·i·(1+i)^n / ((1+i)^n − 1) with i = r/12; interest is charged on the opening balance; the last installment clears the balance |

Rounding is to the paise or the rupee. Verified: 1,00,000 at 12 % over 12 months gives EMI 8,884.88, total principal exactly 1,00,000.00 and interest 6,618.53.

The interest rate is company data, not law. Interest-free and concessional loans may create a perquisite value for income tax. **This is not calculated** and is flagged for compliance review (see the legal validation document).

## Recovery through payroll

1. `process_run` runs the existing salary engine and then the Phase 2 statutory step (PF/ESI/PT/LWF/TDS).
2. Due installments are recovered next, oldest first, with interest before principal.
3. The protected net is `min_net_pay_percent` × gross. If the net cannot cover the due amount, the type's shortfall policy applies:
   - `partial`: recover what fits.
   - `defer`: recover nothing and carry the amount forward (info message).
   - `manual_review`: recover nothing and raise a warning, so the run needs review.
4. A final settlement ("recover in full") recovers the whole closure amount without future interest, up to what the net allows. Any remainder stays outstanding and is reported.
5. The ledger is written **only when the run is approved**. Each entry is idempotent by the key `run:{run}:{loan}` and by a unique (loan, run) index. A recalculated or cancelled run writes nothing.

## Repayment, closure, restructuring and reversal

- **Manual repayment:** idempotent by key. A prepayment regenerates the remaining schedule, keeping either the tenure or the installment amount. Closure requires exactly the closure amount: principal plus interest already due.
- **Restructure:** creates a new schedule version. It is refused if it would change a month in an approved period.
- **Reversal:** inserts a reversing transaction (each transaction can be reversed once).
  - A reversed payroll recovery is refunded as a non-taxable adjustment in a chosen open period. Approved payroll is never edited.
  - A closed loan is reopened if needed.

## Tests

`tests/test_phase3_engines.py` covers schedules, allocation and the recovery policies. `tests/test_phase3_loans.py` covers:
- eligibility;
- stages and separation of duties;
- separation of loans and advances;
- access and isolation;
- idempotent disbursement;
- recovery once on approval;
- deferral for the protected net;
- repayment, reversal and closure.
