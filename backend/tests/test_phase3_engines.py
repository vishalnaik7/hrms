"""Phase 3 pure calculators: loan schedules (flat, simple, reducing EMI), allocation of a
recovery, the protected-net recovery policy, service period, gratuity from a rule, leave
encashment and notice shortfall. No database.

The gratuity parameters used here are a TEST FIXTURE shaped like the shipped (pending
validation) template; they are not asserted to be the law."""

from datetime import date
from decimal import Decimal

import pytest

from app.settlement import fnf
from app.settlement import loans as engine
from app.statutory.rules import GratuityParams

D = Decimal

GRATUITY = GratuityParams(
    legal_framework="TEST FIXTURE",
    min_service_years=5,
    min_service_waived_for=["death", "disablement"],
    days_per_year=D("15"),
    divisor=D("26"),
    part_year_months_over=6,
    wage_bases=["basic_da"],
    ceiling=D("2000000"),
    rounding="rupee",
)


class TestSchedule:
    def test_interest_free_installments_absorb_rounding(self):
        plan = engine.schedule(D("10000"), 3, annual_rate=D("0"), method="none", first_month=date(2026, 3, 1))
        assert [p.principal for p in plan] == [D("3333.33"), D("3333.33"), D("3333.34")]
        assert sum(p.principal for p in plan) == D("10000")
        assert [p.due_month for p in plan] == [date(2026, 3, 1), date(2026, 4, 1), date(2026, 5, 1)]
        assert all(p.interest == 0 for p in plan)

    def test_reducing_balance_emi(self):
        plan = engine.schedule(D("100000"), 12, annual_rate=D("12"), method="reducing", first_month=date(2026, 1, 1))
        totals = {p.principal + p.interest for p in plan[:-1]}
        assert totals == {D("8884.88")}  # constant EMI except the last
        assert sum(p.principal for p in plan) == D("100000.00")
        assert sum(p.interest for p in plan) == D("6618.53")
        assert plan[0].interest == D("1000.00")  # 1 % of the opening balance

    def test_simple_flat_interest(self):
        plan = engine.schedule(D("12000"), 12, annual_rate=D("10"), method="simple", first_month=date(2026, 1, 1))
        assert sum(p.interest for p in plan) == D("1200.00")  # 10 % a year for one year
        assert sum(p.principal for p in plan) == D("12000")

    def test_rupee_rounding_and_invalid_input(self):
        plan = engine.schedule(
            D("10000"), 3, annual_rate=D("0"), method="none", first_month=date(2026, 3, 1), rounding="rupee"
        )
        assert [p.principal for p in plan] == [D("3333"), D("3333"), D("3334")]
        with pytest.raises(engine.ScheduleError):
            engine.schedule(D("0"), 3, annual_rate=D("0"), method="none", first_month=date(2026, 3, 1))

    def test_month_arithmetic(self):
        assert engine.add_months(date(2026, 11, 1), 3) == date(2027, 2, 1)
        assert engine.month_start(date(2026, 2, 28)) == date(2026, 2, 1)


def dues():
    return [
        engine.Due("i1", date(2026, 3, 1), interest=D("10"), principal=D("100")),
        engine.Due("i2", date(2026, 4, 1), interest=D("8"), principal=D("100")),
    ]


class TestRecovery:
    def test_allocation_is_oldest_first_interest_then_principal(self):
        alloc, left = engine.allocate(dues(), D("150"))
        assert left == 0
        assert [(a["installment_id"], a["interest"], a["principal"]) for a in alloc] == [
            ("i1", "10", "100"),
            ("i2", "8", "32"),
        ]
        assert engine.split(alloc) == (D("132"), D("18"))

    def test_full_recovery_when_net_allows(self):
        r = engine.recovery(D("218"), dues(), D("5000"), "defer", full_balance=False)
        assert r.amount == D("218") and r.shortfall == 0 and r.outcome == "full"

    def test_defer_partial_and_review_policies(self):
        assert engine.recovery(D("218"), dues(), D("100"), "defer", full_balance=False).amount == 0
        partial = engine.recovery(D("218"), dues(), D("100"), "partial", full_balance=False)
        assert partial.amount == D("100") and partial.shortfall == D("118") and partial.outcome == "partial"
        review = engine.recovery(D("218"), dues(), D("100"), "manual_review", full_balance=False)
        assert review.amount == 0 and review.outcome == "review"

    def test_final_settlement_recovers_what_it_can(self):
        r = engine.recovery(D("218"), dues(), D("50"), "defer", full_balance=True)
        assert r.amount == D("50") and r.shortfall == D("168")

    def test_nothing_available(self):
        r = engine.recovery(D("218"), dues(), D("0"), "partial", full_balance=False)
        assert r.amount == 0 and r.shortfall == D("218")


class TestServiceAndGratuity:
    def test_service_period_is_inclusive(self):
        assert fnf.service_period(date(2020, 1, 1), date(2024, 12, 31)) == (5, 0, 0)
        assert fnf.service_period(date(2020, 1, 15), date(2025, 8, 14)) == (5, 7, 0)
        assert fnf.service_period(date(2025, 1, 1), date(2024, 1, 1)) == (0, 0, 0)

    def test_eligible_with_part_year_rounding(self):
        r = fnf.gratuity(
            GRATUITY,
            start=date(2020, 1, 15),
            end=date(2025, 8, 14),
            exit_reason="resignation",
            disablement=False,
            fixed_term=False,
            monthly_wage=D("26000"),
        )
        assert r.eligible and r.eligible_years == 6  # 5 years 7 months: the part year counts
        assert r.amount == D("90000")  # 26000 × 15 × 6 ÷ 26
        assert r.formula == "26000 × 15 × 6 ÷ 26"

    def test_minimum_service_and_waiver(self):
        args = dict(
            start=date(2023, 1, 1), end=date(2025, 6, 30), disablement=False, fixed_term=False, monthly_wage=D("26000")
        )
        r = fnf.gratuity(GRATUITY, exit_reason="resignation", **args)
        assert not r.eligible and r.amount == 0
        r = fnf.gratuity(GRATUITY, exit_reason="death", **args)
        assert r.eligible and r.amount == D("30000")  # 2 years 6 months → 2 years (not over 6 months)

    def test_ceiling(self):
        r = fnf.gratuity(
            GRATUITY,
            start=date(1990, 1, 1),
            end=date(2025, 12, 31),
            exit_reason="retirement",
            disablement=False,
            fixed_term=False,
            monthly_wage=D("200000"),
        )
        assert r.calculated > GRATUITY.ceiling and r.amount == GRATUITY.ceiling

    def test_fixed_term_pro_rata(self):
        params = GRATUITY.model_copy(update={"fixed_term_min_service_years": 1, "fixed_term_pro_rata": True})
        r = fnf.gratuity(
            params,
            start=date(2024, 1, 1),
            end=date(2025, 6, 30),
            exit_reason="contract_end",
            disablement=False,
            fixed_term=True,
            monthly_wage=D("26000"),
        )
        assert r.eligible and r.eligible_years == D("1.5") and r.amount == D("22500")


class TestEncashmentAndNotice:
    def test_encashment_with_cap_and_keep(self):
        r = fnf.encashment(
            balance=D("40"),
            max_days=D("30"),
            keep_days=D("0"),
            wage=D("30000"),
            divisor_kind="fixed",
            divisor=D("30"),
            on=date(2026, 3, 31),
        )
        assert r.days == D("30") and r.rate == D("1000.0000") and r.gross == D("30000.00")
        r = fnf.encashment(
            balance=D("12"),
            max_days=None,
            keep_days=D("10"),
            wage=D("31000"),
            divisor_kind="calendar_days",
            divisor=None,
            on=date(2026, 3, 31),
        )
        assert r.days == D("2") and r.divisor == D("31") and r.gross == D("2000.00")

    def test_notice_shortfall(self):
        n = fnf.notice(
            required_days=60,
            notice_date=date(2026, 3, 1),
            last_day=date(2026, 3, 31),
            waived_days=10,
            wage=D("30000"),
            divisor_kind="fixed",
            divisor=D("30"),
        )
        assert (n.served, n.shortfall, n.amount) == (31, 19, D("19000.00"))
        n = fnf.notice(
            required_days=30,
            notice_date=None,
            last_day=date(2026, 3, 31),
            waived_days=0,
            wage=D("30000"),
            divisor_kind="fixed",
            divisor=D("30"),
        )
        assert n.served == 0 and n.shortfall == 30

    def test_invalid_divisor(self):
        with pytest.raises(ValueError):
            fnf.per_day(D("1000"), "fixed", None, date(2026, 1, 1))
