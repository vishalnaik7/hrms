# Phase 3: closeout report

Date: 7 December 2026.

**Status: ENGINEERING COMPLETE, NOT RELEASED. Phase 3 is not complete for production and is not statutorily compliant.** No legal value used by Phase 3 has been verified from an official source (see `PHASE_3_LEGAL_RULE_VALIDATION.md`). Sign-off needs a compliance approver and the open items below.

## Scope delivered

The work extends the existing application. There is no new application and no second payroll engine.

| Stage | Content | Status | Evidence |
|---|---|---|---|
| 0 | Architecture audit | Done | `PHASE_3_EXISTING_ARCHITECTURE_AUDIT.md` |
| 1 | Migration 0035 (15 tables, RLS) and models | Done | `PHASE_3_DATABASE_DESIGN.md`; migration round trip on the scratch test DB; dev DB only upgraded |
| 2–3 | Loan types, eligibility, application, stage approvals, disbursement, reducing-balance and flat schedules, prepayment, restructure, closure, reversal | Done | `PHASE_3_LOAN_ENGINE.md`; `test_phase3_engines.py`, `test_phase3_loans.py` |
| 4 | Salary advances: same ledger, separate kind and flow; payroll recovery step after statutory deductions, with a protected net pay | Done | `PHASE_3_SALARY_ADVANCE.md` |
| 5 | Arrears engine: recalculation from the locked run snapshot, difference per component, payment as payroll adjustments, worker-run batches | Done | `PHASE_3_ARREARS_ENGINE.md`; `TestArrears` |
| 6 | Exit details, notice, clearances with automatic checks (assets, loans, expense claims) | Done | `PHASE_3_FNF_SETTLEMENT.md` |
| 7 | Gratuity rule kind and calculator | Done in code; **rule PENDING VALIDATION** | `PHASE_3_GRATUITY_AND_LEAVE_ENCASHMENT.md` |
| 8 | Leave encashment policies and ledger debit and credit back | Done | Same |
| 9 | Full & Final engine: items, HR review, finance approval, final approval (four-eyes at each step), statement PDF | Done | `PHASE_3_FNF_SETTLEMENT.md`; `TestSettlement` |
| 10 | Payroll hooks: recovery in the run, ledger on run approval, adjustments, paid status only from payment records | Done | Loans and settlement tests |
| 11 | Frontend: loans, advances, arrears, Full & Final (settlements, clearances, policies, reports), my settlement | Done | `settlement.test.tsx`; E2E `settlement.spec.ts` |
| 12 | Notifications and 9 reports | Done | `settlement_reports.py` |
| 13–14 | Tests, performance, documents | Done, with gaps below | `PHASE_3_TEST_REPORT.md`, `PHASE_3_PERFORMANCE_REPORT.md`, `PHASE_3_SECURITY_AUDIT.md` |

All 13 documents required by the Phase 3 prompt are in `docs/` with the `PHASE_3_` prefix.

## Rules kept

- Old migrations were not changed; 0035 is new. The dev DB was only upgraded, never downgraded.
- Every amount uses `Decimal`.
- Phase 2 statutory logic is reused, not copied. Recovery runs after it.
- Approved payroll is never edited. Corrections go through new adjustments and reversals.
- Every financial operation is idempotent: keys, unique indexes, and one recovery per loan per run.
- Nothing becomes paid without a payment record carrying a reference.
- Advances and loans are separate kinds with separate permissions and screens.
- Nothing is deducted from a settlement without a reason. Asset recovery is off unless an approved policy allows it.
- The tenant always comes from the authenticated session, never from the request body.
- No existing feature or test was removed. One test expectation was extended for the two new employee permissions (`test_auth.py`).

## Not done or not verified (blocks production)

1. **Legal rules.** Gratuity parameters, tax exemptions (s.10(10), 10(10AA)), the loan perquisite (s.17(2)), PF/ESI on arrears, encashment and notice pay, wage-deduction limits, and F&F timelines are all unverified. The official sources returned HTTP 403 or DNS errors. Gratuity stays "unavailable" until a compliance approver corrects and approves the rule.
2. **Final-month TDS** needs review by a tax adviser.
3. **Capacity.** No load test was run. No claim of 5,00,000 employees is made.
4. **Security.** No external penetration test or dependency scan. Settlement report exports are not audited per export. `/settlements/mine` returns information rows that only the UI hides.
5. **Concurrency.** Simultaneous disbursement and approval are tested only through unique-index idempotency.
6. **Reports.** They are built in memory; streaming exports are needed for large tenants.

## Next steps

1. A compliance approver works through `PHASE_3_LEGAL_RULE_VALIDATION.md`, steps 1 to 5.
2. Run a load test of a payroll run with loans and recoveries at target volume.
3. Fix security open items 3 and 4.
4. Deploy only after approval.
