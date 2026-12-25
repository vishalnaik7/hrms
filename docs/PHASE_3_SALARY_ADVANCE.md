# Phase 3: salary advances

Salary advances are a separate product from long-term loans. They do **not** mix with loans:

| | Loans | Advances |
|---|---|---|
| Endpoints | `/api/v1/loans` | `/api/v1/advances` |
| Screens | Loans (`/loans`) | Salary advances (`/advances`) |
| Permissions | `loans:request:self`, `loans:read:all`, `loans:approve`, `loans:disburse`, `loans:manage` | `advances:*` equivalents |
| Types | `loan_types.kind = 'loan'` | `kind = 'advance'`; interest-free (database check and API validation; the path decides the kind, so a body claiming `loan` under `/advances` is still validated as an advance) |
| Numbering | `LN-000001` | `ADV-000001` |
| Cross-access | A loan ID under `/advances` returns 404 and vice versa; a loan type cannot be used to apply for an advance | |

They share one ledger and one payroll deduction path. Payroll therefore has exactly one recovery step, and the two can never deduct the same month twice.

Typical advance configuration:
- `max_installments` 1 to 3;
- `max_salary_multiple` (for example 0.5 × monthly gross);
- `max_open` 1;
- a single "Manager" or "Finance" approval stage;
- `recovery_start` = next month.

Recovery, protected net pay, the shortfall policy, reversal and settlement recovery work as for loans (see `PHASE_3_LOAN_ENGINE.md`).

Whether an advance may legally be recovered from wages, and the limits on total deductions, depend on the applicable wage law. These are configured as the protected-net percentage by the company and are **not verified** by the product (see `PHASE_3_LEGAL_RULE_VALIDATION.md`).
