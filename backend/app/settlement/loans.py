"""Loan and salary-advance repayment schedules and payment allocation.

Rounding policy: every amount is rounded half-up to the loan's unit (paise or whole rupees) once,
when the installment is created. The last installment absorbs the rounding remainder, so the
principal of a schedule always adds up exactly to the amount financed.

Interest methods (the rate is a company policy on the loan type, never a statutory value):
- ``none``: principal ÷ installments.
- ``simple`` (flat): total interest = principal × annual rate × installments ÷ 12, spread evenly.
- ``reducing``: equal monthly installments (EMI) on the reducing balance; each month's interest is
  the opening balance × annual rate ÷ 12; the last installment clears the balance exactly.
"""

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal

ZERO = Decimal("0")
METHODS = ("none", "simple", "reducing")


class ScheduleError(ValueError):
    pass


def unit(rounding: str) -> Decimal:
    return Decimal("1") if rounding == "rupee" else Decimal("0.01")


def q(value: Decimal, rounding: str) -> Decimal:
    return value.quantize(unit(rounding), rounding=ROUND_HALF_UP)


def floor_money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), rounding=ROUND_DOWN)


def add_months(day: date, months: int) -> date:
    """First day of the month ``months`` after ``day``'s month."""
    total = day.year * 12 + day.month - 1 + months
    return date(total // 12, total % 12 + 1, 1)


def month_start(day: date) -> date:
    return date(day.year, day.month, 1)


@dataclass(frozen=True)
class Installment:
    seq: int
    due_month: date
    opening_principal: Decimal
    principal: Decimal
    interest: Decimal

    @property
    def amount(self) -> Decimal:
        return self.principal + self.interest


def schedule(
    principal: Decimal,
    installments: int,
    *,
    annual_rate: Decimal = ZERO,
    method: str = "none",
    first_month: date,
    rounding: str = "paise",
    first_seq: int = 1,
) -> list[Installment]:
    if method not in METHODS:
        raise ScheduleError(f"Unknown interest method {method}")
    if installments < 1:
        raise ScheduleError("At least one installment is needed")
    if principal <= 0:
        raise ScheduleError("The principal must be positive")
    if annual_rate < 0:
        raise ScheduleError("The interest rate cannot be negative")
    if principal < unit(rounding) * installments:
        raise ScheduleError("The amount is too small for this number of installments")
    start = month_start(first_month)
    n = installments
    out: list[Installment] = []
    if method == "reducing" and annual_rate > 0:
        r = annual_rate / Decimal(1200)
        growth = (1 + r) ** n
        emi = q(principal * r * growth / (growth - 1), rounding)
        balance = principal
        for i in range(n):
            interest = q(balance * r, rounding)
            part = balance if i == n - 1 else min(max(emi - interest, ZERO), balance)
            out.append(Installment(first_seq + i, add_months(start, i), balance, part, interest))
            balance -= part
        return out
    total_interest = q(principal * annual_rate * n / Decimal(1200), rounding) if method == "simple" else ZERO
    each_p = q(principal / n, rounding)
    each_i = q(total_interest / n, rounding)
    balance = principal
    paid_i = ZERO
    for i in range(n):
        last = i == n - 1
        part = balance if last else min(each_p, balance)
        interest = total_interest - paid_i if last else each_i
        out.append(Installment(first_seq + i, add_months(start, i), balance, part, max(interest, ZERO)))
        balance -= part
        paid_i += interest
    return out


@dataclass(frozen=True)
class Due:
    """What is still owed on one installment."""

    installment_id: str
    due_month: date
    interest: Decimal
    principal: Decimal

    @property
    def total(self) -> Decimal:
        return self.interest + self.principal


def allocate(dues: list[Due], amount: Decimal) -> tuple[list[dict[str, str]], Decimal]:
    """Apply ``amount`` to installments oldest first, interest before principal. Returns the
    allocation (only touched installments) and what is left over."""
    left = amount
    out: list[dict[str, str]] = []
    for d in sorted(dues, key=lambda x: (x.due_month, x.installment_id)):
        if left <= 0:
            break
        interest = min(d.interest, left)
        left -= interest
        principal = min(d.principal, left)
        left -= principal
        if interest or principal:
            out.append({"installment_id": d.installment_id, "interest": str(interest), "principal": str(principal)})
    return out, left


def split(allocation: list[dict[str, str]]) -> tuple[Decimal, Decimal]:
    return (
        sum((Decimal(a["principal"]) for a in allocation), ZERO),
        sum((Decimal(a["interest"]) for a in allocation), ZERO),
    )


@dataclass(frozen=True)
class Recovery:
    amount: Decimal
    allocation: list[dict[str, str]]
    shortfall: Decimal
    outcome: str  # full | partial | deferred | review


def recovery(
    due_total: Decimal, dues: list[Due], available: Decimal, policy: str, *, full_balance: bool = False
) -> Recovery:
    """How much of ``due_total`` this payroll may recover given ``available`` (net pay above the
    protected minimum) and the shortfall ``policy`` (partial | defer | manual_review). A final
    settlement (``full_balance``) always recovers what it can."""
    available = floor_money(max(available, ZERO))
    if due_total <= 0:
        return Recovery(ZERO, [], ZERO, "full")
    if due_total <= available:
        alloc, _ = allocate(dues, due_total)
        return Recovery(due_total, alloc, ZERO, "full")
    if policy == "partial" or full_balance:
        if available <= 0:
            return Recovery(ZERO, [], due_total, "deferred")
        alloc, _ = allocate(dues, available)
        return Recovery(available, alloc, due_total - available, "partial")
    return Recovery(ZERO, [], due_total, "review" if policy == "manual_review" else "deferred")
