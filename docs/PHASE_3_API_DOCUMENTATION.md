# Phase 3: API

Base `/api/v1`. All routes are under the payroll feature (`payroll.payroll_processing`); writes need the feature's write entitlement. The tenant always comes from the authenticated host and token; IDs in request bodies are looked up inside that tenant only. Errors use the standard envelope `{"error": {"code", "message", "details"}}`. Router: `backend/app/api/v1/settlement.py`.

## Loans (`/loans`) and salary advances (`/advances`)

Both prefixes expose the same routes over separate types, permissions (`loans:*` / `advances:*`) and records; a loan ID under `/advances` is 404.

| Method & path | Who | Notes |
|---|---|---|
| GET `/types`, POST `/types`, PUT `/types/{id}` | manage | The path sets `kind`; advances are interest-free (422 otherwise) |
| POST `/eligibility` | self / manage | Check-by-check explanation |
| POST `/schedule-preview` | any | Schedule without saving |
| GET `` (`mine`, `queue`, `status`, `employee_id`, paging) | self / approve / read_all | Scoped to own, reporting line or all |
| POST `` | self (own) / manage (on behalf) | Creates a draft |
| GET/PATCH `/{id}` | owner, approvers, read_all | Draft edits only |
| POST `/{id}/submit` | applicant | 422 `not_eligible` with details |
| POST `/{id}/decision` `{action, comment, approved_amount?, installments?}` | stage approver | Never own application; never two stages |
| POST `/{id}/cancel` `{reason}` | applicant / manage | Before disbursement |
| POST/GET `/{id}/documents[/{doc}]` | owner / manage | 5 MB, scanned |
| POST `/{id}/prepare`, `/{id}/disbursement` | disburse | Reference and idempotency key required |
| POST `/{id}/repayments` `{amount, paid_on, reference, close?, reschedule, idempotency_key}` | manage | Prepayment or closure |
| POST `/{id}/restructure` | manage | Not before an approved period |
| POST `/{id}/reversals` `{transaction_id, reason, refund_period_id?}` | manage | Payroll recovery is refunded through an adjustment |

## Arrears (`/payroll/arrears`)

GET list / POST create / POST `/batches` (202) / GET `/batches/{id}` / GET `/{id}` / POST `/{id}/recalculate|validate|submit|decision|include|cancel`. Create returns 409 `nothing_to_recalculate` when no approved payroll covers the dates; include returns 409 `period_locked` for an approved period.

## Exits and clearances

| Route | Notes |
|---|---|
| GET/PATCH `/exits/{record_id}` | Notice, resignation and last working day on the offboarding record; waiver needs a reason |
| POST `/exits/{record_id}/clearances` | Generates the policy's departments (idempotent) |
| GET `/clearances` (`mine`, `record_id`, `status`) | With automatic checks |
| POST `/clearances/{id}/decision` `{action: clear|reject|waive|reopen, comments, checklist}` | Role or manager of the department; never one's own exit |

## Settlements (`/settlements`)

| Route | Notes |
|---|---|
| `/policies` GET, POST, PUT `/{id}`, POST `/{id}/submit`, `/{id}/decision` | Four-eyes |
| POST `/gratuity`, GET `/gratuity?employee_id`, POST `/gratuity/{id}/approve` | Stand-alone estimate |
| GET `/reports/{report}` (`format` csv/xlsx/pdf) | loans, advances, outstanding, recoveries, arrears, pending_settlements, paid_settlements, gratuity, encashments |
| GET `/mine` | ESS: own settlements once calculated |
| GET `` / POST `` | List (paging, `overdue_days`) / create from an exit |
| GET `/{id}`, GET `/{id}/statement` (PDF) | Employee may read their own |
| POST `/{id}/calculate`, `/items`, DELETE `/items/{item}`, POST `/items/{item}/exemption` | Manual items need a reason |
| POST `/{id}/hr-review`, `/finance-approval`, `/approve`, `/reject`, `/reopen`, `/cancel`, `/close` | Different people at each step |

## Leave encashment (`/leave/encashment`)

`/policies` GET/POST, `/policies/{id}/submit|decision`; GET ``, POST `` (annual only), POST `/{id}/approve` `{period_id, exempt_amount?, exemption_reason?}`, POST `/{id}/reverse` `{reason}`.

## Changed existing behaviour

- `POST /payroll/adjustments/{id}/cancel` refuses adjustments created by Phase 3 (409 `managed_adjustment`).
- Payroll calculation adds loan/advance recovery lines (`loan_id`, allocation) after statutory deductions and includes leavers with Phase 3 items; run approval writes the loan ledger and moves settlements to `payment_processing`; payment recording marks settlements, arrears and encashments paid.
