# Phase 2: statutory payroll architecture

Date: **7 December 2026**. This document describes how Indian statutory payroll (EPF/EPS/EDLI, ESI, professional tax, labour welfare fund and income-tax TDS) was added to the existing payroll. It is an extension. There is no new application and no new service, and the existing payroll calculation is unchanged.

Related documents: [audit](PHASE_2_EXISTING_PAYROLL_AUDIT.md), [statutory rules](PHASE_2_STATUTORY_RULES.md), [API](PHASE_2_API_DOCUMENTATION.md), [database](PHASE_2_DATABASE_SCHEMA.md), [tests](PHASE_2_TEST_REPORT.md), [security](PHASE_2_SECURITY_AUDIT.md), [compliance validation](PHASE_2_COMPLIANCE_VALIDATION.md), [close-out](PHASE_2_CLOSEOUT_REPORT.md).

## 1. Principles

1. **Rates are data, never code.** Every rate, ceiling, slab, exemption and limit is stored in a *rule version* (`statutory_rule_sets`). Each version has an effective period, official sources and a list of points not yet confirmed. Python code contains no statutory number.
2. **Nothing is calculated from an unapproved rule.** A version becomes usable only after a second person, who holds `payroll:compliance:approve`, approves it. Missing rules are reported and never guessed. PF, ESI and TDS raise an **error**, which blocks approval. PT and LWF raise a **warning**, which the processor must acknowledge.
3. **Opt-in per company.** `payroll_settings.statutory_mode` defaults to `external`, which keeps the pre-Phase 2 behaviour: statutory amounts are declared as handled outside the product for each period. `calculated` switches on the engine. The mode cannot change while a run is open.
4. **Decimal arithmetic.** All amounts use `Decimal`. Each calculator rounds once, at the point its rule says to.
5. **Employer contributions are separate.** They are stored in `employer_contributions` on the run item and in `statutory_contributions`. They are never added to deductions or net pay.
6. **Locked payroll stays locked.** An approved run cannot be recalculated. A rule version used by approved payroll cannot be retired or ended before the last day it was used. Corrections go through the existing adjustment and reversal flow.

## 2. Components

```
                 ┌──────────────────────────────┐
 salary configs  │ payroll_engine.calculate()   │  unchanged pure function: gross, LOP,
 attendance ───▶ │ (Phase 5)                    │  segments, overtime, adjustments
 leave, OT       └──────────────┬───────────────┘
                                │ PayResult (lines, gross, deductions, net)
                                ▼
 approved rule   ┌──────────────────────────────┐
 versions ─────▶ │ statutory_payroll.apply()    │  wage bases from component tags →
 profiles        │ (Phase 2, calculated mode)   │  PF → ESI → PT → LWF → TDS;
 declarations    └──────────────┬───────────────┘  adds deduction lines, employer lines
 YTD (locked)                   │ Applied(employer, statutory, contributions, snapshot)
                                ▼
                 payroll_run_items (+ employer_contributions, statutory)
                 statutory_contributions (one row per item and kind)
                                │
                ┌───────────────┼──────────────────────┐
                ▼               ▼                      ▼
          payslips        statutory reports      tax projection
          (frozen JSON)   (registers, exports)   (employee estimate)
```

| Layer | Module | Responsibility |
|---|---|---|
| Rule models | `app/statutory/rules.py` | Strict Pydantic models per kind (`PFParams`, `ESIParams`, `PTParams`, `LWFParams`, `IncomeTaxParams`). Unknown fields are refused, and slabs and ranges are validated |
| Calculators | `app/statutory/pf.py`, `esi.py`, `pt.py`, `lwf.py`, `income_tax.py`, `common.py` | Pure functions with no database and no clock. They take approved parameters and return amounts and messages |
| Templates | `app/statutory/templates.py` | The only verified rule data: PF up to 16 Sep 2026, PF from 17 Sep 2026, ESI from 1 Jul 2019, Maharashtra PT. These import as **drafts** |
| Rule service | `app/services/statutory_rules_service.py` | Create, edit (draft or rejected only), submit (needs sources), approve or reject (four eyes, overlap check), end or retire (refused if locked payroll used the rule) |
| Integration | `app/services/statutory_payroll.py` | Loads the approved versions once per run (`RunContext`) and loads profiles, YTD figures, declarations and salary rates once per batch of 200 (`ChunkData`). Applies the calculators per employee and builds the snapshot that goes into `input_hash` |
| Payroll service | `app/services/payroll_service.py` | Sets the run mode, records `calc_version` (`2026.10-1+st26.12-1`), calls `apply()`, stores contributions, adds statutory sections to the approval fingerprint, and writes the statutory summary on payslips |
| Profiles | `app/services/statutory_profile_service.py` | PAN, UAN and ESI number are encrypted. Reads show them masked, and revealing one is audited |
| Declarations | `app/services/people_service.py` (Phase 9, extended) | Regime, rent (landlord PAN encrypted), home loan, previous employer. Review states and approved amounts per line |
| Proofs and projection | `app/services/tax_service.py` | Proof upload through `file_service` (type detection and virus scan), review, and the yearly tax estimate |
| Reports | `app/services/statutory_reports_service.py` | Dashboard, registers, CSV, Excel and PDF preparation exports, Form 16 / 24Q annual data |
| API | `app/api/v1/statutory.py`, `app/api/v1/people.py` | `/payroll/compliance`, `/payroll/statutory`, `/payroll/tax`, and extended `/tax-declarations` |
| UI | `features/statutory/StatutoryPages.tsx`, `features/people/PeoplePages.tsx`, `features/payroll/PayrollPages.tsx` | Statutory dashboard, registers, profiles, compliance rules, proof verification, TDS annual, tax declaration portal with estimate, settings and run-item breakdown |

## 3. Calculation order for one employee and one month

`statutory_payroll.apply()` runs after `payroll_engine.calculate()` has produced the month's lines.

1. **Wage bases.** Each earning line adds to the bases in its component's `statutory_bases` tags (`pf`, `esi`, `pt`, `lwf`, `hra`, `basic_da`) and, if `taxable`, to taxable salary. Adjustments carry their own tags; expense reimbursements are not taxable. Two figures are kept per base: the **earned** amount for the month and the **contractual rate** from the salary configuration, which is used for eligibility tests.
2. **PF.** The period is cut into slices by the approved PF versions, which handles the mid-month ceiling change on 17 Sep 2026. Each slice computes the EE 12%, the EPS share on capped wages (age limit 58), the ER EPF share as ER total minus EPS, EDLI and admin. The slices are summed and then rounded as the rule says. An `auto` member is one whose contractual PF wage is within the ceiling. Otherwise an info message `pf_not_member_above_ceiling` explains why nothing was deducted.
3. **ESI.** Coverage is decided on the wage at the start of the contribution period (Apr–Sep or Oct–Mar). The ceiling is ₹25,000 for persons with a disability. There is a low-wage exemption from the employee share. The rule's rounding is applied.
4. **PT.** The state comes from the profile, then the location's region, then the company default. Slabs can depend on gender. February amounts and an annual cap are supported. No state, or no approved rule, gives a warning.
5. **LWF.** Applies only in the rule's deduction months, with fixed amounts or percentages and caps.
6. **TDS.** Uses the financial year's approved rule only. The rule is never taken from another year. Projected salary = taxable YTD from locked runs in the year + this month + the current rate × the months left after this one. The tax is calculated under the declared or profile regime, otherwise the rule's default. Only **approved** declaration amounts count; employee PF goes to the rule's PF section and PT to PT. Monthly TDS = (annual tax − TDS already deducted − previous employer TDS) ÷ months remaining, and is never negative.
7. Deduction lines (`PF_EE`, `VPF`, `ESI_EE`, `PT`, `LWF_EE`, `TDS`) are added. Deductions, net pay and status are recalculated. Employer lines (`PF_ER_EPF`, `PF_ER_EPS`, `PF_EDLI`, `PF_ADMIN`, `ESI_ER`, `LWF_ER`) are kept separately.

The PF administrative charge minimum (₹500, or ₹75 with no contributing member) is per establishment and month. It is shown in the period summary, not split across employees.

## 4. Run lifecycle and controls

The statuses are unchanged (see the audit §9 for how they map to the prompt's stages).

| Control | Mechanism |
|---|---|
| Inputs changed after calculation | `inputs_fingerprint` has 7 extra SQL hash sections in calculated mode: rule versions, statutory profiles, employee statutory details (DOB, gender, location), locations, component tags, declarations with their lines, and earlier statutory payroll in the FY. If the settings mode differs from the run's mode, that is reported too. Approval is refused with `inputs_changed` |
| Separation of duties | Existing: the processor cannot approve. New: the rule author or submitter cannot approve the rule, and a reviewer cannot decide their own declaration or proof |
| Approval without the external declaration | In calculated mode, the period's "handled externally" declaration is not required. Errors still block approval, and warnings must be acknowledged by submitting |
| Reproducibility | The item snapshot records the rule version ids and versions, tags, YTD, declaration snapshot and `STATUTORY_VERSION`. `input_hash` covers it |
| Locking | Approved runs cannot be recalculated. `used_after()` blocks ending or retiring a rule that locked payroll used after the cut date |

## 5. Scale

- Rule versions are loaded once per run. Profiles, YTD (one grouped query), declarations, salary configurations and adjustment tags are loaded once per batch of 200 employees. Nothing loads all employees or all payroll records at once.
- Report exports stream rows with `yield_per(1000)`. The on-screen registers are paged.
- Measured: 2,000 employees in calculated mode took **18.0 s (≈111 employees/s)**, through the worker in 200-employee batches, on the local test database (see the test report). This is a sanity check, not a capacity claim.
- No microservice was introduced. Statutory work runs inside the existing payroll worker.

## 6. Known limitations

See the [close-out report](PHASE_2_CLOSEOUT_REPORT.md) §2–3. The important ones:
- **Opening balances.** There is no import of YTD taxable salary and TDS for a company that goes live in the middle of a year.
- **Filing.** The official ECR, ESI, 24Q and Form 16 file formats were not validated, and there is no portal integration.
- **Rules not shipped.** No income-tax, LWF or non-Maharashtra PT rule is shipped.
