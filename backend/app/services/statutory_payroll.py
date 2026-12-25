"""Statutory deductions inside a payroll run (Phase 2, ``statutory_mode = "calculated"``).

Runs after the existing engine (``payroll_engine.calculate``) has produced the employee's earnings
and other deductions for the month. Sequence per employee:

1. wage bases from the month's earning lines, by the ``statutory_bases`` tags of their pay
   components and adjustments (overtime counts for ESI when the ESI rule says so);
2. contractual monthly rates from the salary configuration (for PF/ESI coverage and TDS projection);
3. PF → ESI → professional tax → LWF → TDS, each from approved rule versions only;
4. employee shares become deduction lines; employer shares go to ``employer_contributions`` and
   never reduce net pay; net = gross − employee deductions.

Missing approved rules: PF/ESI for tagged wages and income tax for the year are **errors** (the run
cannot be approved), PT/LWF for the employee's state are **warnings** (a state may levy none).
Data is loaded once per run and once per chunk of employees, never per employee.
"""

import json
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Numeric, cast, exists, func, select
from sqlalchemy.orm import Session

from app.models import (
    Employee,
    EmployeeStatutoryProfile,
    Location,
    PayComponent,
    PayrollAdjustment,
    PayrollPeriod,
    PayrollRun,
    PayrollSettings,
    SalaryComponentLine,
    SalaryConfiguration,
    StatutoryContribution,
    StatutoryRuleSet,
    TaxDeclaration,
    TaxDeclarationItem,
    TaxDeclarationLine,
)
from app.models.payroll import RunStatus
from app.services.payroll_engine import ComponentLine, PayInputs, PayResult, monthly_amounts
from app.statutory import esi, income_tax, lwf, pf, pt
from app.statutory.common import ZERO, age_on, to_paise
from app.statutory.rules import STATES, parse_params

STATUTORY_VERSION = "26.12-1"  # run calc_version is String(20): "2026.10-1+st26.12-1"
LOCKED = (RunStatus.APPROVED, RunStatus.PAYMENT_PROCESSING, RunStatus.PAID)
STATE_BY_NAME = {name.lower(): code for code, name in STATES.items()}


def state_of(text: str | None) -> str | None:
    if not text:
        return None
    t = text.strip()
    return t.upper() if t.upper() in STATES else STATE_BY_NAME.get(t.lower())


@dataclass
class Version:
    start: date
    end: date | None
    params: Any
    id: str
    version: int


@dataclass
class RunContext:
    tenant_id: uuid.UUID
    period: PayrollPeriod
    settings: PayrollSettings
    fy: str
    tags: dict[str, set[str]]
    taxable: dict[str, bool]
    pf_versions: list[Version]
    esi_versions: list[Version]
    pt_versions: dict[str, list[Version]]
    lwf_versions: dict[str, list[Version]]
    tax_rule: Version | None
    location_state: dict[uuid.UUID, str | None]

    def rules_snapshot(self) -> list[str]:
        vs = [*self.pf_versions, *self.esi_versions, *(v for x in self.pt_versions.values() for v in x)]
        vs += [v for x in self.lwf_versions.values() for v in x]
        if self.tax_rule:
            vs.append(self.tax_rule)
        return sorted(f"{v.id}:{v.version}" for v in vs)


def _versions(rows: list[StatutoryRuleSet]) -> list[Version]:
    return [
        Version(r.effective_from, r.effective_until, parse_params(r.kind, r.params), str(r.id), r.version) for r in rows
    ]


def load_run_context(db: Session, tenant_id: uuid.UUID, period: PayrollPeriod, settings: PayrollSettings) -> RunContext:
    from app.services.statutory_rules_service import approved_versions  # noqa: PLC0415

    start, end = period.start_date, period.end_date
    fy = income_tax.financial_year(start.year, start.month)
    comps = db.execute(
        select(PayComponent.code, PayComponent.statutory_bases, PayComponent.taxable).where(
            PayComponent.tenant_id == tenant_id
        )
    ).all()
    by_state: dict[str, dict[str, list[Version]]] = {"pt": defaultdict(list), "lwf": defaultdict(list)}
    for kind in ("pt", "lwf"):
        for r in approved_versions(db, tenant_id, kind, start, end):
            by_state[kind][r.jurisdiction].extend(_versions([r]))
    tax = db.scalar(
        select(StatutoryRuleSet).where(
            StatutoryRuleSet.tenant_id == tenant_id,
            StatutoryRuleSet.kind == "income_tax",
            StatutoryRuleSet.status == "approved",
            StatutoryRuleSet.financial_year == fy,
        )
    )
    locations = db.execute(select(Location.id, Location.region).where(Location.tenant_id == tenant_id)).all()
    return RunContext(
        tenant_id=tenant_id,
        period=period,
        settings=settings,
        fy=fy,
        tags={c: set(b or []) for c, b, _ in comps},
        taxable={c: bool(t) for c, _, t in comps},
        pf_versions=_versions(approved_versions(db, tenant_id, "pf", start, end)),
        esi_versions=_versions(approved_versions(db, tenant_id, "esi", start, end)),
        pt_versions=dict(by_state["pt"]),
        lwf_versions=dict(by_state["lwf"]),
        tax_rule=_versions([tax])[0] if tax else None,
        location_state={lid: state_of(region) for lid, region in locations},
    )


@dataclass
class Declared:
    regime: str | None
    status: str
    sections: dict[str, Decimal]
    rent_annual: Decimal
    rent_metro: bool | None
    home_loan_interest: Decimal
    previous_salary: Decimal
    previous_tds: Decimal
    previous_pt: Decimal


@dataclass
class ChunkData:
    profiles: dict[uuid.UUID, EmployeeStatutoryProfile]
    ytd: dict[uuid.UUID, dict[str, Decimal]]
    declared: dict[uuid.UUID, Declared]
    configs: dict[uuid.UUID, list[tuple[date, tuple[ComponentLine, ...]]]]
    adjustments: dict[str, tuple[set[str], bool]]


def _fy_months(fy: str, frm: str, to: str) -> int:
    """Months of [frm, to] (YYYY-MM) inside the April–March year ``fy``."""
    start, end = date(int(fy[:4]), 4, 1), date(int(fy[:4]) + 1, 3, 1)
    a = max(date(int(frm[:4]), int(frm[5:7]), 1), start)
    b = min(date(int(to[:4]), int(to[5:7]), 1), end)
    return max(0, (b.year - a.year) * 12 + b.month - a.month + 1)


def load_chunk(db: Session, rc: RunContext, emp_ids: list[uuid.UUID]) -> ChunkData:
    t = rc.tenant_id
    profiles = {
        p.employee_id: p
        for p in db.scalars(
            select(EmployeeStatutoryProfile).where(
                EmployeeStatutoryProfile.tenant_id == t, EmployeeStatutoryProfile.employee_id.in_(emp_ids)
            )
        )
    }
    ytd: dict[uuid.UUID, dict[str, Decimal]] = defaultdict(dict)
    sc = StatutoryContribution
    rows = db.execute(
        select(
            sc.employee_id,
            sc.kind,
            func.sum(sc.employee_amount),
            func.sum(sc.wage_base),
            func.sum(cast(sc.details["basic_da"].astext, Numeric)),
            func.sum(cast(sc.details["hra"].astext, Numeric)),
        )
        .join(PayrollRun, PayrollRun.id == sc.run_id)
        .where(
            sc.tenant_id == t,
            sc.employee_id.in_(emp_ids),
            sc.financial_year == rc.fy,
            sc.period_id != rc.period.id,
            PayrollRun.status.in_(LOCKED),
        )
        .group_by(sc.employee_id, sc.kind)
    ).all()
    for emp_id, kind, amount, base, basic_da, hra in rows:
        ytd[emp_id][kind] = Decimal(amount or 0)
        if kind == "tds":
            ytd[emp_id]["taxable"] = Decimal(base or 0)
            ytd[emp_id]["basic_da"] = Decimal(basic_da or 0)
            ytd[emp_id]["hra"] = Decimal(hra or 0)

    declared: dict[uuid.UUID, Declared] = {}
    decls = db.scalars(
        select(TaxDeclaration).where(
            TaxDeclaration.tenant_id == t,
            TaxDeclaration.employee_id.in_(emp_ids),
            TaxDeclaration.financial_year == rc.fy,
        )
    ).all()
    approved_lines: dict[uuid.UUID, dict[str, Decimal]] = defaultdict(lambda: defaultdict(Decimal))
    if decls:
        for decl_id, section, amount in db.execute(
            select(TaxDeclarationLine.declaration_id, TaxDeclarationItem.section, TaxDeclarationLine.approved_amount)
            .join(TaxDeclarationItem, TaxDeclarationItem.id == TaxDeclarationLine.item_id)
            .where(
                TaxDeclarationLine.declaration_id.in_([d.id for d in decls]),
                TaxDeclarationItem.section.is_not(None),
                TaxDeclarationLine.approved_amount.is_not(None),
            )
        ).all():
            approved_lines[decl_id][section] += Decimal(amount)
    for d in decls:
        approved = d.status == "approved"
        rent = d.rent or []
        prev = (d.previous_employer or {}) if approved else {}
        declared[d.employee_id] = Declared(
            regime=d.regime if d.status != "draft" else None,
            status=d.status,
            sections=dict(approved_lines[d.id]) if approved else {},
            rent_annual=sum(
                (Decimal(str(r["monthly_rent"])) * _fy_months(rc.fy, r["from"], r["to"]) for r in rent), ZERO
            )
            if approved
            else ZERO,
            rent_metro=any(r.get("metro") for r in rent) if approved and rent else None,
            home_loan_interest=Decimal(str((d.home_loan or {}).get("annual_interest") or 0)) if approved else ZERO,
            previous_salary=Decimal(str(prev.get("salary") or 0)),
            previous_tds=Decimal(str(prev.get("tds") or 0)),
            previous_pt=Decimal(str(prev.get("professional_tax") or 0)),
        )

    configs: dict[uuid.UUID, list[tuple[date, tuple[ComponentLine, ...]]]] = defaultdict(list)
    cfg_rows = db.execute(
        select(SalaryConfiguration.employee_id, SalaryConfiguration.effective_from, SalaryComponentLine, PayComponent)
        .join(SalaryComponentLine, SalaryComponentLine.salary_configuration_id == SalaryConfiguration.id)
        .join(PayComponent, PayComponent.id == SalaryComponentLine.component_id)
        .where(
            SalaryConfiguration.tenant_id == t,
            SalaryConfiguration.employee_id.in_(emp_ids),
            SalaryConfiguration.effective_from <= rc.period.end_date,
        )
        .order_by(SalaryConfiguration.employee_id, SalaryConfiguration.effective_from)
    ).all()
    grouped: dict[tuple[uuid.UUID, date], list[ComponentLine]] = defaultdict(list)
    for emp_id, eff, ln, c in cfg_rows:
        grouped[(emp_id, eff)].append(
            ComponentLine(
                code=c.code,
                name=c.name,
                kind=c.kind,
                calculation=c.calculation,
                amount=ln.amount,
                percent=ln.percent,
                prorated=c.prorated,
                is_basic=c.is_basic,
                is_statutory=c.is_statutory,
                order=c.display_order,
            )
        )
    for (emp_id, eff), lines in sorted(grouped.items(), key=lambda kv: (str(kv[0][0]), kv[0][1])):
        configs[emp_id].append((eff, tuple(lines)))

    adjustments = {
        str(a_id): (set(bases or []), bool(taxable))
        for a_id, bases, taxable in db.execute(
            select(PayrollAdjustment.id, PayrollAdjustment.statutory_bases, PayrollAdjustment.taxable).where(
                PayrollAdjustment.tenant_id == t,
                PayrollAdjustment.employee_id.in_(emp_ids),
                PayrollAdjustment.period_id == rc.period.id,
            )
        ).all()
    }
    return ChunkData(profiles, dict(ytd), declared, dict(configs), adjustments)


@dataclass
class Applied:
    employer: list[dict[str, Any]] = field(default_factory=list)
    statutory: dict[str, Any] = field(default_factory=dict)
    contributions: list[dict[str, Any]] = field(default_factory=list)
    snapshot: dict[str, Any] = field(default_factory=dict)


def _rates(lines: tuple[ComponentLine, ...], rc: RunContext) -> dict[str, Decimal]:
    monthly, _ = monthly_amounts(lines)
    out: dict[str, Decimal] = defaultdict(Decimal)
    kinds = {ln.code: ln.kind for ln in lines}
    for code, amount in monthly.items():
        if kinds.get(code) != "earning":
            continue
        for b in rc.tags.get(code, ()):
            out[b] += amount
        if rc.taxable.get(code, True):
            out["taxable"] += amount
    return out


def _config_on(chunk: ChunkData, emp_id: uuid.UUID, day: date) -> tuple[ComponentLine, ...] | None:
    chosen = None
    for eff, lines in chunk.configs.get(emp_id, []):
        if eff <= day:
            chosen = lines
    return chosen


def _covering(versions: list[Version], day: date) -> Version | None:
    return next((v for v in versions if v.start <= day and (v.end is None or v.end >= day)), None)


def apply(
    rc: RunContext,
    chunk: ChunkData,
    emp: Employee,
    inputs: PayInputs,
    result: PayResult,
    *,
    final_month: bool = False,
) -> Applied:
    """``final_month`` (Phase 3): employment ends in or before this period, so no salary is projected
    for later months and the balance of the year's tax is deducted now."""
    out = Applied()
    msgs: list[dict[str, str]] = []
    period = rc.period
    month = period.start_date.month
    profile = chunk.profiles.get(emp.id)

    # 1. Earned wage bases from this month's lines.
    earned: dict[str, Decimal] = defaultdict(Decimal)
    overtime = ZERO
    for ln in result.lines:
        if ln["kind"] != "earning":
            continue
        amount = Decimal(ln["amount"])
        if ln["code"] == "OVERTIME":
            overtime += amount
            earned["taxable"] += amount
            continue
        if ln.get("adjustment_id"):
            bases, taxable = chunk.adjustments.get(ln["adjustment_id"], (set(), True))
        else:
            bases, taxable = rc.tags.get(ln["code"], set()), rc.taxable.get(ln["code"], True)
        for b in bases:
            earned[b] += amount
        if taxable:
            earned["taxable"] += amount

    # 2. Contractual monthly rates (last configuration in force this period).
    rates = _rates(inputs.segments[-1].lines, rc) if inputs.segments else defaultdict(Decimal)

    deductions: list[dict[str, Any]] = []

    def deduct(code: str, name: str, amount: Decimal, basis: str) -> None:
        if amount > 0:
            deductions.append(
                {"code": code, "name": name, "kind": "deduction", "amount": str(to_paise(amount)), "basis": basis}
            )

    def employer(code: str, name: str, amount: Decimal) -> None:
        if amount > 0:
            out.employer.append({"code": code, "name": name, "amount": str(to_paise(amount))})

    def contribution(
        kind: str, jurisdiction: str, base: Decimal, ee: Decimal, er: Decimal, details: dict, ids: list[str]
    ) -> None:
        out.contributions.append(
            {
                "kind": kind,
                "jurisdiction": jurisdiction,
                "wage_base": to_paise(base),
                "employee_amount": to_paise(ee),
                "employer_amount": to_paise(er),
                "details": details,
                "rule_set_ids": ids,
            }
        )

    # 3. PF.
    pf_status = profile.pf_status if profile else "auto"
    pf_ee = ZERO
    if (rates["pf"] > 0 or earned["pf"] > 0) and pf_status != "excluded":
        cut = pf.slices_for(
            period.start_date, period.end_date, [(v.start, v.end, v.params, v.id) for v in rc.pf_versions]
        )
        if not cut:
            msgs.append(
                {
                    "level": "error",
                    "code": "pf_rule_missing",
                    "message": "No approved PF rule version covers this period",
                }
            )
        else:
            r = pf.calculate(
                period_start=period.start_date,
                period_end=period.end_date,
                contractual_wage=rates["pf"],
                earned_wage=earned["pf"],
                slices=[pf.RuleSlice(lo, hi, params, rid) for lo, hi, params, rid in cut],
                profile=pf.PFProfile(
                    status=pf_status,  # type: ignore[arg-type]
                    eps=(profile.eps if profile else "auto"),  # type: ignore[arg-type]
                    on_actual_wages=bool(profile and profile.pf_on_actual_wages),
                    vpf_percent=Decimal(profile.vpf_percent) if profile else ZERO,
                    date_of_birth=emp.date_of_birth,
                ),
            )
            msgs.extend(r.messages)
            if r.member:
                pf_ee = r.employee + r.vpf
                deduct("PF_EE", "Provident fund (employee)", r.employee, f"12 % of PF wages {r.epf_wages}")
                deduct("VPF", "Voluntary provident fund", r.vpf, "voluntary contribution")
                employer("PF_ER_EPF", "Employer PF (EPF)", r.employer_epf)
                employer("PF_ER_EPS", "Employer pension (EPS)", r.employer_eps)
                employer("PF_EDLI", "EDLI", r.edli)
                employer("PF_ADMIN", "PF administrative charges", r.admin)
                details: dict[str, Any] = {
                    "epf_wages": str(r.epf_wages),
                    "eps_wages": str(r.eps_wages),
                    "edli_wages": str(r.edli_wages),
                    "employee": str(r.employee),
                    "vpf": str(r.vpf),
                    "employer_epf": str(r.employer_epf),
                    "employer_eps": str(r.employer_eps),
                    "edli": str(r.edli),
                    "admin": str(r.admin),
                    "slices": r.slices,
                    "contractual_wage": str(to_paise(rates["pf"])),
                }
                contribution(
                    "pf", "IN", r.epf_wages, pf_ee, r.employer_total, details, [s.rule_id for s in cut_slices(cut)]
                )
                out.statutory["pf"] = details

    # 4. ESI.
    esi_status = profile.esi_status if profile else "auto"
    if (rates["esi"] > 0 or earned["esi"] > 0) and esi_status != "exempt":
        v = _covering(rc.esi_versions, period.start_date)
        if v is None:
            msgs.append(
                {
                    "level": "error",
                    "code": "esi_rule_missing",
                    "message": "No approved ESI rule version covers this period",
                }
            )
        else:
            cp_start, _ = esi.contribution_period(v.params, period.start_date)
            at = max(cp_start, emp.date_of_joining)
            lines_at = _config_on(chunk, emp.id, at)
            coverage = _rates(lines_at, rc)["esi"] if lines_at else rates["esi"]
            r_esi = esi.calculate(
                params=v.params,
                period_start=period.start_date,
                coverage_wage_rate=coverage,
                wages=earned["esi"],
                overtime=overtime,
                payable_days=result.payable_days,
                profile=esi.ESIProfile(status=esi_status, disability=bool(profile and profile.esi_disability)),  # type: ignore[arg-type]
            )
            msgs.extend(r_esi.messages)
            if r_esi.covered:
                deduct("ESI_EE", "ESI (employee)", r_esi.employee, f"on ESI wages {r_esi.wages}")
                employer("ESI_ER", "Employer ESI", r_esi.employer)
                details = {
                    "wages": str(r_esi.wages),
                    "coverage_wage_rate": str(to_paise(coverage)),
                    "contribution_period": r_esi.contribution_period,
                    "employee": str(r_esi.employee),
                    "employer": str(r_esi.employer),
                }
                contribution("esi", "IN", r_esi.wages, r_esi.employee, r_esi.employer, details, [v.id])
                out.statutory["esi"] = details

    # 5./6. State levies.
    state = (
        (profile.work_state if profile and profile.work_state else None)
        or (rc.location_state.get(emp.location_id) if emp.location_id else None)
        or rc.settings.default_work_state
    )
    pt_amount = ZERO
    if earned["pt"] > 0 and not (profile and profile.pt_exempt):
        if state is None:
            msgs.append(
                {"level": "warning", "code": "pt_no_state", "message": "No work state: professional tax not calculated"}
            )
        else:
            v = _covering(rc.pt_versions.get(state, []), period.start_date)
            if v is None:
                msgs.append(
                    {
                        "level": "warning",
                        "code": "pt_rule_missing",
                        "message": f"No approved professional tax rule for {STATES.get(state, state)}: none deducted",
                    }
                )
            else:
                r_pt = pt.calculate(
                    params=v.params,
                    wages=earned["pt"],
                    month=month,
                    gender=emp.gender.value if emp.gender else None,
                    year_to_date=chunk.ytd.get(emp.id, {}).get("pt", ZERO),
                )
                msgs.extend(r_pt.messages)
                pt_amount = r_pt.amount
                deduct("PT", f"Professional tax ({state})", r_pt.amount, r_pt.slab or "")
                if r_pt.amount > 0 or r_pt.slab:
                    contribution("pt", state, earned["pt"], r_pt.amount, ZERO, {"slab": r_pt.slab}, [v.id])
                    out.statutory["pt"] = {"state": state, "amount": str(r_pt.amount), "slab": r_pt.slab}
    if earned["lwf"] > 0 and state and not (profile and profile.lwf_exempt):
        v = _covering(rc.lwf_versions.get(state, []), period.start_date)
        if v is None:
            if month in _any_lwf_months(rc):
                msgs.append(
                    {
                        "level": "warning",
                        "code": "lwf_rule_missing",
                        "message": f"No approved LWF rule for {STATES.get(state, state)}",
                    }
                )
        else:
            r_lwf = lwf.calculate(params=v.params, wages=earned["lwf"], month=month)
            if r_lwf.applies:
                deduct("LWF_EE", f"Labour welfare fund ({state})", r_lwf.employee, "state LWF")
                employer("LWF_ER", f"Employer LWF ({state})", r_lwf.employer)
                contribution("lwf", state, earned["lwf"], r_lwf.employee, r_lwf.employer, {}, [v.id])
                out.statutory["lwf"] = {
                    "state": state,
                    "employee": str(r_lwf.employee),
                    "employer": str(r_lwf.employer),
                }

    # 7. TDS.
    tds_amount = ZERO
    if rc.tax_rule is None:
        msgs.append(
            {
                "level": "error",
                "code": "tax_rule_missing",
                "message": f"No approved income-tax rule for financial year {rc.fy}: TDS cannot be calculated. "
                "A compliance approver must approve the year's rule (it is never assumed from another year).",
            }
        )
    else:
        params = rc.tax_rule.params
        decl = chunk.declared.get(emp.id)
        wanted = (decl.regime if decl and decl.regime else None) or (profile.tax_regime if profile else None)
        regime: str = wanted if wanted and wanted in params.regimes else params.default_regime
        ytd = chunk.ytd.get(emp.id, {})
        left = 1 if final_month else income_tax.months_remaining(month)
        later = left - 1
        salary = ytd.get("taxable", ZERO) + earned["taxable"] + rates["taxable"] * later
        basic_da = ytd.get("basic_da", ZERO) + earned["basic_da"] + rates["basic_da"] * later
        hra = ytd.get("hra", ZERO) + earned["hra"] + rates["hra"] * later
        sections = dict(decl.sections) if decl else {}
        if params.employee_pf_section:
            pf_year = ytd.get("pf", ZERO) + pf_ee * left
            sections[params.employee_pf_section] = sections.get(params.employee_pf_section, ZERO) + pf_year
        pt_year = ytd.get("pt", ZERO) + pt_amount * left + (decl.previous_pt if decl else ZERO)
        fy_end = date(int(rc.fy[:4]) + 1, 3, 31)
        inp = income_tax.AnnualInputs(
            regime=regime,
            salary=salary,
            previous_employer_salary=decl.previous_salary if decl else ZERO,
            basic_da=basic_da,
            hra_received=hra,
            rent_paid=decl.rent_annual if decl else ZERO,
            metro=decl.rent_metro if decl and decl.rent_metro is not None else bool(profile and profile.metro_city),
            professional_tax=pt_year,
            home_loan_interest=decl.home_loan_interest if decl else ZERO,
            deductions=sections,
            age=age_on(emp.date_of_birth, fy_end),
        )
        annual = income_tax.annual_tax(params, inp)
        tds_amount = income_tax.monthly_tds(
            annual=annual.total,
            deducted_so_far=ytd.get("tds", ZERO),
            previous_employer_tds=decl.previous_tds if decl else ZERO,
            months_remaining=left,
        )
        deduct("TDS", "Income tax (TDS)", tds_amount, f"{regime} regime, {rc.fy}")
        if final_month:
            msgs.append(
                {
                    "level": "info",
                    "code": "final_month_tds",
                    "message": "Employment ends in this period: no later salary is projected and the balance "
                    "of the year's tax is deducted now",
                }
            )
        if decl is None or decl.status != "approved":
            msgs.append(
                {
                    "level": "info",
                    "code": "tds_without_declaration",
                    "message": "No approved tax declaration: TDS uses no declared deductions",
                }
            )
        details = {
            "financial_year": rc.fy,
            "regime": regime,
            "legal_framework": params.legal_framework,
            "months_remaining": left,
            "final_month": final_month,
            "taxable_month": str(to_paise(earned["taxable"])),
            "basic_da": str(to_paise(earned["basic_da"])),
            "hra": str(to_paise(earned["hra"])),
            "projected_salary": str(to_paise(salary)),
            "tds_before": str(ytd.get("tds", ZERO)),
            "annual": annual.as_dict(),
        }
        contribution("tds", "IN", earned["taxable"], tds_amount, ZERO, details, [rc.tax_rule.id])
        out.statutory["tds"] = details
        msgs.extend(annual.messages)

    # 8. Merge into the result: employee deductions reduce net pay; employer shares do not.
    result.lines.extend(deductions)
    result.deductions += sum((Decimal(d["amount"]) for d in deductions), ZERO)
    result.net = result.gross - result.deductions
    result.messages = [m for m in result.messages if m["code"] != "negative_net"] + msgs
    if result.net < 0:
        result.messages.append({"level": "error", "code": "negative_net", "message": "Deductions exceed earnings"})
    levels = {m["level"] for m in result.messages}
    result.status = "error" if "error" in levels else ("warning" if "warning" in levels else "ok")
    out.statutory["state"] = state
    out.statutory["employer_total"] = str(sum((Decimal(e["amount"]) for e in out.employer), ZERO))
    out.snapshot = {
        "version": STATUTORY_VERSION,
        "rules": rc.rules_snapshot(),
        "state": state,
        "profile": {
            k: str(getattr(profile, k))
            for k in (
                "pf_status", "eps", "pf_on_actual_wages", "vpf_percent", "esi_status", "esi_disability",
                "work_state", "pt_exempt", "lwf_exempt", "tax_regime", "metro_city", "version",
            )
        }
        if profile
        else None,
        "ytd": {k: str(v) for k, v in sorted(chunk.ytd.get(emp.id, {}).items())},
        "declaration": _declared_snapshot(chunk.declared.get(emp.id)),
        "adjustment_tags": {
            a.id: sorted(chunk.adjustments.get(a.id, (set(), True))[0]) for a in inputs.adjustments
        },
        "tags": {
            code: sorted(rc.tags.get(code, ()))
            for code in sorted({ln.code for s in inputs.segments for ln in s.lines})
        },
    }  # fmt: skip
    return out


def cut_slices(cut: list) -> list[pf.RuleSlice]:
    return [pf.RuleSlice(lo, hi, params, rid) for lo, hi, params, rid in cut]


def _any_lwf_months(rc: RunContext) -> set[int]:
    # Only warn about a missing LWF rule in months when some state's LWF is due (or always, if none known).
    months = {m for vs in rc.lwf_versions.values() for v in vs for m in v.params.deduction_months}
    return months or set(range(1, 13))


def _declared_snapshot(d: Declared | None) -> dict[str, Any] | None:
    if d is None:
        return None
    return {
        "regime": d.regime,
        "status": d.status,
        "sections": {k: str(v) for k, v in sorted(d.sections.items())},
        "rent_annual": str(d.rent_annual),
        "home_loan_interest": str(d.home_loan_interest),
        "previous": [str(d.previous_salary), str(d.previous_tds), str(d.previous_pt)],
    }


def snapshot_hash(base_hash: str, snapshot: dict[str, Any]) -> str:
    import hashlib  # noqa: PLC0415

    payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(f"{STATUTORY_VERSION}|{base_hash}|{payload}".encode()).hexdigest()


def used_after(db: Session, rule: StatutoryRuleSet, day: date) -> bool:
    """Whether a locked (approved or paid) payroll used ``rule`` for a period ending after ``day``
    (for gratuity: whether an approved gratuity calculation used it for an exit after ``day``)."""
    if rule.kind == "gratuity":
        from app.models import GratuityCalculation  # noqa: PLC0415

        return bool(
            db.scalar(
                select(
                    exists().where(
                        GratuityCalculation.tenant_id == rule.tenant_id,
                        GratuityCalculation.rule_set_id == rule.id,
                        GratuityCalculation.status == "approved",
                        GratuityCalculation.service_end > day,
                    )
                )
            )
        )
    return bool(
        db.scalar(
            select(
                exists().where(
                    StatutoryContribution.tenant_id == rule.tenant_id,
                    StatutoryContribution.rule_set_ids.contains([str(rule.id)]),
                    PayrollRun.id == StatutoryContribution.run_id,
                    PayrollRun.status.in_(LOCKED),
                    PayrollPeriod.id == StatutoryContribution.period_id,
                    PayrollPeriod.end_date > day,
                )
            )
        )
    )
