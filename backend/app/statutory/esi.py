"""ESI contributions for one employee and one wage month.

Coverage is decided once per contribution period: an employee whose ESI wage rate at the start of
the contribution period (or at joining, if later) is within the ceiling is covered for the
contribution period. Whether coverage must continue for the whole period after the wage rises
above the ceiling was **not confirmed** on an official page during Phase 2, so the rule is
applied from the rate passed in; the service passes the rate at the start of the contribution
period. Employees with an average daily wage up to ``exempt_daily_wage`` pay no employee share;
the employer share is still due (esic.gov.in/contribution).
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from app.statutory.common import ZERO, pct, to_paise, to_rupee, up_to_rupee
from app.statutory.rules import ESIParams


@dataclass(frozen=True)
class ESIProfile:
    status: Literal["auto", "covered", "exempt"] = "auto"
    disability: bool = False


@dataclass
class ESIResult:
    covered: bool
    wages: Decimal
    employee: Decimal
    employer: Decimal
    contribution_period: str
    messages: list[dict[str, str]] = field(default_factory=list)


def contribution_period(params: ESIParams, day: date) -> tuple[date, date]:
    """The contribution period containing ``day`` (e.g. 1 Apr – 30 Sep)."""
    starts = params.contribution_period_start_months
    months = sorted(starts)
    current = max((m for m in months if m <= day.month), default=months[-1])
    year = day.year if current <= day.month else day.year - 1
    start = date(year, current, 1)
    nxt = [m for m in months if m > current]
    end_month, end_year = (nxt[0], year) if nxt else (months[0], year + 1)
    end = date(end_year, end_month, 1)

    return start, end - timedelta(days=1)


def _round(value: Decimal, mode: str) -> Decimal:
    if mode == "up":
        return up_to_rupee(value)
    if mode == "nearest":
        return to_rupee(value)
    return to_paise(value)


def calculate(
    *,
    params: ESIParams,
    period_start: date,
    coverage_wage_rate: Decimal,
    wages: Decimal,
    overtime: Decimal,
    payable_days: Decimal,
    profile: ESIProfile,
) -> ESIResult:
    cp_start, cp_end = contribution_period(params, period_start)
    label = f"{cp_start.isoformat()}..{cp_end.isoformat()}"
    ceiling = (
        params.wage_ceiling_disability
        if profile.disability and params.wage_ceiling_disability is not None
        else params.wage_ceiling
    )
    covered = profile.status == "covered" or (profile.status == "auto" and coverage_wage_rate <= ceiling)
    if not covered:
        return ESIResult(False, ZERO, ZERO, ZERO, label)
    base = wages + (overtime if params.include_overtime else ZERO)
    messages: list[dict[str, str]] = []
    employee = pct(base, params.employee_rate)
    if params.exempt_daily_wage is not None and payable_days > 0 and base / payable_days <= params.exempt_daily_wage:
        employee = ZERO
        messages.append(
            {
                "level": "info",
                "code": "esi_low_wage_exempt",
                "message": "Average daily wage within the exemption limit: no employee share",
            }
        )
    return ESIResult(
        covered=True,
        wages=to_paise(base),
        employee=_round(employee, params.rounding),
        employer=_round(pct(base, params.employer_rate), params.rounding),
        contribution_period=label,
        messages=messages,
    )
