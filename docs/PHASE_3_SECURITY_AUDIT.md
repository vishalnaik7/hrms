# Phase 3: security audit

Date: 7 December 2026. This is a review of the Phase 3 code. Each control is backed by the tests named, and the open items are listed. It is not an external penetration test.

## Tenant isolation

| Control | Evidence |
|---|---|
| RLS policy `rls_tenant` enabled on all 15 new tables (migration 0035) | Migration round trip; the existing RLS test suite runs in the full suite |
| Tenant from the authenticated context only; every lookup filters `tenant_id` | Other-tenant reads and writes return 404 in `test_phase3_loans::test_access_and_isolation`, `test_phase3_settlement::TestArrears::test_cancel_before_payroll_and_access` and `TestSettlement::test_access_and_isolation` |
| IDs in bodies (employee, type, period, record) looked up inside the tenant | Same tests, plus a self-service applicant naming another employee → 403 |

## Authorisation and separation of duties

| Rule | Enforced by |
|---|---|
| 22 new permissions; role grants in `app/core/permissions.py` | Service checks (`settlement_common.need`) and router feature gates |
| No self-approval of loans, advances or arrears; no clearing one's own exit; no preparing one's own settlement | Service checks; tests |
| One person cannot approve two loan stages | `_decided_users` |
| Arrears: approver ≠ calculator ≠ validator | Service + DB check `four_eyes` |
| Settlement: calculator ≠ HR reviewer ≠ finance ≠ final approver | Service + DB checks `hr_four_eyes`, `final_four_eyes`; test asserts finance cannot give final approval |
| Policies (settlement, encashment) and gratuity rules: author ≠ approver | Service + DB checks |
| Disburser ≠ applicant | Service |
| Employees see only their own loans and settlements (draft settlements hidden) | Tests |
| Background arrears batch re-checks the requester's current permission | `acting_context` |

## Financial integrity

| Risk | Control |
|---|---|
| Double disbursement / repayment | Required idempotency key (≥ 8 characters), unique index |
| Double payroll recovery | Unique (loan, run) index + idempotency key `run:{run}:{loan}`; ledger written only on run approval |
| Double reversal | Unique `reverses_id` |
| Double encashment of the same balance | Unique live exit encashment per type, annual per year; ledger period-key index |
| Duplicate payroll adjustments | Unique live `source_key` |
| Phase 3 adjustment cancelled behind its source's back | `managed_adjustment` refusal |
| Paid status without payment | Settlement/arrear/encashment become paid only from `record_payment` with a reference; disbursement needs a reference |
| Silent change of approved payroll | No updates to locked run items; arrears and reversals use new adjustments |
| Arbitrary deductions from settlements | Manual items need a reason; asset recovery off unless the policy allows it; clearance proposals are not deducted otherwise |
| Concurrent edits | Row locks (`with_for_update`), version columns, optional `version` check on settlement steps |

## Data protection

- Documents use the existing scanned `stored_files` (5 MB, content-checked); downloads are audited.
- Audit entries for every state change. Amounts are not put in audit metadata for salary configurations (existing rule); settlement events record amounts as strings in approval history.
- Exit comments are excluded from the audit "before" snapshot.

## Open items

1. No external penetration test or dependency scan was run for Phase 3.
2. The settlement statement PDF is generated on demand and not watermarked.
3. Report exports are not row-limited per role beyond the permission check (they contain salary data); consider an audit entry per export (currently not written for settlement reports).
4. The `/settlements/mine` endpoint returns full item detail; the UI hides info rows, but the API does not.
