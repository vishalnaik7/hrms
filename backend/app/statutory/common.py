from datetime import date
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

ZERO = Decimal("0")
PAISE = Decimal("0.01")
RUPEE = Decimal("1")


def pct(value: Decimal, percent: Decimal) -> Decimal:
    return value * percent / Decimal(100)


def to_paise(value: Decimal) -> Decimal:
    return value.quantize(PAISE, rounding=ROUND_HALF_UP)


def to_rupee(value: Decimal) -> Decimal:
    """Nearest rupee, 50 paise or more counted as the next higher rupee."""
    return value.quantize(RUPEE, rounding=ROUND_HALF_UP).quantize(PAISE)


def up_to_rupee(value: Decimal) -> Decimal:
    return value.quantize(RUPEE, rounding=ROUND_CEILING).quantize(PAISE)


def round_to_multiple(value: Decimal, multiple: Decimal) -> Decimal:
    if multiple <= 0:
        return to_paise(value)
    return ((value / multiple).quantize(RUPEE, rounding=ROUND_HALF_UP) * multiple).quantize(PAISE)


def age_on(dob: date | None, day: date) -> int | None:
    if dob is None:
        return None
    return day.year - dob.year - ((day.month, day.day) < (dob.month, dob.day))
