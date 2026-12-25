# Phase 2: statutory rules

Date: **7 December 2026**. This document lists every statutory value the product knows, where each value came from, what is still unconfirmed, and how a company adds the rules the product does not ship.

> **Status: AWAITING COMPLIANCE APPROVAL.** No rule in this document has been reviewed by a qualified Indian payroll compliance specialist. The templates below were built only from official pages read on 7 December 2026. They import as **drafts**, and payroll uses none of them until a person holding `payroll:compliance:approve` approves them in the company. The product must not be described as production-compliant until a specialist has reviewed these rules.

## 1. How rules work

- A **rule version** has a kind (`pf`, `esi`, `pt`, `lwf`, `income_tax`), a jurisdiction (`IN`, or a state code for PT and LWF), an effective period, parameters, official sources and a list of unconfirmed points.
- **Income tax** versions belong to one financial year, for example `2026-27`, and cover exactly 1 April to 31 March. A year's rule is never reused for another year. If there is no approved rule for the year, TDS is an **error** in payroll (`tax_rule_missing`).
- **Status flow**: `draft → awaiting_approval → approved` or `rejected`. An approved version can be **ended** on a date so that a successor can follow, or **retired**. Neither is allowed if approved payroll used the version after that date.
- **Four eyes**: the creator and the submitter cannot approve. Submitting requires at least one source with an `https` URL. Approving fails if another approved version of the same kind and jurisdiction overlaps.
- **Validation**: parameters are checked by strict models in `app/statutory/rules.py`. Unknown fields are refused. Percentages must be 0–100, slabs must be ordered and only the last may be open-ended, and the default regime must exist.

## 2. Shipped templates (verified sources, awaiting approval)

### 2.1 EPF / EPS / EDLI: wage ceiling ₹15,000 (`pf-2014-09-01`, 1 Sep 2014 – 16 Sep 2026)

| Parameter | Value | Source |
|---|---|---|
| Employee rate | 12 % | EPFO FAQ, revision of the statutory wage ceiling |
| Employer rate | 12 % (EPS 8.33 %, EPF = remainder) | same |
| EDLI | 0.5 % | same |
| Admin charges | 0.5 %, minimum ₹500 per month (₹75 with no contributing member) | same |
| Wage ceiling | ₹15,000 | same (pre-revision ceiling) |
| EPS age limit | 58 | epfo.gov.in, pension scheme page |
| Rounding | nearest rupee | **Unconfirmed**: read only in a summary of EPF Scheme para 29(5) |

Not modelled: the reduced 10 % rate for notified establishments. Such establishments must change the rates before approval.

### 2.2 EPF / EPS / EDLI: wage ceiling ₹25,000 (`pf-2026-09-17`, from 17 Sep 2026)

The values are as in 2.1, but the ceiling is **₹25,000** under Gazette S.O. 5109(E) of 17 Sep 2026 (Code on Social Security, 2020, Chapter III, from the date of publication). For September 2026, the engine splits the month 1–16 / 17–30 across the two versions. This reproduces the EPFO FAQ worked examples, which are used as test vectors (see the compliance validation document). Unconfirmed: whole-rupee rounding. The FAQ's September illustration shows paise.

### 2.3 ESI (`esi-2019-07-01`, from 1 Jul 2019)

| Parameter | Value | Source |
|---|---|---|
| Employee / employer | 0.75 % / 3.25 % | esic.gov.in/contribution |
| Wage ceiling | ₹21,000 (₹25,000 for persons with disability) | esic.gov.in/coverage |
| Contribution periods | 1 Apr – 30 Sep, 1 Oct – 31 Mar | esic.gov.in/contribution |
| Employee-share exemption | daily average wage up to ₹176 | same |
| Overtime | counted as wages | esic.gov.in/wages |
| Rounding | up to the next rupee | **Unconfirmed** |

Also unconfirmed:
- whether coverage continues for the whole contribution period after wages exceed the ceiling (the engine decides coverage on the rate at the start of the period);
- whether the Code on Social Security, 2020 changed the ESI ceiling.

### 2.4 Maharashtra professional tax (`pt-mh-2023-04-01`, from 1 Apr 2023)

| Monthly salary | Men | Women |
|---|---|---|
| up to ₹7,500 | nil | nil |
| ₹7,501 – ₹10,000 | ₹175 | nil |
| ₹10,001 – ₹25,000 | ₹200 (₹300 in February) | nil |
| above ₹25,000 | ₹200 (₹300 in February) | ₹200 (₹300 in February) |

Annual cap ₹2,500 (year from April). Source: mahagst.gov.in PT rate schedule, Schedule I entry 1, "1/4/2023 onwards".

Unconfirmed:
- amendments after 31 Mar 2025;
- treatment of employees recorded as other than male or female. The engine reports `pt_gender_needed` rather than guessing.

## 3. Not shipped: awaiting compliance input

| Rule | Why not shipped | What the product does without it |
|---|---|---|
| **Income tax, every financial year** (including FY 2025-26 under the Income-tax Act, 1961 and tax year 2026-27 under the Income-tax Act, 2025) | incometax.gov.in, incometaxindia.gov.in, indiabudget.gov.in and egazette.gov.in could not be reached from the build environment. No slab, rebate, surcharge, cess or deduction limit was confirmed | TDS is an **error** in calculated payroll, so the run cannot be approved. The employee estimate says no approved rule exists |
| **PT for states other than Maharashtra** | Official schedules not reached or not found | **Warning** `pt_rule_missing`. No PT is deducted, and the processor must acknowledge the warning |
| **LWF, every state** | No official LWF schedule reached | **Warning** `lwf_rule_missing` in months where LWF may be due. No LWF is deducted |

The calculators for all of these are implemented and tested with **clearly labelled test fixtures** (round numbers, not any year's law). Only the data is missing.

## 4. Entering a rule that is not shipped

1. In **Statutory compliance → Compliance rules**, a user with `payroll:compliance:manage` chooses *New rule version*. The user enters the kind, jurisdiction, effective dates (or the financial year for income tax) and the parameters as JSON.
2. The user adds the official source URL and lists anything not confirmed.
3. The user submits the rule. A different user with `payroll:compliance:approve` reviews the parameters against the source and approves or rejects it, with a reason.

Parameter shapes (all amounts are strings or numbers in rupees, all rates in per cent):

| Kind | Fields |
|---|---|
| `pf` | `employee_rate`, `employer_rate`, `eps_rate`, `edli_rate`, `admin_rate`, `admin_minimum`, `admin_minimum_no_members`, `wage_ceiling`, `eps_age_limit`, `edli_on_ceiling_only`, `rounding` (`rupee`/`paise`) |
| `esi` | `employee_rate`, `employer_rate`, `wage_ceiling`, `wage_ceiling_disability`, `exempt_daily_wage`, `contribution_period_start_months`, `rounding` (`up`/`nearest`/`paise`), `include_overtime` |
| `pt` | `deduction_months`, `slabs` [`above`, `up_to`, `amount`, `gender` (`any`/`male`/`female`), `month_amounts`], `annual_cap`, `year_start_month` |
| `lwf` | `deduction_months`, fixed `employee_amount`/`employer_amount` or `employee_percent`/`employer_percent` with caps, optional wage range |
| `income_tax` | `legal_framework`, `regimes` {`old`/`new`: `slabs`, `age_slabs`, `standard_deduction`, `rebate_max_income`, `rebate_max_amount`, `rebate_marginal_relief`, `surcharge`, `surcharge_marginal_relief`, `cess_rate`, `allowed_sections`}, `default_regime`, `section_limits`, `hra`, `home_loan_interest_limit`, `employee_pf_section`, `round_income_to`, `round_tax_to` |

Declaration items carry a `section` code that must match a key the year's rule uses (for example `80C` in `section_limits` and `allowed_sections`). `HRA`, `PT` and `HOME_LOAN` are built-in section names for the old-regime exemptions and deductions.

## 5. Official sources checked

| Source | Result |
|---|---|
| Gazette S.O. 5109(E), 17 Sep 2026 (EPFO circular copy) | Read |
| EPFO FAQ, revision of the statutory wage ceiling (Sep 2026) | Read |
| epfo.gov.in pension scheme | Read |
| esic.gov.in contribution, coverage, wages | Read |
| mahagst.gov.in PT rate schedule | Read |
| incometax.gov.in, incometaxindia.gov.in, indiabudget.gov.in, egazette.gov.in, pib.gov.in | Not reachable |
| Other states' PT; all LWF | Not reachable or not found |

No blog or secondary website was used as a source for any value.
