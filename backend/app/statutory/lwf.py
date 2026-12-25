"""Labour Welfare Fund: state-specific employee and employer contributions in the state's
contribution months (e.g. June and December, or once a year), as fixed amounts or percentages with
caps, within the rule's wage conditions."""

from dataclasses import dataclass
from decimal import Decimal

from app.statutory.common import ZERO, pct, to_paise
from app.statutory.rules import LWFParams


@dataclass
class LWFResult:
    employee: Decimal
    employer: Decimal
    applies: bool


def _share(wages: Decimal, amount: Decimal, percent: Decimal | None, cap: Decimal | None) -> Decimal:
    value = pct(wages, percent) if percent is not None else amount
    if cap is not None:
        value = min(value, cap)
    return to_paise(value)


def calculate(*, params: LWFParams, wages: Decimal, month: int) -> LWFResult:
    if month not in params.deduction_months:
        return LWFResult(ZERO, ZERO, False)
    if params.min_wage is not None and wages <= params.min_wage:
        return LWFResult(ZERO, ZERO, False)
    if params.max_wage is not None and wages > params.max_wage:
        return LWFResult(ZERO, ZERO, False)
    return LWFResult(
        _share(wages, params.employee_amount, params.employee_percent, params.employee_cap),
        _share(wages, params.employer_amount, params.employer_percent, params.employer_cap),
        True,
    )
