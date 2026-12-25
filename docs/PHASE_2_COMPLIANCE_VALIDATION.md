# Phase 2: compliance validation

Date: **7 December 2026**.

> **This is an engineering validation, not a compliance sign-off.** It shows that each calculator reproduces the official worked examples that could be obtained, and follows the rule data it is given. It does **not** certify the rule data. Before production use, a **qualified Indian payroll compliance specialist** must:
> 1. review and approve each rule version in the company;
> 2. enter and approve the rules the product does not ship (income tax for every year, LWF, and PT outside Maharashtra);
> 3. check the open points listed in §4.
>
> Until then, the status of the statutory configuration is **Awaiting Compliance Approval**.

## 1. Method

- The calculators (`app/statutory/*`) are pure functions, so each one is tested directly against known inputs and outputs (`tests/test_statutory_engines.py`, 57 tests).
- Where an **official worked example** exists, it is the test vector, and the expected numbers are copied from the source.
- Where no official example could be obtained, the test uses a **fixture rule** with round numbers. It is labelled `TEST FIXTURE — not a statutory rule` and checks the mechanics: slabs, caps, marginal relief, rounding and months.
- The integration (`tests/test_statutory_payroll.py`, 17 tests) checks the same amounts end to end: from salary configuration to run item, contributions, payslip, registers and exports.

## 2. Official vectors reproduced

### EPF/EPS/EDLI: EPFO FAQ on the wage-ceiling revision (September 2026)

Wages ₹20,000. September 2026 split into 1–16 (ceiling ₹15,000) and 17–30 (₹25,000). Amounts in paise, as in the FAQ illustration.

| Scenario (FAQ Q7) | EPF wages | EPS wages | EE | ER EPF | ER EPS | EDLI | Admin | Total | Result |
|---|---|---|---|---|---|---|---|---|---|
| A: excluded employee becomes a member on 17 Sep | 9,333.33 | 9,333.33 | 1,120.00 | 342.53 | 777.47 | 46.67 | 46.67 | 2,333.34 | **Match** |
| B: EPF member on actual wages joins EPS | 20,000.00 | 9,333.33 | 2,400.00 | 1,622.53 | 777.47 | 100.00 | 100.00 | 5,000.00 | **Match** |
| C: member capped at ₹15,000 moves to ₹20,000 | 17,333.33 | 17,333.33 | 2,080.00 | 636.13 | 1,443.87 | 86.67 | 86.67 | 4,333.34 | **Match** |

FAQ Q13 table for a full month from October 2026, rounded to the nearest rupee:

| Wage | EE | EPS | ER EPF | EDLI / Admin | Result |
|---|---|---|---|---|---|
| 10,000 | 1,200 | 833 | 367 | 50 | **Match** |
| 15,000 | 1,800 | 1,250 | 550 | 75 | **Match** |
| 20,000 | 2,400 | 1,666 | 734 | 100 | **Match** |
| 25,000 | 3,000 | 2,083 | 917 | 125 | **Match** |
| 35,000 (member, capped, no EPS) | 3,000 | 0 | 3,000 | 125 | **Match** |

### Maharashtra professional tax (mahagst schedule)

| Case | Expected | Result |
|---|---|---|
| Man ≤ ₹7,500 / ≤ ₹10,000 / above ₹10,000 | nil / ₹175 / ₹200 | **Match** |
| February, above ₹10,000 | ₹300 | **Match** |
| Woman ≤ ₹25,000 / above | nil / ₹200 | **Match** |
| A full year above the top slab | ₹2,500 (11 × 200 + 300) | **Match** |

### ESI (rates and conditions from esic.gov.in)

No official worked example was obtained. The expected amounts below are calculated by hand from the published rates and conditions, and rounding up is an unconfirmed assumption (§4).

| Case | Expected | Result |
|---|---|---|
| 0.75 % / 3.25 % on wages within ₹21,000 | as stated | **Match** |
| Above the ceiling | not covered | **Match** |
| Person with disability, wages ≤ ₹25,000 | covered | **Match** |
| Daily average wage ≤ ₹176 | employee share nil, employer share due | **Match** |
| Overtime | counted as wages | **Match** |
| Contribution periods Apr–Sep / Oct–Mar | correct period for each month | **Match** |

## 3. Mechanics checked with fixtures (not law)

| Area | Checks |
|---|---|
| PF | Joining mid-month (earned wages); EPS stops at 58; VPF; salary revision; missing rule for part of a month is an error; slicing by versions; invalid parameters refused; every template validates |
| ESI | Rounding up; coverage decided at the start of the contribution period even after a raise; joining and exit |
| PT | Annual cap limits the last month; gender required when slabs depend on it; half-yearly states deduct only in their months |
| LWF | Deduction months only; wage conditions; percentage with cap |
| Income tax | Slabs and cess; rebate to nil; rebate marginal relief; standard deduction never exceeds income; old-regime deductions capped; HRA least-of-three; the new regime ignores old-regime deductions; senior-citizen slabs; surcharge with and without marginal relief; previous employer income; monthly TDS averaging and reconciliation (never negative); financial-year helpers; slab ordering |
| Integration | April 2026, ₹1,00,000 basic + 40 % HRA, PF member: PF EE ₹1,800, EPS ₹1,250, ER EPF ₹550, EDLI ₹75, admin ₹75 (establishment minimum ₹500 applied in the summary), Maharashtra PT ₹200, TDS ₹12,220 (fixture annual tax ₹1,46,640 ÷ 12), net ₹1,25,780. Employer contributions are not in net pay |

## 4. Open points for the compliance specialist

| # | Point | Where |
|---|---|---|
| 1 | **Income-tax rules for every year must be entered.** This includes FY 2025-26 (Income-tax Act, 1961) and tax year 2026-27 (Income-tax Act, 2025): slabs, rebate, marginal relief, surcharge, cess, standard deduction, section limits, HRA rule, home-loan limit and rounding | Rules doc §3 |
| 2 | PF rounding: nearest rupee (EPF Scheme para 29(5)) was read in a summary only. The September FAQ shows paise | PF templates |
| 3 | The PF reduced 10 % rate for notified establishments is not modelled | PF templates |
| 4 | PF `auto` membership: wages above the ceiling ⇒ not a member, unless the profile says otherwise. Confirm this treatment of excluded employees, and confirm EPS eligibility for members who joined before 1 Sep 2014 and whose wages are now above the ceiling (set `eps = yes` in the profile) | Profiles |
| 5 | ESI: rounding up to the rupee, continuation of coverage for the whole contribution period, and whether the Code on Social Security, 2020 changed the ceiling | ESI template |
| 6 | Maharashtra PT: amendments after 31 Mar 2025, and the treatment of employees not recorded as male or female | PT template |
| 7 | PT for other states and LWF for all states must be entered | Rules doc §3 |
| 8 | **Wage bases:** which components count for PF, ESI, PT, LWF, HRA and basic + DA is set per company by tagging pay components. The specialist must confirm each company's tags | Payroll → Components |
| 9 | **Mid-year go-live:** there is no import of opening YTD taxable salary and TDS, so TDS for a company that starts in the middle of a year will be understated until this is added | Close-out §2 |
| 10 | The PF admin charge is computed per employee and the minimum is applied at establishment level in the summary. Confirm this presentation against the ECR | Summary |
| 11 | **Filing formats:** ECR, the ESI return, Form 24Q and Form 16 outputs are *preparation data*. Their official file schemas were not validated | Reports |

## 5. Classification

| Item | Status |
|---|---|
| PF/EPS/EDLI calculator | Complete (engineering); rule data **Awaiting Compliance Approval** |
| ESI calculator | Complete (engineering); rule data **Awaiting Compliance Approval** |
| Maharashtra PT | Complete (engineering); rule data **Awaiting Compliance Approval** |
| PT for other states, LWF | Calculator complete; rule data **Blocked** (no verified source) |
| Income tax / TDS | Calculator complete; rule data **Blocked** (official sites unreachable) and **Awaiting Compliance Approval** |
| Official filing files and portal filing | **Not Started** (only preparation data exists) |
