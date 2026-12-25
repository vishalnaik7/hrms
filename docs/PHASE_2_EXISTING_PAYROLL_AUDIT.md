# Phase 2, Stage 1: audit of the existing payroll

Audited on **7 December 2026**. This audit was taken from the source code, not from earlier documents. Database head: **0033**.

## 1. Architecture

| Layer | File | What it does |
|---|---|---|
| Calculation | `app/services/payroll_engine.py` (`calculate`, `CALC_VERSION = "2026.10-1"`) | A pure function with no database and no clock. All arithmetic is `Decimal`. Each line is rounded once, to the currency's minor unit, using the company's rounding mode (`half_up` or `half_even`). Salary changes and joining/exit dates split the period into segments. Day weights come from the proration basis (calendar, working or fixed days). Unpaid leave and absences reduce prorated components. Overtime is paid at basic ÷ standard hours × multiplier. Adjustments are added as earnings or deductions. A negative net pay is an error. |
| Inputs | `payroll_service.build_inputs` | Collects joining and exit dates, the salary configurations in force, unpaid leave, absences from daily attendance, approved overtime, pending adjustments, and warnings for pending leave, overtime and corrections. Inputs are serialised (`snapshot`) and hashed (`input_hash`). |
| Run lifecycle | `payroll_service` | `draft → processing → needs_review / pending_approval → approved → payment_processing → paid`. There are also `failed` and `cancelled`. Only one live run is allowed per period (partial unique index). Batches of 200 are committed one at a time under an advisory lock, and the worker resumes large runs (`process_pending_runs`). |
| Approval | `approve`, `_approve_stage` | Requires `payroll:approve`. The approver must not be the person who calculated or submitted the run. Optional sequential approval stages by role. Approval is refused if the run has errors. A per-section input fingerprint (`inputs_fingerprint`, 11 SQL hash sections) must be unchanged since calculation. Optimistic version column. |
| Locking and corrections | `LOCKED` statuses, `PayrollAdjustment` | Approved runs are never edited. Corrections and reversals are adjustments carried into a later period. |
| Payslips | `_issue_payslips`, `payslip_pdf.py` | A frozen JSON copy of the figures is issued on approval, with a PDF. Each payslip carries `STATUTORY_NOTE`. |
| Payments | `record_payment` | Payment outcomes are recorded manually. The product moves no money. |
| API | `app/api/v1/payroll.py` (`/payroll/...`, `/payslips/...`) | settings, components, salaries, periods, runs (create, calculate, submit, approve, cancel), items, history, payments, CSV export, adjustments, payslips |
| UI | `features/payroll/PayrollPages.tsx` (856 lines), `PayslipPages.tsx` | Settings, components, salaries, periods, runs with item detail, adjustments, payslips |
| Tests | `tests/test_payroll.py` and payroll checks in 15 other test files | Engine cases, workflow, separation of duties, fingerprint, locking, payslip PDF, tenant isolation |

## 2. Database tables (0001–0033)

- `payroll_settings`: currency, rounding, proration, overtime, approval stages
- `pay_components`: earning or deduction, fixed or % of basic or % of gross, `prorated`, `is_basic`, `is_statutory`, `taxable`
- `salary_configurations` and `salary_component_lines`: effective-dated, never edited once used by an approved run
- `payroll_periods`: includes `statutory_external` and the fields recording who declared it, when and why
- `payroll_runs`, `payroll_run_items`, `payroll_run_approvals`
- `payroll_adjustments` (manual, correction, reversal, expense), `payroll_payments`, `payslips`
- `tax_declaration_items`, `tax_declaration_windows`, `tax_declarations`, `tax_declaration_lines` (Phase 9, `app/models/people.py`): company-defined declaration items, a declaration window per financial year, and one declaration per employee and year (draft → submitted → approved / rejected). No tax is calculated from them and there is no proof upload. **Correction (added after this audit was first written):** the first version of this audit missed these tables. Phase 2 extends them instead of creating new declaration tables.

Every table has `tenant_id` and row-level security.

## 3. How statutory deductions are handled today

They are **deliberately blocked**.

- A component flagged `is_statutory` makes the employee's item an error (`statutory_unsupported`).
- No run can be approved unless the pay period carries an audited declaration that statutory deductions are calculated and filed outside ConnectHiveCRM (`statutory_mode = "external"`).
- The feature `payroll.tax_management` exists in the plan catalogue but is marked not implemented.
- There is no PAN, UAN or ESI number anywhere. The `Employee` record has `date_of_birth`, `gender`, `employment_type` and `location_id`. `Location.region` holds the state as free text.

## 4. What can be reused

| Need | Reuse |
|---|---|
| Gross, LOP proration, segments, overtime, adjustments | `payroll_engine.calculate`, unchanged. Statutory calculation runs **after** it, using the per-component amounts it produces |
| Batching, resuming, locks, separation of duties, fingerprints | `process_run`, `approve`, `inputs_fingerprint`. The statutory inputs are added as new fingerprint sections |
| Corrections, arrears, reversals | `PayrollAdjustment` (correction and reversal sources) |
| Encryption of identifiers | `app/core/secrets.encrypt/decrypt` (Fernet; production refuses the development key) |
| Proof documents | `file_service.store`: type detection, ClamAV scan, MinIO; files are served only once clean |
| Audit and approval history | `audit_service`, `approval_service` |
| RBAC catalogue changes | `app.db.rbac_sync.sync_catalogue` with a frozen catalogue in the migration, as in 0032 |
| Excel and PDF exports | `report_exports.py` (openpyxl), `payslip_pdf.py` (reportlab) |

## 5. What is missing for Indian statutory payroll

- Employee statutory profile: PAN, UAN, ESI number, PF and ESI applicability, state, tax regime
- Versioned, effective-dated rule configuration with source references and approval
- Calculation engines for EPF, EPS, EDLI and admin charges, ESI, PT, LWF and TDS
- Separate employer contributions, kept apart from take-home pay
- Tax-relevant declaration data (section, regime, rent, home loan, previous employer), investment proofs and a proof-aware review (the Phase 9 declarations hold only amounts per item)
- Statutory reports and preparation data for ECR, Form 16 and Form 24Q

## 6. Official sources checked (7 December 2026)

| Source | Result |
|---|---|
| Gazette S.O. 5109(E), 17 Sep 2026 (Code on Social Security, 2020, s.2(89)) | **Read.** The wage ceiling for Chapter III is **₹25,000 per month** from the date of publication, 17 Sep 2026. It supersedes S.O. 2702(E) of 29 May 2026 |
| EPFO FAQ "Revision of EPFO Statutory Wage Ceiling" (epfo.gov.in) | **Read.** EE 12%; ER 12% split EPS 8.33% / EPF 3.67%; EDLI 0.5%; admin 0.5% with a minimum of ₹500 per month (₹75 with no contributing member); September 2026 split 1–16 / 17–30 with worked examples; EPS for wages within the ceiling only. These examples become test vectors |
| esic.gov.in (contribution, coverage, wages) | **Read.** EE 0.75%, ER 3.25% (w.e.f. 01.07.2019); ceiling ₹21,000 (₹25,000 for persons with disability); contribution periods Apr–Sep and Oct–Mar; employees with a daily average wage up to ₹176 are exempt from the employee share. **Not confirmed:** rounding, and whether coverage continues for a whole contribution period |
| mahagst.gov.in PT rate schedule (as on 31.03.2025) | **Read.** Maharashtra from 1/4/2023: men ≤ ₹7,500 nil, ≤ ₹10,000 ₹175, above ₹10,000 ₹200 per month (₹300 in February); women ≤ ₹25,000 nil, above ₹25,000 ₹200 (₹300 in February) |
| incometax.gov.in, incometaxindia.gov.in, indiabudget.gov.in, egazette.gov.in, pib.gov.in | **Not reachable** (DNS failure, 403 or TLS error). No income-tax slab, rebate, surcharge or deduction limit was confirmed for FY 2025-26 or tax year 2026-27 |
| Karnataka, Telangana, Gujarat, Tamil Nadu, West Bengal and Delhi PT; all LWF | **Not reachable or not found.** Nothing confirmed |

**Consequence.** The legal framework changed in 2026. The Code on Social Security, 2020 and the EPF Scheme 2026 now apply, as does the Income-tax Act, 2025 from 1 April 2026. Hard-coding rates would already be wrong: the PF ceiling changed in the middle of September 2026. So every rate is data, in effective-dated rule versions with sources, and **nothing calculates until a second person approves the rule version**. Rule versions built from the confirmed sources are shipped as *templates awaiting approval*. Income tax, LWF and PT for the other states ship with **no values**: the engine is complete, but these rules are awaiting compliance input.

## 7. Proposed changes (migration 0034)

1. `statutory_rule_sets`: tenant, kind (`pf` / `esi` / `pt` / `lwf` / `income_tax`), jurisdiction (`IN` or a state code), effective from and until, financial year, parameters (JSON validated per kind), sources, and status (`draft → awaiting_approval → approved → retired`). Approval needs a different person holding the new `payroll:compliance:approve` permission.
2. `employee_statutory_profiles`: one per employee. PAN, UAN and ESI number are **encrypted**, and only the last 4 characters are kept for masked display. Also PF status, EPS, higher-wage and VPF settings, ESI status and disability, state, PT and LWF applicability, tax regime and metro.
3. `pay_components.statutory_bases` (array): which wage bases a component counts towards (`pf`, `esi`, `pt`, `lwf`, `hra`, `basic_da`).
4. `payroll_settings`: `statutory_mode` (`external` stays the default, so existing behaviour is unchanged), employer TAN, PF establishment code, ESI employer code.
5. `payroll_run_items`: `employer_contributions` and `statutory` (JSON breakdown).
6. `statutory_contributions`: one row per item and kind, for reports and challan data.
7. `tax_proofs` (new). The Phase 9 declaration tables are **extended**, not duplicated: `tax_declaration_items.section` and `proof_required`; `tax_declarations.regime`, `rent`, `home_loan` and `previous_employer`, plus two new statuses (`under_review`, `resubmission_required`); `tax_declaration_lines.approved_amount`. (The first version of this plan proposed new `tax_declarations` and `tax_proof_categories` tables; that would have duplicated Phase 9.)

## 8. Implementation plan

The work follows the prompt's stages:
1. Rule engine and rule storage
2. Pure calculators (`app/statutory/`: `pf.py`, `esi.py`, `pt.py`, `lwf.py`, `income_tax.py`), tested against the official examples
3. Declarations and proofs
4. Hooking the calculators into `process_run` after `calculate()`
5. Fingerprints, approval and payslips
6. Reports and export preparation
7. UI
8. Security tests and regression

## 9. Risks and backward compatibility

- **Existing companies.** `statutory_mode` defaults to `external`, so every existing run, test and payslip behaves exactly as before. Statutory calculation is opt-in per company.
- **Run statuses.** They are not renamed, so the API contract is kept. The requested stages map onto the existing ones: Calculated = `needs_review`, Validated = `pending_approval`, Processing = `payment_processing`, Closed = period `closed`.
- **Run hashes.** A run in calculated mode records `calc_version` = `CALC_VERSION` + `+st` + `STATUTORY_VERSION` (e.g. `2026.10-1+st26.12-1`), because its inputs include statutory data. External-mode runs keep `CALC_VERSION` unchanged. Old run hashes are still valid for the version they record.
- **Legal risk.** The calculations are only as good as the approved rule versions. Production use needs a qualified compliance specialist to approve them.
- **Filing formats.** ECR, Form 16 and Form 24Q outputs are *preparation data*. Their official schemas could not be validated, so they are not filing files.
