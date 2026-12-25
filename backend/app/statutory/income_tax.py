"""Salary income tax and monthly TDS for one employee and one financial (tax) year.

All rates, slabs, limits and the legal framework come from an approved rule version for that
year (``IncomeTaxParams``). Section codes (``"80C"``, ``"HRA"``…) are labels configured in the rule;
the 2025 Act renumbers sections, so a year's rule carries its own codes. Steps:

1. gross salary (this employer, paid + projected) + previous employer's salary
2. − HRA exemption (least of HRA received; rent − x % of salary; y % of salary, metro or not)
3. − standard deduction, − professional tax, − home-loan interest (each if the regime allows it)
4. − deductions by section, each capped at its limit (allowed sections only)
5. tax on slabs (age-specific slabs if configured) → rebate (with marginal relief if configured)
   → surcharge by band (with marginal relief) → cess → rounding
6. monthly TDS = (annual tax − TDS already deducted this year, here and by the previous employer)
   ÷ months remaining including this one; over-deduction is never negative.
"""

from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal

from app.statutory.common import RUPEE, ZERO, pct, round_to_multiple, to_paise
from app.statutory.rules import IncomeTaxParams, TaxRegime, TaxSlab


@dataclass(frozen=True)
class AnnualInputs:
    regime: str
    salary: Decimal  # taxable salary from this employer for the year (paid + projected)
    previous_employer_salary: Decimal = ZERO
    basic_da: Decimal = ZERO  # "salary" for the HRA rule
    hra_received: Decimal = ZERO
    rent_paid: Decimal = ZERO
    metro: bool = False
    professional_tax: Decimal = ZERO
    home_loan_interest: Decimal = ZERO
    deductions: dict[str, Decimal] = field(default_factory=dict)  # section → declared/approved amount
    age: int | None = None


@dataclass
class TaxBreakdown:
    regime: str
    gross: Decimal
    exemptions: dict[str, Decimal]
    deductions: dict[str, Decimal]
    taxable_income: Decimal
    slab_tax: Decimal
    rebate: Decimal
    surcharge: Decimal
    cess: Decimal
    total: Decimal
    messages: list[dict[str, str]] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {
            "regime": self.regime,
            "gross": str(self.gross),
            "exemptions": {k: str(v) for k, v in self.exemptions.items()},
            "deductions": {k: str(v) for k, v in self.deductions.items()},
            "taxable_income": str(self.taxable_income),
            "slab_tax": str(self.slab_tax),
            "rebate": str(self.rebate),
            "surcharge": str(self.surcharge),
            "cess": str(self.cess),
            "total": str(self.total),
        }


def slab_tax(income: Decimal, slabs: list[TaxSlab]) -> Decimal:
    tax, lower = ZERO, ZERO
    for s in slabs:
        upper = s.up_to if s.up_to is not None else income
        if income > lower:
            tax += pct(min(income, upper) - lower, s.rate)
        if s.up_to is None or income <= s.up_to:
            break
        lower = s.up_to
    return tax


def _slabs_for(regime: TaxRegime, age: int | None) -> list[TaxSlab]:
    chosen = regime.slabs
    if age is not None:
        for threshold, slabs in sorted(regime.age_slabs.items(), key=lambda kv: int(kv[0])):
            if age >= int(threshold):
                chosen = slabs
    return chosen


def _tax_before_cess(income: Decimal, regime: TaxRegime, age: int | None) -> tuple[Decimal, Decimal, Decimal]:
    """(slab tax, rebate, surcharge)"""
    slabs = _slabs_for(regime, age)
    base = slab_tax(income, slabs)
    rebate = ZERO
    if regime.rebate_max_income is not None and regime.rebate_max_amount is not None:
        if income <= regime.rebate_max_income:
            rebate = min(base, regime.rebate_max_amount)
        elif regime.rebate_marginal_relief:
            # Tax may not exceed the income above the rebate limit.
            rebate = max(ZERO, base - (income - regime.rebate_max_income))
    tax = base - rebate
    surcharge = ZERO
    bands = sorted(regime.surcharge, key=lambda b: b.above)
    band = next((b for b in reversed(bands) if income > b.above), None)
    if band is not None:
        surcharge = pct(tax, band.rate)
        if regime.surcharge_marginal_relief:
            # Tax + surcharge may exceed the amount at the band threshold only by the income above it.
            at = band.above
            lower = next((b for b in reversed(bands) if at > b.above), None)
            t_at = slab_tax(at, slabs)
            t_at_total = t_at + (pct(t_at, lower.rate) if lower else ZERO)
            limit = t_at_total + (income - at)
            if tax + surcharge > limit:
                surcharge = max(ZERO, limit - tax)
    return base, rebate, surcharge


def annual_tax(params: IncomeTaxParams, inp: AnnualInputs) -> TaxBreakdown:
    regime = params.regimes.get(inp.regime)  # type: ignore[call-overload]
    messages: list[dict[str, str]] = []
    if regime is None:
        raise ValueError(f"The rule has no {inp.regime} regime")
    allowed = set(regime.allowed_sections)
    gross = inp.salary + inp.previous_employer_salary
    exemptions: dict[str, Decimal] = {}
    if "HRA" in allowed and params.hra is not None and inp.hra_received > 0 and inp.rent_paid > 0:
        rate = params.hra.metro_percent if inp.metro else params.hra.non_metro_percent
        exemptions["HRA"] = to_paise(
            max(
                ZERO,
                min(
                    inp.hra_received,
                    inp.rent_paid - pct(inp.basic_da, params.hra.rent_excess_percent),
                    pct(inp.basic_da, rate),
                ),
            )
        )
    income = gross - sum(exemptions.values(), ZERO)
    deductions: dict[str, Decimal] = {}
    if regime.standard_deduction:
        deductions["STANDARD"] = min(regime.standard_deduction, max(income, ZERO))
    if "PT" in allowed and inp.professional_tax:
        deductions["PT"] = inp.professional_tax
    if "HOME_LOAN" in allowed and inp.home_loan_interest:
        limit = params.home_loan_interest_limit
        deductions["HOME_LOAN"] = min(inp.home_loan_interest, limit) if limit is not None else inp.home_loan_interest
    for section, amount in sorted(inp.deductions.items()):
        if amount <= 0:
            continue
        if section not in allowed:
            messages.append(
                {
                    "level": "info",
                    "code": "section_not_allowed",
                    "message": f"{section} is not deductible under the {inp.regime} regime",
                }
            )
            continue
        limit = params.section_limits.get(section)
        deductions[section] = min(amount, limit) if limit is not None else amount
    taxable = max(ZERO, income - sum(deductions.values(), ZERO))
    taxable = round_to_multiple(taxable, params.round_income_to)
    base, rebate, surcharge = _tax_before_cess(taxable, regime, inp.age)
    cess = pct(base - rebate + surcharge, regime.cess_rate)
    total = round_to_multiple(base - rebate + surcharge + cess, params.round_tax_to)
    return TaxBreakdown(
        regime=inp.regime,
        gross=to_paise(gross),
        exemptions=exemptions,
        deductions={k: to_paise(v) for k, v in deductions.items()},
        taxable_income=taxable,
        slab_tax=to_paise(base),
        rebate=to_paise(rebate),
        surcharge=to_paise(surcharge),
        cess=to_paise(cess),
        total=total,
        messages=messages,
    )


def monthly_tds(
    *, annual: Decimal, deducted_so_far: Decimal, previous_employer_tds: Decimal, months_remaining: int
) -> Decimal:
    """Average the tax still due over the months left (including this one), to the rupee."""
    if months_remaining <= 0:
        months_remaining = 1
    due = annual - deducted_so_far - previous_employer_tds
    if due <= 0:
        return ZERO
    return (due / Decimal(months_remaining)).quantize(RUPEE, rounding=ROUND_HALF_UP).quantize(Decimal("0.01"))


def financial_year(day_year: int, day_month: int) -> str:
    """'2026-27' for any day from 1 April 2026 to 31 March 2027."""
    start = day_year if day_month >= 4 else day_year - 1
    return f"{start}-{str(start + 1)[-2:]}"


def months_remaining(month: int) -> int:
    """Months left in the April–March year including ``month``."""
    return (3 - month) % 12 + 1
