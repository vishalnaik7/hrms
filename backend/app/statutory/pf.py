"""EPF, EPS, EDLI and administrative charges for one employee and one wage month.

The month can be covered by more than one approved rule version (the EPF wage ceiling changed on
17 Sept 2026). Each version covers a *slice* of calendar days. Following the EPFO worked example
for September 2026, each slice gets the month's earned PF wages and the ceiling in proportion to
its calendar days (wages × days ÷ days in month), and contributions are the sum over slices:

- membership per slice: ``member`` always; ``excluded`` never; ``auto`` when the contractual
  monthly PF wage is within that slice's ceiling;
- EPF wages: earned wages, capped at the slice ceiling unless the employee contributes on actual
  (higher) wages;
- EPS wages: earned wages capped at the ceiling, for EPS members only (``auto``: within the ceiling
  and below the EPS age limit); the employer's EPS share comes out of the employer rate;
- employer EPF share = employer rate × EPF wages − EPS share (rounded EPS taken first, so the two
  always add up to the rounded employer total);
- EDLI and administrative charges on the EPF wages (or capped wages, as the rule says). The
  administrative-charge minimum is per establishment and month, applied in the run summary.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal
from typing import Any, Literal

from app.statutory.common import ZERO, age_on, pct, to_paise, to_rupee
from app.statutory.rules import PFParams


@dataclass(frozen=True)
class RuleSlice:
    start: date
    end: date
    params: PFParams
    rule_id: str = ""


@dataclass(frozen=True)
class PFProfile:
    status: Literal["auto", "member", "excluded"] = "auto"
    eps: Literal["auto", "yes", "no"] = "auto"
    on_actual_wages: bool = False  # contributes on wages above the ceiling (by option)
    vpf_percent: Decimal = ZERO
    date_of_birth: date | None = None


@dataclass
class PFResult:
    member: bool
    epf_wages: Decimal
    eps_wages: Decimal
    edli_wages: Decimal
    employee: Decimal
    vpf: Decimal
    employer_epf: Decimal
    employer_eps: Decimal
    edli: Decimal
    admin: Decimal
    slices: list[dict[str, str]] = field(default_factory=list)
    messages: list[dict[str, str]] = field(default_factory=list)

    @property
    def employer_total(self) -> Decimal:
        return self.employer_epf + self.employer_eps


def calculate(
    *,
    period_start: date,
    period_end: date,
    contractual_wage: Decimal,
    earned_wage: Decimal,
    slices: list[RuleSlice],
    profile: PFProfile,
) -> PFResult:
    days_in_period = Decimal((period_end - period_start).days + 1)
    covered = sum(((s.end - s.start).days + 1 for s in slices), 0)
    messages: list[dict[str, str]] = []
    if covered != int(days_in_period):
        messages.append(
            {
                "level": "error",
                "code": "pf_rule_missing",
                "message": "No approved PF rule version covers every day of this period",
            }
        )
    epf_w = eps_w = edli_w = ee = vpf = er = eps = edli = admin = ZERO
    member_any = False
    rounding = slices[-1].params.rounding if slices else "rupee"
    detail: list[dict[str, str]] = []
    for s in slices:
        p = s.params
        f = Decimal((s.end - s.start).days + 1) / days_in_period
        wage, ceiling = earned_wage * f, p.wage_ceiling * f
        member = profile.status == "member" or (profile.status == "auto" and contractual_wage <= p.wage_ceiling)
        if not member:
            detail.append({"from": s.start.isoformat(), "to": s.end.isoformat(), "member": "no", "rule": s.rule_id})
            continue
        member_any = True
        age = age_on(profile.date_of_birth, s.start)
        eps_member = profile.eps == "yes" or (
            profile.eps == "auto" and contractual_wage <= p.wage_ceiling and (age is None or age < p.eps_age_limit)
        )
        if profile.eps == "yes" and age is not None and age >= p.eps_age_limit:
            eps_member = False
        epf_s = wage if profile.on_actual_wages else min(wage, ceiling)
        eps_s = min(wage, ceiling) if eps_member else ZERO
        edli_s = min(epf_s, ceiling) if p.edli_on_ceiling_only else epf_s
        epf_w, eps_w, edli_w = epf_w + epf_s, eps_w + eps_s, edli_w + edli_s
        ee += pct(epf_s, p.employee_rate)
        vpf += pct(epf_s, profile.vpf_percent)
        er += pct(epf_s, p.employer_rate)
        eps += pct(eps_s, p.eps_rate)
        edli += pct(edli_s, p.edli_rate)
        admin += pct(epf_s, p.admin_rate)
        detail.append(
            {
                "from": s.start.isoformat(),
                "to": (s.end).isoformat(),
                "member": "yes",
                "eps_member": "yes" if eps_member else "no",
                "ceiling": str(to_paise(ceiling)),
                "epf_wages": str(to_paise(epf_s)),
                "eps_wages": str(to_paise(eps_s)),
                "rule": s.rule_id,
            }
        )
    rnd = to_rupee if rounding == "rupee" else to_paise
    ee_r, eps_r, er_r = rnd(ee), rnd(eps), rnd(er)
    if profile.vpf_percent and not member_any:
        messages.append({"level": "warning", "code": "vpf_not_member", "message": "VPF ignored: not a PF member"})
    if slices and not member_any and profile.status == "auto":
        messages.append(
            {
                "level": "info",
                "code": "pf_not_member_above_ceiling",
                "message": "PF not deducted: PF wages are above the ceiling and the statutory profile does not "
                "record PF membership. If the employee is (or was) a PF member, set PF status to member.",
            }
        )
    return PFResult(
        member=member_any,
        epf_wages=to_paise(epf_w),
        eps_wages=to_paise(eps_w),
        edli_wages=to_paise(edli_w),
        employee=ee_r,
        vpf=rnd(vpf),
        employer_epf=er_r - eps_r,
        employer_eps=eps_r,
        edli=rnd(edli),
        admin=rnd(admin),
        slices=detail,
        messages=messages,
    )


Slice = tuple[date, date, Any, str]


def slices_for(
    period_start: date, period_end: date, versions: list[tuple[date, date | None, object, str]]
) -> list[Slice]:
    """Cut [period_start, period_end] by rule versions given as (effective_from, effective_until,
    params, id), sorted by effective_from. Days no version covers are left out (the calculators
    report them as missing)."""
    out: list[Slice] = []
    for start, until, params, rid in versions:
        lo = max(start, period_start)
        hi = min(until or period_end, period_end)
        if lo <= hi:
            out.append((lo, hi, params, rid))
    out.sort(key=lambda x: x[0])
    # Overlaps are refused when versions are approved; trim defensively so a day counts once.
    trimmed: list[Slice] = []
    for lo, hi, params, rid in out:
        if trimmed and lo <= trimmed[-1][1]:
            lo = trimmed[-1][1] + timedelta(days=1)
        if lo <= hi:
            trimmed.append((lo, hi, params, rid))
    return trimmed
