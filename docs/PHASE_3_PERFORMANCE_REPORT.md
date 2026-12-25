# Phase 3: performance report

Date: 7 December 2026. Machine: the developer's Windows laptop, Python 3 virtualenv, single process.

**No load test was run. Nothing here supports a 5,00,000-employee capacity claim, and none is made.**

## Measured: pure calculators

Script: `bench.py` in the session scratchpad. It is not part of the repository; rerun it by copying the loops below.

| Operation | Count | Time | Rate |
|---|---|---|---|
| 24-month reducing-balance schedule | 20,000 | 0.82 s | ≈ 24,300 per second |
| Recovery decision (3 dues, partial policy) | 1,00,000 | 0.38 s | ≈ 2,64,900 per second |
| Gratuity calculation | 1,00,000 | 0.49 s | ≈ 2,04,900 per second |

All use `Decimal`. At these rates the calculators add well under a second per 1,00,000 employees to a payroll run; database access dominates.

## Design for volume (not measured end to end)

- **Payroll recovery:** `settlement_payroll.load_chunk` loads the disbursed loans, due installments and exit dates of a whole payroll chunk (the existing batch size) in a few set-based queries. There are no per-employee queries in the calculation path. The recovery result is part of the run's input hash and fingerprint (`_FINGERPRINTS["loans"]`), so changes after calculation are detected.
- **Run approval:** ledger entries are inserted per recovered loan inside the approval transaction; each `db.get(... with_for_update)` is one row lookup. For very large runs this is O(recovered loans) round trips and is a candidate for batching.
- **Arrears batches:** worker-processed, up to 200 employees per pass, committing per employee, so the work is resumable and does not hold long transactions. Each employee's recalculation reads its locked run items and, with attendance, rebuilds inputs per month.
- **Reports:** settlement reports are built in memory (the screen shows the first 1,000 rows; exports up to 50,000). Larger tenants need streaming exports; this is a known limit.
- **Indexes:** status and employee indexes on every new table; partial unique indexes for idempotency.

## Not done

- No load test of a payroll run with loans at scale.
- No concurrency test of simultaneous disbursement or approval beyond the unique-index idempotency tests.
- No report-export timing at 50,000 rows.
- No frontend performance profiling.

These are required before any capacity statement.
