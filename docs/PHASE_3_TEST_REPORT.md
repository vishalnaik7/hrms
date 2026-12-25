# Phase 3: test report

Date: 7 December 2026. Every result below comes from a run on this date on the developer's machine, with the Docker stack and its Postgres on port 5434.

## Results

| Suite | Command | Result |
|---|---|---|
| Backend, full | `pytest -o addopts="" -q` against `hrms_test` | **1309 passed, 0 failed** (10 min 43 s, 71 warnings) |
| Phase 3 engines | `tests/test_phase3_engines.py` | 18 passed |
| Phase 3 loans and advances API | `tests/test_phase3_loans.py` | 8 passed |
| Phase 3 arrears and settlement API | `tests/test_phase3_settlement.py` | 6 passed |
| Lint and types | `ruff format`, `ruff check`, `mypy app` | Clean (273 files) |
| Frontend unit | `npm test` (vitest) | 36 files, **186 passed** |
| Frontend types and build | `tsc -b`, `npm run build` | Clean |
| E2E Phase 3 | `e2e/settlement.spec.ts` on the rebuilt stack (`E2E_ORIGIN=localhost:8081`) | **2 passed** |
| E2E regression sample | `access`, `navigation`, `statutory` specs | **12 passed** |

The backend total rose from 1277 (Phase 2) to 1309: the 32 new Phase 3 tests, with none removed.

## What the Phase 3 tests cover

- **Engines:** reducing-balance and flat schedules, rounding of the final installment, prepayment and restructure, eligibility checks, the recovery order with a protected net and shortfall policies, arrears differences, gratuity eligibility, part year, waiver, ceiling and fixed-term rules, and encashment caps.
- **Loans and advances:**
  - application, stage approvals and their four-eyes rules, disbursement idempotency, and repayment;
  - recovery in a payroll run with the ledger written on run approval, and no double recovery;
  - reversal, and the protected net pay;
  - tenant isolation and self-service limits.
- **Arrears:** calculation from the locked snapshot, approval by someone other than the calculator, inclusion as adjustments, and cancellation with reversal.
- **Settlement:**
  - exit, clearances, calculation and items;
  - HR review, finance approval and final approval, each by a different person;
  - gratuity unavailable until a rule is approved;
  - encashment ledger debit and credit-back;
  - payment only from a payment record;
  - access and isolation.
- **E2E:** the payroll admin reaches the loan, advance, arrears and Full & Final screens. An employee gets 403 on arrears, settlements, reports and policies, can read their own loans, advances and settlement, and does not see the Full & Final menu.

## Changes to existing tests

- `tests/test_auth.py`: the expected employee permission list now includes `loans:request:self` and `advances:request:self`. This is the only change. No test was removed or skipped.

## Incidents during testing

- The first full backend run used `-x` and stopped on the `test_auth` permission list (1 failed, 1308 passed). The list was updated, and the second, complete run passed.
- The first full vitest run reported "36 failed, no tests" without a test error. An immediate rerun passed 186 of 186. The cause was not found; it looks like a runner start-up flake.
- For E2E the dev stack was rebuilt (`docker compose up -d --build migrate backend worker frontend`). The `migrate` container upgraded the dev DB from 0034 to 0035. Nothing was downgraded.

## Not tested

- The full E2E suite: only the 4 specs above ran.
- Load and concurrency at scale (see the performance report).
- Calculations against verified legal values: none exist yet (see the legal validation document).
