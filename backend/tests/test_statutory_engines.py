"""Phase 2: the pure statutory calculators.

PF expectations are the EPFO's own worked examples (FAQ on the wage-ceiling revision, Sept 2026:
Q7 scenarios A–C for the split month, Q12/Q13 for full months). Maharashtra PT expectations follow
the official schedule (mahagst.gov.in, '1/4/2023 onwards'). Income-tax and LWF use **test fixture
parameters** (round numbers, deliberately not presented as any year's law); they test the
arithmetic, not the legal values.
"""

from datetime import date
from decimal import Decimal as D

import pytest

from app.statutory import esi, income_tax, lwf, pf, pt
from app.statutory.rules import RuleParamsError, parse_params
from app.statutory.templates import TEMPLATES, by_key

PF_OLD = parse_params("pf", by_key("pf-2014-09-01")["params"])
PF_NEW = parse_params("pf", by_key("pf-2026-09-17")["params"])
SEP_START, SEP_END = date(2026, 9, 1), date(2026, 9, 30)


def _sept(params_old=PF_OLD, params_new=PF_NEW):
    return [
        pf.RuleSlice(date(2026, 9, 1), date(2026, 9, 16), params_old, "old"),
        pf.RuleSlice(date(2026, 9, 17), date(2026, 9, 30), params_new, "new"),
    ]


def _paise(p):
    return p.model_copy(update={"rounding": "paise"})


def _sept_paise():
    return _sept(_paise(PF_OLD), _paise(PF_NEW))


class TestPFOfficialExamples:
    """EPFO FAQ Q7: wages ₹20,000, September 2026, ceiling ₹15,000 to 16 Sep and ₹25,000 from 17 Sep."""

    def run(self, profile):
        return pf.calculate(
            period_start=SEP_START,
            period_end=SEP_END,
            contractual_wage=D("20000"),
            earned_wage=D("20000"),
            slices=_sept_paise(),
            profile=profile,
        )

    def test_scenario_a_excluded_employee_becomes_member_on_17_sept(self):
        r = self.run(pf.PFProfile(status="auto", eps="auto"))
        assert r.epf_wages == D("9333.33") and r.eps_wages == D("9333.33")
        assert (r.employee, r.employer_epf, r.employer_eps) == (D("1120.00"), D("342.53"), D("777.47"))
        assert (r.edli, r.admin) == (D("46.67"), D("46.67"))
        assert r.employee + r.employer_epf + r.employer_eps + r.edli + r.admin == D("2333.34")

    def test_scenario_b_epf_member_on_actual_wages_joins_eps(self):
        r = self.run(pf.PFProfile(status="member", eps="auto", on_actual_wages=True))
        assert r.epf_wages == D("20000.00") and r.eps_wages == D("9333.33")
        assert (r.employee, r.employer_epf, r.employer_eps) == (D("2400.00"), D("1622.53"), D("777.47"))
        assert (r.edli, r.admin) == (D("100.00"), D("100.00"))
        assert r.employee + r.employer_total + r.edli + r.admin == D("5000.00")

    def test_scenario_c_member_capped_at_15000_moves_to_20000(self):
        r = self.run(pf.PFProfile(status="member", eps="yes"))
        assert r.epf_wages == D("17333.33") and r.eps_wages == D("17333.33")
        assert (r.employee, r.employer_epf, r.employer_eps) == (D("2080.00"), D("636.13"), D("1443.87"))
        assert (r.edli, r.admin) == (D("86.67"), D("86.67"))
        assert r.employee + r.employer_total + r.edli + r.admin == D("4333.34")

    @pytest.mark.parametrize(
        ("wage", "status", "ee", "eps", "er_epf", "edli"),
        [  # FAQ Q13 table, October 2026 onwards, nearest rupee
            ("10000", "auto", "1200", "833", "367", "50"),
            ("15000", "auto", "1800", "1250", "550", "75"),
            ("20000", "auto", "2400", "1666", "734", "100"),
            ("25000", "auto", "3000", "2083", "917", "125"),
            ("35000", "member", "3000", "0", "3000", "125"),
        ],
    )
    def test_full_month_table(self, wage, status, ee, eps, er_epf, edli):
        r = pf.calculate(
            period_start=date(2026, 10, 1),
            period_end=date(2026, 10, 31),
            contractual_wage=D(wage),
            earned_wage=D(wage),
            slices=[pf.RuleSlice(date(2026, 10, 1), date(2026, 10, 31), PF_NEW)],
            profile=pf.PFProfile(status=status),
        )
        assert (r.employee, r.employer_eps, r.employer_epf, r.edli, r.admin) == (
            D(ee),
            D(eps),
            D(er_epf),
            D(edli),
            D(edli),
        )


class TestPFRules:
    OCT = (date(2026, 10, 1), date(2026, 10, 31))

    def calc(self, wage="20000", earned=None, profile=None, slices=None):
        return pf.calculate(
            period_start=self.OCT[0],
            period_end=self.OCT[1],
            contractual_wage=D(wage),
            earned_wage=D(earned or wage),
            slices=slices if slices is not None else [pf.RuleSlice(*self.OCT, PF_NEW)],
            profile=profile or pf.PFProfile(),
        )

    def test_above_ceiling_auto_is_not_a_member(self):
        r = self.calc("30000")
        assert not r.member and r.employee == 0 and r.employer_total == 0

    def test_excluded_never_contributes(self):
        assert self.calc("10000", profile=pf.PFProfile(status="excluded")).employee == 0

    def test_joining_mid_month_uses_earned_wages(self):
        # Joined on the 17th: 15 of 31 days earned (the payroll engine prorates wages).
        r = self.calc("20000", earned="9677.42")
        assert r.employee == D("1161") and r.employer_eps == D("806")  # 12 % and 8.33 %, nearest rupee

    def test_eps_stops_at_58(self):
        r = self.calc("20000", profile=pf.PFProfile(date_of_birth=date(1968, 9, 30)))
        assert r.employer_eps == 0 and r.employer_epf == D("2400") and r.employee == D("2400")

    def test_eps_before_58(self):
        r = self.calc("20000", profile=pf.PFProfile(date_of_birth=date(1968, 10, 2)))
        assert r.employer_eps == D("1666")

    def test_vpf_on_epf_wages(self):
        r = self.calc("20000", profile=pf.PFProfile(vpf_percent=D("5")))
        assert r.vpf == D("1000")

    def test_salary_revision_mid_month_is_already_in_earned_wages(self):
        # 10 days at ₹18,000 and 21 days at ₹24,000 → earned PF wages from the payroll engine.
        earned = D("18000") * 10 / 31 + D("24000") * 21 / 31
        r = self.calc("24000", earned=str(earned.quantize(D("0.01"))))
        assert r.epf_wages == D("22064.52") and r.employee == D("2648")

    def test_missing_rule_for_part_of_month_is_an_error(self):
        r = self.calc(slices=[pf.RuleSlice(date(2026, 10, 1), date(2026, 10, 20), PF_NEW)])
        assert any(m["code"] == "pf_rule_missing" and m["level"] == "error" for m in r.messages)

    def test_slices_for_cuts_the_period_by_versions(self):
        cut = pf.slices_for(
            SEP_START,
            SEP_END,
            [(date(2014, 9, 1), date(2026, 9, 16), "a", "1"), (date(2026, 9, 17), None, "b", "2")],
        )
        assert [(lo.day, hi.day, p) for lo, hi, p, _ in cut] == [(1, 16, "a"), (17, 30, "b")]

    def test_invalid_params_are_refused(self):
        with pytest.raises(RuleParamsError):
            parse_params("pf", {**by_key("pf-2026-09-17")["params"], "eps_rate": "13"})
        with pytest.raises(RuleParamsError):
            parse_params("pf", {**by_key("pf-2026-09-17")["params"], "surprise": 1})

    def test_every_template_validates(self):
        for t in TEMPLATES:
            parse_params(t["kind"], t["params"])
            assert t["sources"] and all(s["url"].startswith("https://") for s in t["sources"])


ESI = parse_params("esi", by_key("esi-2019-07-01")["params"])


class TestESI:
    def calc(self, rate="18000", wages=None, ot="0", days="31", profile=None, start=date(2026, 10, 1)):
        return esi.calculate(
            params=ESI,
            period_start=start,
            coverage_wage_rate=D(rate),
            wages=D(wages or rate),
            overtime=D(ot),
            payable_days=D(days),
            profile=profile or esi.ESIProfile(),
        )

    def test_eligible_employee(self):
        r = self.calc("18000")
        assert r.covered and r.employee == D("135") and r.employer == D("585")

    def test_rounds_up_to_the_rupee(self):
        r = self.calc("18100")  # 135.75 and 588.25
        assert (r.employee, r.employer) == (D("136"), D("589"))

    def test_above_ceiling_not_covered(self):
        assert not self.calc("21001").covered

    def test_disability_ceiling(self):
        assert self.calc("24000", profile=esi.ESIProfile(disability=True)).covered

    def test_coverage_decided_by_rate_at_period_start_even_after_increase(self):
        # Covered at the start of the contribution period; this month's wages are above the ceiling.
        r = self.calc("20000", wages="23000")
        assert r.covered and r.employee == D("173")  # 172.50 rounded up

    def test_overtime_is_wage(self):
        assert self.calc("18000", ot="1000").wages == D("19000.00")

    def test_unpaid_leave_reduces_wages_and_low_daily_wage_exempts_employee(self):
        r = self.calc("8000", wages="3000", days="20")  # ₹150 a day
        assert r.employee == 0 and r.employer == D("98")  # 97.50 up

    def test_joining_and_exit_use_earned_wages(self):
        r = self.calc("18000", wages="9000", days="15")
        assert (r.employee, r.employer) == (D("68"), D("293"))  # 67.50 and 292.50 up

    def test_contribution_periods(self):
        assert esi.contribution_period(ESI, date(2026, 9, 30)) == (date(2026, 4, 1), date(2026, 9, 30))
        assert esi.contribution_period(ESI, date(2027, 2, 1)) == (date(2026, 10, 1), date(2027, 3, 31))
        assert esi.contribution_period(ESI, date(2026, 10, 1)) == (date(2026, 10, 1), date(2027, 3, 31))


MH = parse_params("pt", by_key("pt-mh-2023-04-01")["params"])


class TestProfessionalTax:
    @pytest.mark.parametrize(
        ("gender", "wages", "month", "expected"),
        [
            ("male", "7500", 5, "0"),
            ("male", "7501", 5, "175"),
            ("male", "10000", 5, "175"),
            ("male", "10001", 5, "200"),
            ("male", "50000", 2, "300"),
            ("female", "25000", 5, "0"),
            ("female", "25001", 5, "200"),
            ("female", "25001", 2, "300"),
            ("female", "9000", 2, "0"),
        ],
    )
    def test_maharashtra_schedule(self, gender, wages, month, expected):
        r = pt.calculate(params=MH, wages=D(wages), month=month, gender=gender, year_to_date=D("0"))
        assert r.amount == D(expected)

    def test_maharashtra_year_totals_2500(self):
        total = D("0")
        for month in (4, 5, 6, 7, 8, 9, 10, 11, 12, 1, 2, 3):
            total += pt.calculate(params=MH, wages=D("40000"), month=month, gender="male", year_to_date=total).amount
        assert total == D("2500")

    def test_annual_cap_limits_the_last_month(self):
        r = pt.calculate(params=MH, wages=D("40000"), month=3, gender="male", year_to_date=D("2400"))
        assert r.amount == D("100")

    def test_gender_required_when_slabs_depend_on_it(self):
        r = pt.calculate(params=MH, wages=D("40000"), month=5, gender="non_binary", year_to_date=D("0"))
        assert r.amount == 0 and r.messages[0]["level"] == "error"

    def test_half_yearly_state_deducts_only_in_its_months(self):
        fixture = parse_params(
            "pt",
            {"deduction_months": [9, 3], "slabs": [{"above": "0", "up_to": None, "amount": "1000"}]},
        )
        assert pt.calculate(params=fixture, wages=D("30000"), month=8, gender=None, year_to_date=D("0")).amount == 0
        assert pt.calculate(params=fixture, wages=D("30000"), month=9, gender=None, year_to_date=D("0")).amount == 1000


class TestLWF:
    FIX = parse_params(
        "lwf",
        {"deduction_months": [6, 12], "employee_amount": "12", "employer_amount": "36", "max_wage": "30000"},
    )

    def test_only_in_contribution_months(self):
        assert lwf.calculate(params=self.FIX, wages=D("20000"), month=7).employee == 0
        r = lwf.calculate(params=self.FIX, wages=D("20000"), month=6)
        assert (r.employee, r.employer) == (D("12.00"), D("36.00"))

    def test_wage_condition(self):
        assert not lwf.calculate(params=self.FIX, wages=D("30001"), month=12).applies

    def test_percent_with_cap(self):
        fix = parse_params(
            "lwf",
            {"deduction_months": [1], "employee_percent": "0.2", "employee_cap": "25", "employer_percent": "0.4"},
        )
        r = lwf.calculate(params=fix, wages=D("20000"), month=1)
        assert (r.employee, r.employer) == (D("25.00"), D("80.00"))


# Fixture income-tax rule: round numbers chosen for hand calculation. NOT any year's law.
TAX = parse_params(
    "income_tax",
    {
        "legal_framework": "TEST FIXTURE — not a statutory rule",
        "default_regime": "new",
        "regimes": {
            "new": {
                "slabs": [
                    {"up_to": "400000", "rate": "0"},
                    {"up_to": "800000", "rate": "5"},
                    {"up_to": "1200000", "rate": "10"},
                    {"up_to": None, "rate": "20"},
                ],
                "standard_deduction": "75000",
                "rebate_max_income": "1200000",
                "rebate_max_amount": "60000",
                "rebate_marginal_relief": True,
                "surcharge": [{"above": "5000000", "rate": "10"}, {"above": "10000000", "rate": "15"}],
                "cess_rate": "4",
                "allowed_sections": [],
            },
            "old": {
                "slabs": [
                    {"up_to": "250000", "rate": "0"},
                    {"up_to": "500000", "rate": "5"},
                    {"up_to": "1000000", "rate": "20"},
                    {"up_to": None, "rate": "30"},
                ],
                "age_slabs": {"60": [{"up_to": "300000", "rate": "0"}, {"up_to": None, "rate": "10"}]},
                "standard_deduction": "50000",
                "rebate_max_income": "500000",
                "rebate_max_amount": "12500",
                "cess_rate": "4",
                "allowed_sections": ["HRA", "PT", "HOME_LOAN", "80C", "80D"],
            },
        },
        "section_limits": {"80C": "150000", "80D": "25000"},
        "hra": {"metro_percent": "50", "non_metro_percent": "40", "rent_excess_percent": "10"},
        "home_loan_interest_limit": "200000",
        "employee_pf_section": "80C",
    },
)


class TestIncomeTax:
    def tax(self, **kw):
        return income_tax.annual_tax(TAX, income_tax.AnnualInputs(**kw))

    def test_new_regime_slabs_and_cess(self):
        t = self.tax(regime="new", salary=D("1575000"))  # taxable 15,00,000
        # 0 + 20,000 + 40,000 + 60,000 = 1,20,000; cess 4,800
        assert t.taxable_income == D("1500000.00") and t.slab_tax == D("120000.00")
        assert t.rebate == 0 and t.cess == D("4800.00") and t.total == D("124800.00")

    def test_rebate_brings_tax_to_nil(self):
        t = self.tax(regime="new", salary=D("1275000"))  # taxable 12,00,000 → 60,000 rebated
        assert t.slab_tax == D("60000.00") and t.rebate == D("60000.00") and t.total == 0

    def test_rebate_marginal_relief(self):
        t = self.tax(regime="new", salary=D("1285000"))  # taxable 12,10,000: tax 62,000 capped at 10,000
        assert t.slab_tax == D("62000.00") and t.rebate == D("52000.00") and t.total == D("10400.00")

    def test_standard_deduction_never_exceeds_income(self):
        assert self.tax(regime="new", salary=D("50000")).deductions["STANDARD"] == D("50000.00")

    def test_old_regime_deductions_capped_and_hra(self):
        t = self.tax(
            regime="old",
            salary=D("1200000"),
            basic_da=D("600000"),
            hra_received=D("240000"),
            rent_paid=D("300000"),
            metro=True,
            professional_tax=D("2500"),
            home_loan_interest=D("250000"),
            deductions={"80C": D("200000"), "80D": D("30000"), "80TTA": D("10000")},
        )
        # HRA = least of 2,40,000; 3,00,000 − 60,000; 3,00,000 → 2,40,000
        assert t.exemptions == {"HRA": D("240000.00")}
        assert t.deductions == {
            "STANDARD": D("50000.00"),
            "PT": D("2500.00"),
            "HOME_LOAN": D("200000.00"),
            "80C": D("150000.00"),
            "80D": D("25000.00"),
        }
        assert any(m["code"] == "section_not_allowed" for m in t.messages)
        # taxable 5,32,500 → 12,500 + 20 % of 32,500 = 19,000; cess 760
        assert t.taxable_income == D("532500.00") and t.total == D("19760.00")

    def test_new_regime_ignores_old_regime_deductions(self):
        t = self.tax(regime="new", salary=D("1575000"), deductions={"80C": D("150000")}, rent_paid=D("1"))
        assert "80C" not in t.deductions and t.total == D("124800.00")

    def test_senior_slabs(self):
        t = self.tax(regime="old", salary=D("850000"), age=61)  # taxable 8,00,000 → 10 % above 3,00,000
        assert t.slab_tax == D("50000.00")

    def test_surcharge_with_marginal_relief(self):
        # Taxable 50,10,000: slab tax 8,22,000 (= 8,20,000 at 50 L + 2,000); surcharge 10 % = 82,200 but
        # tax + surcharge may exceed 8,20,000 only by the 10,000 above 50 L → surcharge 8,000.
        t = self.tax(regime="new", salary=D("5085000"))
        assert t.slab_tax == D("822000.00") and t.surcharge == D("8000.00")
        assert t.total == D("863200.00")  # (8,22,000 + 8,000) × 1.04

    def test_surcharge_without_relief_well_above_threshold(self):
        t = self.tax(regime="new", salary=D("6075000"))  # taxable 60 L: tax 10,20,000, surcharge 1,02,000
        assert t.surcharge == D("102000.00")

    def test_previous_employer_income_is_added(self):
        t = self.tax(regime="new", salary=D("1000000"), previous_employer_salary=D("575000"))
        assert t.total == D("124800.00")

    def test_monthly_tds_projection_and_reconciliation(self):
        assert income_tax.monthly_tds(
            annual=D("124800"), deducted_so_far=D("0"), previous_employer_tds=D("0"), months_remaining=12
        ) == D("10400.00")
        # Halfway through: 52,000 deducted, previous employer 12,000 → 60,800 over 6 months.
        assert income_tax.monthly_tds(
            annual=D("124800"), deducted_so_far=D("52000"), previous_employer_tds=D("12000"), months_remaining=6
        ) == D("10133.00")
        # Over-deducted: never negative.
        assert (
            income_tax.monthly_tds(
                annual=D("1000"), deducted_so_far=D("5000"), previous_employer_tds=D("0"), months_remaining=3
            )
            == 0
        )

    def test_financial_year_helpers(self):
        assert income_tax.financial_year(2026, 4) == "2026-27"
        assert income_tax.financial_year(2027, 3) == "2026-27"
        assert income_tax.months_remaining(4) == 12 and income_tax.months_remaining(3) == 1
        assert income_tax.months_remaining(12) == 4

    def test_slabs_must_be_ordered_and_open_ended(self):
        bad = {"up_to": "100", "rate": "5"}
        with pytest.raises(RuleParamsError):
            parse_params(
                "income_tax",
                {"legal_framework": "x" * 5, "default_regime": "new", "regimes": {"new": {"slabs": [bad]}}},
            )
