"""Deterministic payroll calculation.

A pure function of its inputs: no database, no clock, no floating point. All arithmetic is
``Decimal``; each line is rounded once, at the end, to the currency's minor unit with the
company's rounding mode. The same inputs always give the same result, and the inputs are
serialised (``snapshot``) and hashed so an approved figure can be reproduced.

Model (per employee and pay period):
- The period is split into *segments* by the salary configurations in force (a salary change
  mid-period gives two segments) and bounded by joining and exit dates.
- Each day of the period has a *weight* given by the proration basis: calendar days (1 per
  day), working days (1 per scheduled working day, 0 otherwise) or fixed days (N ÷ calendar
  days per day). ``period_weight`` is the sum over the whole period.
- A monthly amount M contributes ``M × (segment weight − unpaid weight) ÷ period_weight`` when
  the component is prorated, and ``M × segment weight ÷ period_weight`` otherwise. Unpaid
  weight is the weight of unpaid days (unpaid leave, absences) times their fraction.
- ``percent_of_basic`` components use the segment's basic monthly amount; ``percent_of_gross``
  use the segment's other monthly earnings.
- Overtime: monthly basic (last segment) ÷ standard monthly hours × multiplier × hours.
- Statutory components are never calculated here: they produce an error, which blocks
  approval (ConnectHiveCRM has no verified statutory calculation).
- Adjustments are added as earnings or deductions. A negative net pay is an error.
"""

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal
from typing import Any

CALC_VERSION = "2026.10-1"
ZERO = Decimal("0")
# ISO 4217 minor units for currencies that do not use two decimals.
_MINOR_UNITS = {"JPY": 0, "KRW": 0, "VND": 0, "CLP": 0, "ISK": 0, "BHD": 3, "KWD": 3, "OMR": 3, "JOD": 3, "TND": 3}


def minor_units(currency: str) -> int:
    return _MINOR_UNITS.get(currency.upper(), 2)


def round_money(value: Decimal, currency: str, mode: str = "half_up") -> Decimal:
    exp = Decimal(1).scaleb(-minor_units(currency))
    return value.quantize(exp, rounding=ROUND_HALF_EVEN if mode == "half_even" else ROUND_HALF_UP)


@dataclass(frozen=True)
class ComponentLine:
    code: str
    name: str
    kind: str  # earning | deduction
    calculation: str  # fixed | percent_of_basic | percent_of_gross
    amount: Decimal | None  # monthly amount for fixed components
    percent: Decimal | None
    prorated: bool
    is_basic: bool
    is_statutory: bool
    order: int = 100


@dataclass(frozen=True)
class Segment:
    start: date
    end: date
    salary_configuration_id: str
    lines: tuple[ComponentLine, ...]


@dataclass(frozen=True)
class Adjustment:
    id: str
    kind: str
    label: str
    amount: Decimal


@dataclass(frozen=True)
class PayInputs:
    employee_id: str
    currency: str
    rounding: str
    period_start: date
    period_end: date
    day_weights: dict[date, Decimal]
    employment_start: date
    employment_end: date
    segments: tuple[Segment, ...]
    unpaid_days: dict[date, Decimal] = field(default_factory=dict)
    overtime_minutes: int = 0
    overtime_multiplier: Decimal = Decimal("1.5")
    standard_monthly_hours: int = 208
    pay_overtime: bool = True
    adjustments: tuple[Adjustment, ...] = ()
    warnings: tuple[str, ...] = ()

    def snapshot(self) -> dict[str, Any]:
        def conv(value: Any) -> Any:
            if isinstance(value, Decimal):
                return str(value)
            if isinstance(value, date):
                return value.isoformat()
            if isinstance(value, dict):
                return {conv(k): conv(v) for k, v in sorted(value.items())}
            if isinstance(value, list | tuple):
                return [conv(v) for v in value]
            return value

        return conv(asdict(self))

    def hash(self) -> str:
        payload = json.dumps(self.snapshot(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(f"{CALC_VERSION}|{payload}".encode()).hexdigest()


@dataclass
class PayResult:
    lines: list[dict[str, Any]]
    messages: list[dict[str, str]]
    gross: Decimal
    deductions: Decimal
    net: Decimal
    period_days: Decimal
    payable_days: Decimal
    unpaid_days: Decimal
    status: str  # ok | warning | error


def _days(start: date, end: date) -> list[date]:
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def monthly_amounts(lines: tuple[ComponentLine, ...]) -> tuple[dict[str, Decimal], dict[str, str]]:
    """Full-month amount (unrounded, before proration) of each non-statutory component of one
    salary configuration, in calculation order, with a description of its basis."""
    basic = sum((ln.amount or ZERO for ln in lines if ln.is_basic and ln.calculation == "fixed"), ZERO)
    kinds = {ln.code: ln for ln in lines}
    monthly: dict[str, Decimal] = {}
    bases: dict[str, str] = {}
    ordered = sorted(
        lines,
        key=lambda ln: ({"fixed": 0, "percent_of_basic": 1, "percent_of_gross": 2}[ln.calculation], ln.order, ln.code),
    )
    for ln in ordered:
        if ln.is_statutory:
            continue
        if ln.calculation == "fixed":
            m = ln.amount or ZERO
            bases[ln.code] = "fixed monthly amount"
        elif ln.calculation == "percent_of_basic":
            m = basic * (ln.percent or ZERO) / 100
            bases[ln.code] = f"{ln.percent}% of basic"
        else:
            gross_base = sum(
                (
                    v
                    for c, v in monthly.items()
                    if kinds[c].kind == "earning" and kinds[c].calculation != "percent_of_gross"
                ),
                ZERO,
            )
            m = gross_base * (ln.percent or ZERO) / 100
            bases[ln.code] = f"{ln.percent}% of gross"
        monthly[ln.code] = m
    return monthly, bases


def calculate(inputs: PayInputs) -> PayResult:
    messages: list[dict[str, str]] = [{"level": "warning", "code": "review", "message": w} for w in inputs.warnings]
    period_weight = sum(inputs.day_weights.values(), ZERO)
    totals: dict[str, Decimal] = {}
    meta: dict[str, ComponentLine] = {}
    bases: dict[str, str] = {}
    employed_weight = ZERO
    unpaid_weight = ZERO
    last_basic = ZERO

    if period_weight <= 0:
        messages.append({"level": "error", "code": "no_payable_days", "message": "The period has no payable days"})

    for seg in inputs.segments:
        lo, hi = max(seg.start, inputs.employment_start), min(seg.end, inputs.employment_end)
        if lo > hi or period_weight <= 0:
            continue
        days = _days(lo, hi)
        seg_weight = sum((inputs.day_weights.get(d, ZERO) for d in days), ZERO)
        seg_unpaid = sum((inputs.day_weights.get(d, ZERO) * inputs.unpaid_days.get(d, ZERO) for d in days), ZERO)
        seg_unpaid = min(seg_unpaid, seg_weight)
        employed_weight += seg_weight
        unpaid_weight += seg_unpaid
        prorated_factor = (seg_weight - seg_unpaid) / period_weight
        full_factor = seg_weight / period_weight

        last_basic = sum((ln.amount or ZERO for ln in seg.lines if ln.is_basic and ln.calculation == "fixed"), ZERO)
        for ln in seg.lines:
            meta.setdefault(ln.code, ln)
        monthly, seg_bases = monthly_amounts(seg.lines)
        bases.update(seg_bases)
        for code, m in monthly.items():
            factor = prorated_factor if meta[code].prorated else full_factor
            totals[code] = totals.get(code, ZERO) + m * factor

    for ln in meta.values():
        if ln.is_statutory:
            messages.append(
                {
                    "level": "error",
                    "code": "statutory_unsupported",
                    "message": f"{ln.name} is a statutory component. ConnectHiveCRM has no verified calculation "
                    "for it; calculate it outside the product and remove it from the salary configuration.",
                }
            )

    lines: list[dict[str, Any]] = []
    cur, mode = inputs.currency, inputs.rounding
    for code, value in totals.items():
        ln = meta[code]
        lines.append(
            {
                "code": code,
                "name": ln.name,
                "kind": ln.kind,
                "amount": round_money(value, cur, mode),
                "basis": bases.get(code, ""),
                "order": ln.order,
            }
        )

    if inputs.overtime_minutes and inputs.pay_overtime:
        if last_basic <= 0:
            messages.append(
                {
                    "level": "error",
                    "code": "overtime_without_basic",
                    "message": "Approved overtime needs a basic component to derive the hourly rate",
                }
            )
        else:
            hourly = last_basic / Decimal(inputs.standard_monthly_hours)
            amount = hourly * inputs.overtime_multiplier * Decimal(inputs.overtime_minutes) / 60
            lines.append(
                {
                    "code": "OVERTIME",
                    "name": "Overtime",
                    "kind": "earning",
                    "amount": round_money(amount, cur, mode),
                    "order": 900,
                    "basis": f"{inputs.overtime_minutes} min × {inputs.overtime_multiplier} × basic ÷ "
                    f"{inputs.standard_monthly_hours} h",
                }
            )

    for adj in inputs.adjustments:
        lines.append(
            {
                "code": f"ADJ-{adj.id[:8]}",
                "name": adj.label,
                "kind": adj.kind,
                "amount": round_money(adj.amount, cur, mode),
                "basis": "adjustment",
                "order": 950,
                "adjustment_id": adj.id,
            }
        )

    lines.sort(key=lambda x: (0 if x["kind"] == "earning" else 1, x["order"], x["code"]))
    gross = sum((x["amount"] for x in lines if x["kind"] == "earning"), ZERO)
    deductions = sum((x["amount"] for x in lines if x["kind"] == "deduction"), ZERO)
    net = gross - deductions
    if net < 0:
        messages.append({"level": "error", "code": "negative_net", "message": "Deductions exceed earnings"})
    if not inputs.segments:
        messages.append(
            {
                "level": "error",
                "code": "no_salary_configuration",
                "message": "No salary configuration is in force for this period",
            }
        )

    status = "error" if any(m["level"] == "error" for m in messages) else ("warning" if messages else "ok")
    for x in lines:
        x["amount"] = str(x["amount"])
        x.pop("order", None)
    q = Decimal("0.01")
    return PayResult(
        lines=lines,
        messages=messages,
        gross=gross,
        deductions=deductions,
        net=net,
        period_days=period_weight.quantize(q),
        payable_days=(employed_weight - unpaid_weight).quantize(q),
        unpaid_days=unpaid_weight.quantize(q),
        status=status,
    )
