"""Full & Final settlement calculators: service period, gratuity, leave encashment, notice pay.

Pure functions. The legal values (gratuity days per year, divisor, minimum service, ceiling…)
come from an approved ``gratuity`` rule version; the company values (notice days, encashment
divisor, salary basis) come from approved company policies. Nothing here has a built-in rate.
Every result carries an ``explanation`` listing the inputs, the formula and the policy.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_UP, Decimal

from app.statutory.rules import GratuityParams

ZERO = Decimal("0")
PAISE = Decimal("0.01")


def money(value: Decimal) -> Decimal:
    return value.quantize(PAISE, rounding=ROUND_HALF_UP)


def service_period(start: date, end: date) -> tuple[int, int, int]:
    """Completed years, months and days from ``start`` to ``end`` inclusive."""
    if end < start:
        return 0, 0, 0
    stop = end + timedelta(days=1)
    years = stop.year - start.year
    months = stop.month - start.month
    days = stop.day - start.day
    if days < 0:
        months -= 1
        prev_month_end = date(stop.year, stop.month, 1) - timedelta(days=1)
        days += prev_month_end.day
    if months < 0:
        years -= 1
        months += 12
    return years, months, days


@dataclass
class GratuityResult:
    eligible: bool
    years: int
    months: int
    days: int
    eligible_years: Decimal
    wage: Decimal
    calculated: Decimal
    ceiling: Decimal
    amount: Decimal
    formula: str
    explanation: list[str] = field(default_factory=list)


def gratuity(
    params: GratuityParams,
    *,
    start: date,
    end: date,
    exit_reason: str | None,
    disablement: bool,
    fixed_term: bool,
    monthly_wage: Decimal,
) -> GratuityResult:
    y, m, d = service_period(start, end)
    notes = [
        f"Legal framework (approved rule): {params.legal_framework}",
        f"Service {start.isoformat()} – {end.isoformat()}: {y} year(s), {m} month(s), {d} day(s)",
    ]
    minimum = params.min_service_years
    if fixed_term and params.fixed_term_min_service_years is not None:
        minimum = params.fixed_term_min_service_years
        notes.append(f"Fixed-term employee: minimum service {minimum} year(s) from the rule")
    reasons = set(params.min_service_waived_for)
    waived = (exit_reason in reasons) or (disablement and "disablement" in reasons)
    eligible = y >= minimum or waived
    if waived and y < minimum:
        notes.append(f"Minimum service of {minimum} year(s) waived by the rule for this exit")
    elif not eligible:
        notes.append(f"Not eligible: {y} completed year(s) is less than the minimum of {minimum}")
    if fixed_term and params.fixed_term_pro_rata:
        years = Decimal(y) + Decimal(m) / 12
        notes.append(f"Pro-rata for a fixed-term employee: {y} + {m}/12 years")
    else:
        extra = params.part_year_months_over is not None and (
            m > params.part_year_months_over or (m == params.part_year_months_over and d > 0)
        )
        years = Decimal(y + (1 if extra else 0))
        if extra:
            notes.append(f"Part year of {m} month(s) {d} day(s) exceeds {params.part_year_months_over} months: counted")
    calculated = monthly_wage * params.days_per_year * years / params.divisor if eligible else ZERO
    unit = Decimal("1") if params.rounding == "rupee" else PAISE
    calculated = calculated.quantize(unit, rounding=ROUND_HALF_UP)
    amount = min(calculated, params.ceiling)
    if calculated > params.ceiling:
        notes.append(f"Limited to the ceiling in the rule: {params.ceiling}")
    formula = f"{monthly_wage} × {params.days_per_year} × {years} ÷ {params.divisor}"
    return GratuityResult(eligible, y, m, d, years, monthly_wage, calculated, params.ceiling, amount, formula, notes)


def days_in_month(day: date) -> int:
    nxt = date(day.year + (day.month == 12), day.month % 12 + 1, 1)
    return (nxt - date(day.year, day.month, 1)).days


def per_day(wage: Decimal, divisor_kind: str, divisor: Decimal | None, on: date) -> tuple[Decimal, Decimal]:
    """Per-day rate (4 decimals) and the divisor used: a fixed divisor from the policy or the
    calendar days of the month of ``on``."""
    used = Decimal(days_in_month(on)) if divisor_kind == "calendar_days" else (divisor or ZERO)
    if used <= 0:
        raise ValueError("The policy has no valid divisor")
    return (wage / used).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP), used


@dataclass
class EncashmentResult:
    days: Decimal
    rate: Decimal
    divisor: Decimal
    gross: Decimal
    explanation: list[str]


def encashment(
    *,
    balance: Decimal,
    max_days: Decimal | None,
    keep_days: Decimal,
    wage: Decimal,
    divisor_kind: str,
    divisor: Decimal | None,
    on: date,
) -> EncashmentResult:
    notes = [f"Leave balance on {on.isoformat()}: {balance} day(s)"]
    days = max(balance - keep_days, ZERO)
    if keep_days:
        notes.append(f"Balance to keep after encashment (policy): {keep_days} day(s)")
    if max_days is not None and days > max_days:
        days = max_days
        notes.append(f"Limited to the policy maximum of {max_days} day(s)")
    rate, used = per_day(wage, divisor_kind, divisor, on)
    gross = money(rate * days)
    notes.append(f"Salary basis {wage} ÷ {used} = {rate} a day × {days} day(s) = {gross}")
    return EncashmentResult(days, rate, used, gross, notes)


@dataclass
class NoticeResult:
    required: int
    served: int
    waived: int
    shortfall: int
    rate: Decimal
    amount: Decimal
    explanation: list[str]


def notice(
    *,
    required_days: int,
    notice_date: date | None,
    last_day: date,
    waived_days: int,
    wage: Decimal,
    divisor_kind: str,
    divisor: Decimal | None,
) -> NoticeResult:
    served = (last_day - notice_date).days + 1 if notice_date and notice_date <= last_day else 0
    shortfall = max(required_days - served - waived_days, 0)
    rate, used = per_day(wage, divisor_kind, divisor, last_day)
    amount = money(rate * shortfall)
    notes = [
        f"Notice required {required_days} day(s); served {served} day(s)"
        + (f" from {notice_date.isoformat()} to {last_day.isoformat()}" if notice_date else " (no notice date)"),
        f"Waived (approved): {waived_days} day(s); shortfall {shortfall} day(s)",
        f"Salary basis {wage} ÷ {used} = {rate} a day × {shortfall} = {amount}",
    ]
    return NoticeResult(required_days, served, waived_days, shortfall, rate, amount, notes)
