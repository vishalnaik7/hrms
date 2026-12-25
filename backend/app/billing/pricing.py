"""Billing periods, proration and tax in integer minor units. Pure functions, no database.

Upgrade policy (documented and tested):
- An upgrade starts a new billing period on the target plan at the moment payment succeeds,
  charged at the target plan's full price.
- If the company was on a paid period of a provider-billed plan in the same currency, the
  unused part of that period is credited, pro rata by elapsed seconds, rounded down.
- The credit never exceeds the new charge (no cash refunds for downgrading by upgrading);
  a credit larger than the charge makes the invoice zero.
- Tax is added on the subtotal at BILLING_TAX_RATE_BP, rounded half up.
"""

import calendar
from dataclasses import dataclass
from datetime import datetime

MONTHS = {"monthly": 1, "yearly": 12}


def add_interval(start: datetime, interval: str) -> datetime | None:
    """End of a billing period starting at ``start``; None for one-time purchases.

    Months are calendar months: 31 Jan + 1 month = 28/29 Feb (day clamped).
    """
    months = MONTHS.get(interval)
    if months is None:
        return None
    month_index = start.month - 1 + months
    year, month = start.year + month_index // 12, month_index % 12 + 1
    day = min(start.day, calendar.monthrange(year, month)[1])
    return start.replace(year=year, month=month, day=day)


def monthly_equivalent_minor(price_minor: int, interval: str) -> int:
    """Price per month for comparing plans and estimating MRR (yearly / 12, floor)."""
    if interval == "yearly":
        return price_minor // 12
    if interval == "monthly":
        return price_minor
    return 0  # one-time purchases are not recurring revenue


def unused_credit_minor(price_minor: int, period_start: datetime, period_end: datetime, now: datetime) -> int:
    """Value of the unused remainder of a paid period, rounded down."""
    total = (period_end - period_start).total_seconds()
    remaining = (period_end - now).total_seconds()
    if total <= 0 or remaining <= 0:
        return 0
    remaining = min(remaining, total)
    return int(price_minor * int(remaining) // int(total))


def tax_minor(subtotal_minor: int, rate_bp: int) -> int:
    """Tax at ``rate_bp`` basis points, rounded half up."""
    return (subtotal_minor * rate_bp + 5000) // 10000


@dataclass(frozen=True)
class Line:
    description: str
    unit_amount_minor: int
    quantity: int = 1
    plan_version_id: object | None = None
    period_start: datetime | None = None
    period_end: datetime | None = None

    @property
    def amount_minor(self) -> int:
        return self.unit_amount_minor * self.quantity


@dataclass(frozen=True)
class Quote:
    currency: str
    lines: tuple[Line, ...]
    subtotal_minor: int
    tax_minor: int
    total_minor: int


def quote(currency: str, lines: list[Line], rate_bp: int) -> Quote:
    """Totals for invoice lines; credits are capped so the subtotal is never negative."""
    charges = sum(line.amount_minor for line in lines if line.amount_minor > 0)
    capped: list[Line] = []
    remaining_charge = charges
    for line in lines:
        if line.amount_minor < 0:
            credit = min(-line.amount_minor, remaining_charge)
            remaining_charge -= credit
            if credit == 0:
                continue
            line = Line(line.description, -credit, 1, line.plan_version_id, line.period_start, line.period_end)
        capped.append(line)
    subtotal = sum(line.amount_minor for line in capped)
    tax = tax_minor(subtotal, rate_bp)
    return Quote(currency, tuple(capped), subtotal, tax, subtotal + tax)


def format_minor(amount_minor: int, currency: str) -> str:
    """Human-readable amount for invoice descriptions, e.g. 'INR 4,999.00'."""
    sign = "-" if amount_minor < 0 else ""
    major, minor = divmod(abs(amount_minor), 100)
    return f"{sign}{currency} {major:,}.{minor:02d}"
