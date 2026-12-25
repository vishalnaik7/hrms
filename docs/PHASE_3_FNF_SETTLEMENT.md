# Phase 3: exit, clearance and Full & Final settlement

Code:
- `backend/app/services/exit_service.py`: policy, exit details, clearances;
- `fnf_service.py`: settlement;
- `encashment_service.py`: gratuity and encashment;
- `settlement_payroll.py`: payroll hooks;
- `app/settlement/fnf.py`: pure calculators.

## Exit record

The existing offboarding record is the exit. Phase 3 adds:
- resignation date, notice date and requested last day;
- required notice days, which override the policy;
- waived days, with a mandatory reason and the approver recorded;
- disablement, exit comments, and the reason `death`.

`exit_date` remains the approved last working day, which payroll already uses for proration.

## Settlement policy (company policy, four-eyes)

The policy sets:
- notice rules by employment type and probation, plus a default;
- exit reasons for which a notice shortfall is **recovered** (resignation only);
- exit reasons for which the company **pays in lieu** (termination, mutual);
- the notice wage tags and divisor (a fixed number or the calendar days of the month);
- clearance departments: who clears (roles and/or the manager), checklist items, automatic checks;
- whether clearance must be complete;
- whether asset recoveries proposed by clearances may be deducted (default **off**).

A settlement cannot be calculated without an approved policy (409 `no_policy`).

## Clearance

Departments are generated from the policy, idempotently. Automatic checks list facts and never deduct anything:
- unreturned assets;
- open loans and advances;
- unsettled expense claims.

A department can be cleared only after its checklist is ticked. Rejecting or waiving needs a comment. Only the configured roles or the manager decide, and nobody decides their own exit. Decisions are locked once finance has approved the settlement.

## Statement items

| Item | Source | How |
|---|---|---|
| Final salary | Payout payroll run | Not computed here: prorated to the last day with PF/ESI/PT/LWF and **final-month TDS** (no later months projected) |
| Notice recovery / pay in lieu | Exit + policy | Shortfall = required − served − waived; rate = wage ÷ divisor |
| Leave encashment | Approved encashment policy + ledger balance | One live exit encashment per leave type |
| Gratuity | Approved `gratuity` rule only | "Unavailable" with a warning if no approved rule |
| Arrears, reimbursements | Their own flows | Listed for information, with warnings if not yet in the payout period |
| Loans and advances | Loan ledger | Closure amount recovered by the payout run within the protected net; any remainder is reported |
| Clearance recoveries | Department proposal | Only if the policy allows it |
| Manual items | User | Reason required; asset recovery refused unless the policy allows it |

Taxable part: gratuity and leave encashment are **fully taxable** unless an approver records the taxable part with the reason and legal basis.

## Approval and payout

calculated → **HR review** (not the calculator; clearance complete; payout period chosen) → **finance approval** (not the calculator or the HR reviewer) → **final approval** (a fourth person; database checks).

Final approval:
- creates one adjustment per earning and deduction item (`source = settlement`, idempotent key per item);
- debits the leave ledger once and schedules the encashment;
- marks loans for full recovery in the payout period;
- approves the gratuity calculation.

The payout run is calculated and approved through the normal payroll workflow. On approval the settlement becomes `payment_processing`, with the run item and final net pay. When the run's payment is recorded with a reference, the settlement becomes `paid`; it is then closed. A payment failure sets `payment_failed`.

- **Send back** (reject): returns the settlement to draft with the reason.
- **Reopen**: an approved settlement not yet applied by payroll can be reopened. This cancels its adjustments, credits the leave back and clears the loan flags.
- **Cancel**: allowed before approval.
- **After close**: corrections are ordinary payroll adjustments with a reason.

## ESS and documents

`/my-settlement` shows the employee's statement once calculated. Internal notes and info rows are hidden. The statement PDF (`/settlements/{id}/statement`) is available to the employee and to staff. The PDF states that it is not a statutory form.

## Tests

`tests/test_phase3_settlement.py::TestSettlement`:
- the full lifecycle, including notice recovery of 33,066.67, encashment of 10,333.33, gratuity of 1,25,192 from the approved test rule, separation of duties at every step, the exemption, the payroll payout, payment and close, ESS, the PDF and the reports;
- send back, reopen and cancel, including adjustments cancelled and leave credited back;
- access and tenant isolation.
