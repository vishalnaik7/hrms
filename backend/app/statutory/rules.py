"""Parameter schemas for each kind of statutory rule version.

A rule version stores its parameters as JSON; ``parse_params`` validates them against the schema of
its kind, so a rule with a missing or malformed value cannot be submitted, approved or used.
Percentages are percent values (``12`` means 12 %). Money is rupees as ``Decimal``.
"""

from decimal import Decimal
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

KINDS = ("pf", "esi", "pt", "lwf", "income_tax", "gratuity")
NATIONAL = "IN"
# ISO 3166-2:IN subdivision codes (states and union territories).
STATES = {
    "AN": "Andaman and Nicobar Islands", "AP": "Andhra Pradesh", "AR": "Arunachal Pradesh", "AS": "Assam",
    "BR": "Bihar", "CH": "Chandigarh", "CT": "Chhattisgarh", "DH": "Dadra and Nagar Haveli and Daman and Diu",
    "DL": "Delhi", "GA": "Goa", "GJ": "Gujarat", "HP": "Himachal Pradesh", "HR": "Haryana", "JH": "Jharkhand",
    "JK": "Jammu and Kashmir", "KA": "Karnataka", "KL": "Kerala", "LA": "Ladakh", "LD": "Lakshadweep",
    "MH": "Maharashtra", "ML": "Meghalaya", "MN": "Manipur", "MP": "Madhya Pradesh", "MZ": "Mizoram",
    "NL": "Nagaland", "OR": "Odisha", "PB": "Punjab", "PY": "Puducherry", "RJ": "Rajasthan", "SK": "Sikkim",
    "TG": "Telangana", "TN": "Tamil Nadu", "TR": "Tripura", "UP": "Uttar Pradesh", "UT": "Uttarakhand",
    "WB": "West Bengal",
}  # fmt: skip
STATE_KINDS = ("pt", "lwf")

Money = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]
Percent = Annotated[Decimal, Field(ge=0, le=100, max_digits=7, decimal_places=4)]
Month = Annotated[int, Field(ge=1, le=12)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PFParams(_Strict):
    """EPF / EPS / EDLI and administrative charges (Code on Social Security, 2020, Chapter III)."""

    employee_rate: Percent
    employer_rate: Percent
    eps_rate: Percent
    edli_rate: Percent
    admin_rate: Percent
    admin_minimum: Money = Decimal("0")  # per establishment and wage month, with ≥ 1 contributing member
    admin_minimum_no_members: Money = Decimal("0")
    wage_ceiling: Money
    eps_age_limit: int = Field(ge=0, le=100)
    # EDLI on wages up to the ceiling only (False: on the EPF wages, as the EPFO Sept 2026 FAQ illustrates).
    edli_on_ceiling_only: bool = False
    rounding: Literal["rupee", "paise"] = "rupee"

    @model_validator(mode="after")
    def _eps_within_employer(self) -> "PFParams":
        if self.eps_rate > self.employer_rate:
            raise ValueError("eps_rate cannot exceed employer_rate")
        return self


class ESIParams(_Strict):
    employee_rate: Percent
    employer_rate: Percent
    wage_ceiling: Money
    wage_ceiling_disability: Money | None = None
    # Employee share is not deducted when the average daily wage is at most this (employer still pays).
    exempt_daily_wage: Money | None = None
    # Months in which a contribution period starts (e.g. [4, 10] for Apr–Sep and Oct–Mar).
    contribution_period_start_months: list[Month] = Field(min_length=1, max_length=12)
    rounding: Literal["up", "nearest", "paise"] = "up"
    include_overtime: bool = True

    @field_validator("contribution_period_start_months")
    @classmethod
    def _sorted_unique(cls, v: list[int]) -> list[int]:
        if len(set(v)) != len(v):
            raise ValueError("months must be unique")
        return sorted(v)


class PTSlab(_Strict):
    above: Money = Decimal("0")  # exclusive lower bound of the monthly wage
    up_to: Money | None = None  # inclusive upper bound; None = no upper bound
    amount: Money
    gender: Literal["any", "male", "female"] = "any"
    month_amounts: dict[Month, Money] = Field(default_factory=dict)  # e.g. {2: 300} for February

    @model_validator(mode="after")
    def _bounds(self) -> "PTSlab":
        if self.up_to is not None and self.up_to <= self.above:
            raise ValueError("up_to must be greater than above")
        return self


class PTParams(_Strict):
    deduction_months: list[Month] = Field(min_length=1, max_length=12)
    slabs: list[PTSlab] = Field(min_length=1)
    annual_cap: Money | None = None
    # Financial-year start month for the annual cap (April).
    year_start_month: Month = 4


class LWFParams(_Strict):
    deduction_months: list[Month] = Field(min_length=1, max_length=12)
    employee_amount: Money = Decimal("0")
    employer_amount: Money = Decimal("0")
    employee_percent: Percent | None = None
    employer_percent: Percent | None = None
    employee_cap: Money | None = None
    employer_cap: Money | None = None
    min_wage: Money | None = None  # applies only when the monthly wage is above this
    max_wage: Money | None = None  # applies only when the monthly wage is at most this


class TaxSlab(_Strict):
    up_to: Money | None = None  # None = the top slab
    rate: Percent


class SurchargeBand(_Strict):
    above: Money
    rate: Percent


class TaxRegime(_Strict):
    slabs: list[TaxSlab] = Field(min_length=1)
    # Optional age-specific slabs (old regime): {"60": [...], "80": [...]} for "aged at least N".
    age_slabs: dict[str, list[TaxSlab]] = Field(default_factory=dict)
    standard_deduction: Money = Decimal("0")
    rebate_max_income: Money | None = None
    rebate_max_amount: Money | None = None
    rebate_marginal_relief: bool = False
    surcharge: list[SurchargeBand] = Field(default_factory=list)
    surcharge_marginal_relief: bool = True
    cess_rate: Percent = Decimal("0")
    # Section codes this regime allows, e.g. ["HRA", "PT", "HOME_LOAN", "80C", "80D"].
    allowed_sections: list[str] = Field(default_factory=list)

    @field_validator("slabs")
    @classmethod
    def _ordered(cls, v: list[TaxSlab]) -> list[TaxSlab]:
        bounds = [s.up_to for s in v]
        if bounds[-1] is not None or any(b is None for b in bounds[:-1]):
            raise ValueError("only the last slab may be open-ended, and it must be")
        closed = [b for b in bounds[:-1] if b is not None]
        if any(a >= b for a, b in zip(closed, closed[1:], strict=False)):
            raise ValueError("slab bounds must increase")
        return v


class HRARule(_Strict):
    metro_percent: Percent
    non_metro_percent: Percent
    rent_excess_percent: Percent  # rent paid minus this % of salary


class IncomeTaxParams(_Strict):
    legal_framework: str = Field(min_length=3, max_length=120)  # e.g. "Income-tax Act, 2025"
    regimes: dict[Literal["old", "new"], TaxRegime] = Field(min_length=1)
    default_regime: Literal["old", "new"]
    section_limits: dict[str, Money] = Field(default_factory=dict)
    hra: HRARule | None = None
    home_loan_interest_limit: Money | None = None
    # Section the employee's own PF contribution counts under (None = not deducted).
    employee_pf_section: str | None = None
    round_income_to: Money = Decimal("1")
    round_tax_to: Money = Decimal("1")

    @model_validator(mode="after")
    def _default_present(self) -> "IncomeTaxParams":
        if self.default_regime not in self.regimes:
            raise ValueError("default_regime must be one of the regimes")
        return self


class GratuityParams(_Strict):
    """Phase 3. Gratuity on exit: ``wage × days_per_year × eligible years ÷ divisor``, limited to
    ``ceiling``. Every value is data entered and approved by the compliance approver."""

    legal_framework: str = Field(min_length=3, max_length=160)
    # Minimum continuous service in completed years, and the exit reasons that waive it.
    min_service_years: int = Field(ge=0, le=50)
    min_service_waived_for: list[Literal["death", "disablement", "retirement", "termination", "resignation"]] = Field(
        default_factory=list
    )
    # Employees on fixed-term contracts (employment type ``contract``): None = same as everyone.
    fixed_term_min_service_years: int | None = Field(default=None, ge=0, le=50)
    fixed_term_pro_rata: bool = False
    days_per_year: Decimal = Field(gt=0, le=366, max_digits=6, decimal_places=2)
    divisor: Decimal = Field(gt=0, le=366, max_digits=6, decimal_places=2)
    # A part year counts as a full year when its months exceed this number (None = never).
    part_year_months_over: int | None = Field(default=None, ge=0, le=11)
    # Wage-base tags of the pay components that make up the last drawn wages.
    wage_bases: list[Literal["basic_da", "pf", "esi", "pt", "lwf", "hra"]] = Field(min_length=1)
    ceiling: Money
    rounding: Literal["rupee", "paise"] = "rupee"


SCHEMAS: dict[str, type[_Strict]] = {
    "pf": PFParams,
    "esi": ESIParams,
    "pt": PTParams,
    "lwf": LWFParams,
    "income_tax": IncomeTaxParams,
    "gratuity": GratuityParams,
}


class RuleParamsError(ValueError):
    def __init__(self, errors: list[dict[str, Any]]):
        super().__init__("Invalid rule parameters")
        self.errors = errors


def parse_params(kind: str, params: dict[str, Any]) -> Any:
    if kind not in SCHEMAS:
        raise RuleParamsError([{"loc": ["kind"], "msg": f"unknown kind {kind!r}"}])
    try:
        return SCHEMAS[kind].model_validate(params)
    except ValidationError as exc:
        raise RuleParamsError(
            [{"loc": [str(x) for x in e["loc"]], "msg": e["msg"]} for e in exc.errors(include_url=False)]
        ) from None


def dump_params(model: BaseModel) -> dict[str, Any]:
    return model.model_dump(mode="json")
