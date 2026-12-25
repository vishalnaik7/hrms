# Phase 3: arrears engine

Code: `backend/app/services/arrears_service.py`; worker hook in `app/scripts/worker.py`.

## Principle

Approved payroll is never recalculated in place. The existing `create_salary` still refuses a configuration that starts inside an approved period (409 `period_locked`). An arrear compares, for each approved month, what payroll paid with what it should have paid. The difference is paid in a later open period.

## Calculation

For each locked period overlapping [effective_from, effective_until or last approved day]:

1. Rebuild the exact `PayInputs` from the run item's `input_snapshot` (`inputs_from_snapshot`).
2. With a revised structure, split the salary segments at the window's edges and apply the revised component lines to the days inside the window. Components not listed keep the amounts payroll used.
3. With `include_attendance`, take today's day weights, unpaid days and overtime for that month from `build_inputs`, which picks up corrected attendance and leave.
4. Run the same Decimal engine (`calculate`) on the original and revised inputs. Earlier adjustments are excluded on both sides. Store one line per month and component: paid, revised, difference, explanation, wage tags, taxable flag.

Messages:
- months not in that payroll (`not_in_period`);
- statutory recalculation note (`statutory_in_payment_month`);
- a lower revised salary (`overpaid`, warning: recovering it needs agreement).

## Lifecycle and controls

calculated → validated → pending_approval → approved → included_in_payroll → paid. An arrear can also be rejected or cancelled, and reversed while it is included but not yet paid.

- The approver cannot be the calculator or the validator. This is enforced by the service and by a database check. The employee cannot approve their own arrears.
- **Include** creates one adjustment per component and direction (`source = arrears`, `source_key = arrears:{id}:{code}:{kind}`). It is idempotent and only allowed in an open period.
  - A negative earning becomes a deduction; a negative deduction becomes a refund.
  - Earnings carry their component's Phase 2 wage tags, so PF/ESI/PT/TDS are calculated by Phase 2 in the month paid.
- Phase 3 adjustments cannot be cancelled from the adjustments screen (`managed_adjustment`), only through the arrear.
- **Going forward:** when requested, approval creates a new salary configuration from the day after the last approved period. It merges the current lines with the revisions through the existing `create_salary`. A failure is reported as a warning; approval is not undone.
- **Paid:** set when the payout run's payment is recorded.

## Batches

`POST /payroll/arrears/batches` queues a job; the worker calculates up to 200 employees per pass, committing per employee. The job:
- resumes after a crash;
- skips employees already done (idempotent);
- records failures per employee;
- stops if the requesting user has since lost the permission.

## Open compliance question

Statutory deductions on arrears are calculated in the payment month by Phase 2, using that month's rules and ceilings. Whether PF/ESI should instead follow the ceilings of the months the arrears relate to (and the ESI contribution-period rules) has **not been verified**. It is listed in `PHASE_3_LEGAL_RULE_VALIDATION.md`.

## Tests

In `tests/test_phase3_settlement.py::TestArrears`:
- nothing to recalculate without approved payroll;
- the backdated salary is refused;
- the arrear lines are BASIC +9,000 and HRA +3,600;
- the approved item is unchanged;
- validate/submit order and four-eyes approval;
- going-forward configuration;
- include refused for a locked period, and not repeated;
- wage tags carried;
- managed adjustment refused;
- the April run pays 56,000 + 12,600;
- the arrear is marked paid when payment is recorded;
- cancellation;
- access and tenant isolation.
