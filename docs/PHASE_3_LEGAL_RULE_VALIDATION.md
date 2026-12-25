# Phase 3: legal rule validation

Date: 7 December 2026.

**Status: NOT VERIFIED. Phase 3 must not be described as statutorily compliant.**

## Sources attempted

| Source | Result |
|---|---|
| indiacode.nic.in (Payment of Gratuity Act, 1972) | HTTP 403 |
| labour.gov.in (gratuity, Code on Social Security 2020, Code on Wages 2019) | HTTP 403 |
| pib.gov.in (labour code notifications) | HTTP 403 |
| incometax.gov.in (section 10(10), 10(10AA), 17(2) perquisites) | DNS failure (ENOTFOUND) |

No legal value in Phase 3 was confirmed from an official source.

## How unverified rules are handled

| Rule | Where it lives | Handling |
|---|---|---|
| Gratuity (eligibility, 15/26, part year, ceiling, wage definition, fixed-term rules) | `statutory_rule_sets`, kind `gratuity`, template `gratuity-pga-1972` | Draft template, **PENDING VALIDATION**, 8 unconfirmed points, sources marked "NOT READ: HTTP 403". It is calculated only after approval by a second person; otherwise "unavailable" |
| Gratuity tax exemption (s.10(10)) | none | Not calculated; fully taxable unless an approver enters the exempt part with its basis |
| Leave encashment tax exemption (s.10(10AA)) | none | Same |
| Interest-free/concessional loan perquisite (s.17(2), Rule 3(7)(i)) | none | **Not calculated**; flagged. Companies offering such loans must compute the perquisite outside the product |
| Notice pay / pay in lieu, notice periods | Company settlement policy | Company policy, four-eyes; not law |
| Leave encashment days, divisor, basis | Company encashment policy | Company policy, four-eyes |
| Limits on wage deductions (loan/advance recovery, notice recovery, asset recovery) | Protected-net % per loan type; asset recovery off by default | Configured by the company; the legal limits under the applicable wage law are **not verified** |
| PF/ESI/PT/TDS on arrears, gratuity, encashment, notice pay | Phase 2 rules in the payment month | Arrears carry component wage tags; gratuity, encashment and notice pay carry none. Whether this is right for PF/ESI, and whether arrears should use past months' ceilings, is **unverified** |
| Final-month TDS | Phase 2 + `final_month` | The balance of the year's tax is deducted in the last month with no later months projected; the approach needs review by a tax adviser |
| Full & Final payment timelines (e.g. under the Code on Wages) | Report "pending settlements" with an overdue filter | No deadline is enforced or asserted |
| Labour codes 2025 effective dates and the definition of "wages" | none | Not modelled |

## What a compliance approver must do before go-live

1. Read the current Payment of Gratuity Act (and the Code on Social Security, if notified for the establishment). Correct the template parameters and record the sources with `verified_on`. Clear or keep the unconfirmed points, submit, and have a second person approve.
2. Decide the treatment of PF/ESI on arrears, encashment and notice pay, and set the component tags accordingly.
3. Decide the tax treatment of gratuity, encashment and loan perquisites, and document the procedure for entering exemptions.
4. Set lawful protected-net percentages and shortfall policies for loans and advances, and decide whether clearance recoveries are permitted.
5. Review final-month TDS with a tax adviser.

**Until these are done, use Phase 3 only for testing or with the calculations independently checked.**
