"""Professional tax: state-specific slabs on the month's PT wages.

Each state is its own rule version (jurisdiction = state code); there is no national default and
a state with no approved rule deducts nothing (and the run reports it). Slabs can be
gender-specific (Maharashtra has separate slabs for women), carry month overrides (₹300 in
February), and the rule can cap the year's total.
"""

from dataclasses import dataclass, field
from decimal import Decimal

from app.statutory.common import ZERO, to_paise
from app.statutory.rules import PTParams


@dataclass
class PTResult:
    amount: Decimal
    slab: str | None
    messages: list[dict[str, str]] = field(default_factory=list)


def calculate(*, params: PTParams, wages: Decimal, month: int, gender: str | None, year_to_date: Decimal) -> PTResult:
    if month not in params.deduction_months:
        return PTResult(ZERO, None)
    gendered = any(s.gender != "any" for s in params.slabs)
    if gendered and gender not in ("male", "female"):
        return PTResult(
            ZERO,
            None,
            [
                {
                    "level": "error",
                    "code": "pt_gender_needed",
                    "message": "This state's professional tax slabs depend on gender; the employee's gender "
                    "is not recorded as male or female. Record it, or exempt the employee with a reason.",
                }
            ],
        )
    for slab in params.slabs:
        if slab.gender not in ("any", gender):
            continue
        if wages > slab.above and (slab.up_to is None or wages <= slab.up_to):
            amount = slab.month_amounts.get(month, slab.amount)
            if params.annual_cap is not None:
                amount = max(ZERO, min(amount, params.annual_cap - year_to_date))
            upper = f"{slab.up_to}" if slab.up_to is not None else "∞"
            return PTResult(to_paise(amount), f"{slab.gender}: {slab.above} < wage ≤ {upper}")
    return PTResult(ZERO, None, [{"level": "warning", "code": "pt_no_slab", "message": "No slab matched the wages"}])
