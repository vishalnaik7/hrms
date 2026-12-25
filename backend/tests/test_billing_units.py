"""State machine, access policy and pricing maths (no database)."""

from datetime import UTC, datetime

import pytest

from app.billing.lifecycle import (
    ACCESS_BY_STATUS,
    TRANSITIONS,
    Access,
    Event,
    InvalidTransitionError,
    Status,
    can_transition,
    transition,
)
from app.billing.pricing import Line, add_interval, monthly_equivalent_minor, quote, tax_minor, unused_credit_minor

S, E = Status, Event


@pytest.mark.parametrize(
    "start,event,end",
    [
        (S.TRIALING, E.ACTIVATE, S.ACTIVE),
        (S.TRIALING, E.TRIAL_EXPIRED, S.EXPIRED),
        (S.ACTIVE, E.PAYMENT_FAILED, S.PAST_DUE),
        (S.PAST_DUE, E.PAYMENT_SUCCEEDED, S.ACTIVE),
        (S.PAST_DUE, E.ENTER_GRACE, S.GRACE_PERIOD),
        (S.GRACE_PERIOD, E.PAYMENT_SUCCEEDED, S.ACTIVE),
        (S.GRACE_PERIOD, E.GRACE_EXPIRED, S.EXPIRED),
        (S.ACTIVE, E.SCHEDULE_CANCEL, S.CANCEL_AT_PERIOD_END),
        (S.CANCEL_AT_PERIOD_END, E.UNDO_CANCEL, S.ACTIVE),
        (S.CANCEL_AT_PERIOD_END, E.PERIOD_ENDED_CANCELLED, S.CANCELLED),
        (S.TRIALING, E.CANCEL_NOW, S.CANCELLED),
        (S.CANCELLED, E.REACTIVATE, S.ACTIVE),
        (S.EXPIRED, E.REACTIVATE, S.ACTIVE),
        (S.ACTIVE, E.RENEW, S.ACTIVE),
        (S.PAST_DUE, E.SUSPEND, S.SUSPENDED),
    ],
)
def test_valid_transitions(start, event, end):
    assert transition(start, event) == end


@pytest.mark.parametrize(
    "start,event",
    [
        (S.TRIALING, E.PAYMENT_FAILED),
        (S.EXPIRED, E.PAYMENT_SUCCEEDED),
        (S.CANCELLED, E.UNDO_CANCEL),
        (S.ACTIVE, E.REACTIVATE),
        (S.SUSPENDED, E.SUSPEND),
        (S.ACTIVE, E.UNSUSPEND),
        (S.CANCELLED, E.CANCEL_NOW),
        (S.EXPIRED, E.SCHEDULE_CANCEL),
        (S.GRACE_PERIOD, E.ENTER_GRACE),
    ],
)
def test_invalid_transitions_are_refused(start, event):
    assert not can_transition(start, event)
    with pytest.raises(InvalidTransitionError):
        transition(start, event)


def test_unsuspend_restores_the_previous_status():
    assert transition(S.SUSPENDED, E.UNSUSPEND, previous=S.PAST_DUE) == S.PAST_DUE
    assert transition(S.SUSPENDED, E.UNSUSPEND, previous=None) == S.ACTIVE


def test_every_status_has_an_access_policy_and_every_event_has_sources():
    assert set(ACCESS_BY_STATUS) == set(Status)
    assert ACCESS_BY_STATUS[S.GRACE_PERIOD] == Access.READ_ONLY
    assert ACCESS_BY_STATUS[S.SUSPENDED] == Access.NONE
    assert ACCESS_BY_STATUS[S.PAST_DUE] == Access.FULL
    for event, (sources, _) in TRANSITIONS.items():
        assert sources, event


@pytest.mark.parametrize(
    "start,interval,end",
    [
        (datetime(2026, 1, 31, 10, tzinfo=UTC), "monthly", datetime(2026, 2, 28, 10, tzinfo=UTC)),
        (datetime(2028, 1, 31, tzinfo=UTC), "monthly", datetime(2028, 2, 29, tzinfo=UTC)),
        (datetime(2026, 12, 15, tzinfo=UTC), "monthly", datetime(2027, 1, 15, tzinfo=UTC)),
        (datetime(2028, 2, 29, tzinfo=UTC), "yearly", datetime(2029, 2, 28, tzinfo=UTC)),
    ],
)
def test_billing_periods_use_calendar_months(start, interval, end):
    assert add_interval(start, interval) == end


def test_one_time_has_no_period():
    assert add_interval(datetime(2026, 1, 1, tzinfo=UTC), "one_time") is None


def test_monthly_equivalent():
    assert monthly_equivalent_minor(1_200_000, "yearly") == 100_000
    assert monthly_equivalent_minor(99_999, "yearly") == 8_333  # floor
    assert monthly_equivalent_minor(5_000, "monthly") == 5_000
    assert monthly_equivalent_minor(5_000, "one_time") == 0


def test_unused_credit_is_pro_rata_and_rounded_down():
    start, end = datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 1, 31, tzinfo=UTC)
    assert unused_credit_minor(3_000_00, start, end, datetime(2026, 1, 16, tzinfo=UTC)) == 1_500_00
    assert unused_credit_minor(1_000, start, end, datetime(2026, 1, 21, tzinfo=UTC)) == 333  # 1000/3 floored
    assert unused_credit_minor(1_000, start, end, end) == 0
    assert unused_credit_minor(1_000, start, end, datetime(2025, 12, 1, tzinfo=UTC)) == 1_000  # capped at full


def test_tax_rounds_half_up():
    assert tax_minor(1_000, 1800) == 180
    assert tax_minor(3, 1800) == 1  # 0.54 -> 1
    assert tax_minor(2, 2500) == 1  # 0.5 -> 1
    assert tax_minor(1, 1800) == 0


def test_quote_caps_credit_and_never_goes_negative():
    q = quote("INR", [Line("New plan", 1_000), Line("Unused time", -1_500)], 1800)
    assert q.subtotal_minor == 0 and q.tax_minor == 0 and q.total_minor == 0
    assert [line.amount_minor for line in q.lines] == [1_000, -1_000]

    q = quote("INR", [Line("New plan", 999_900), Line("Unused time", -333_300)], 1800)
    assert q.subtotal_minor == 666_600
    assert q.tax_minor == 119_988
    assert q.total_minor == 786_588
    assert all(isinstance(v, int) for v in (q.subtotal_minor, q.tax_minor, q.total_minor))
