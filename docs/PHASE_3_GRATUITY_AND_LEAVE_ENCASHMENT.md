# Phase 3: gratuity and leave encashment

## Gratuity

Gratuity is a new statutory rule kind, `gratuity`, stored in `statutory_rule_sets` with the Phase 2 four-eyes workflow and its sources and unconfirmed points. The parameters are defined by `GratuityParams` in `app/statutory/rules.py`:
- legal framework;
- minimum service in years;
- exit reasons that waive the minimum;
- the fixed-term minimum and pro-rata option;
- days per year and divisor;
- the part-year rule ("months over");
- wage tags;
- ceiling;
- rounding.

**Formula** (`app/settlement/fnf.py`): `wage × days_per_year × eligible years ÷ divisor`, limited to the ceiling.
- `wage` is the monthly amount of the earning components tagged with the rule's wage tags, on the last working day.
- Service is counted inclusively. A part year counts as a full year when its months exceed the rule's threshold.

**Template** `gratuity-pga-1972` ships as a **draft, PENDING VALIDATION**:
- 5 years minimum, waived for death and disablement;
- 15/26;
- a part year over 6 months counts;
- basic + DA;
- ceiling 20,00,000;
- rounding to the rupee.

The official sources could not be read (HTTP 403), so `verified_on` is empty and 8 points are listed as unconfirmed. It is calculated from **only after** a compliance approver checks it and a second person approves it.

**Without an approved rule** the calculation is stored as `unavailable` with the reason, and the settlement shows a warning. No built-in value is ever used.

**Tax:** the gratuity exemption under the Income-tax Act is **not calculated**. The amount is fully taxable unless an approver enters the exempt or taxable part with the legal basis (`/settlements/gratuity/{id}/approve` or the settlement item exemption).

## Leave encashment

**Policy** (company, four-eyes, per leave type, effective-dated):
- encashable on exit and/or annually;
- maximum days for each;
- balance to keep after annual encashment;
- salary basis by wage tags;
- divisor: a fixed number or the calendar days of the month.

Nothing is encashable without an approved policy.

**Calculation:** `days = min(balance − keep, max)`, `rate = wage ÷ divisor` (to 4 decimals), `gross = rate × days` (to the paise). Pending leave requests are shown as a warning.

**Ledger:**
- On approval the encashed days are debited once, as an `encashment` ledger transaction keyed `enc-<id>`. The ledger's unique period-key index makes this idempotent, and the debit is refused if the balance has since fallen.
- A reversal before payment cancels the adjustment and credits the days back (`encr-<id>`).
- One live exit encashment per leave type, and one annual encashment per type per year (unique indexes).

**Payment** is a payroll adjustment (`source = leave_encashment`), taxable unless an exemption is entered, with **no PF/ESI wage tags**. Whether encashment counts as wages for PF/ESI is a compliance question. Annual encashment is approved by someone other than the calculator, in an open period. Exit encashment is approved as part of the settlement.

**Tax:** the leave-encashment exemption on retirement is **not calculated** (see the legal validation document).

## Tests

- Engine tests: eligibility, part year, minimum service and waiver, ceiling, fixed-term pro-rata, encashment cap and keep, calendar divisor.
- API tests: gratuity unavailable, then 1,25,192 after the test rule is approved; encashment of 10 days = 10,333.33; ledger debited −10; credited back on reopen.
