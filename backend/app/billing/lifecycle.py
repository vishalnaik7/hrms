"""Subscription state machine and per-state access policy.

All status changes go through ``transition()``, which only allows the edges listed in
``TRANSITIONS``. Services describe *why* a change happens with an ``Event``; the table
says which states it may start from and where it goes.

Lifecycle (defaults; day counts are settings):

    trialing ──(paid)──> active ──(payment failed)──> past_due ──(N days)──> grace_period ──(M days)──> expired
        │                  │  ▲                          │  ▲                    │
        │                  │  └──(payment succeeded)─────┘  └────(payment succeeded)
        │                  └──(cancel at period end)──> cancel_at_period_end ──(period ends)──> cancelled
        └──(trial ends unpaid)──> expired
    any state ──(suspend)──> suspended ──(unsuspend)──> previous state
    cancelled / expired ──(reactivate | paid)──> active
"""

from enum import StrEnum

from app.core.errors import ConflictError


class Status(StrEnum):
    TRIALING = "trialing"
    ACTIVE = "active"
    PAST_DUE = "past_due"
    GRACE_PERIOD = "grace_period"
    CANCEL_AT_PERIOD_END = "cancel_at_period_end"
    CANCELLED = "cancelled"
    EXPIRED = "expired"
    SUSPENDED = "suspended"


class Event(StrEnum):
    START_TRIAL = "start_trial"
    ACTIVATE = "activate"  # paid conversion, or a platform-owner manual activation
    RENEW = "renew"  # a new billing period started (status unchanged)
    PAYMENT_FAILED = "payment_failed"
    PAYMENT_SUCCEEDED = "payment_succeeded"
    ENTER_GRACE = "enter_grace"
    GRACE_EXPIRED = "grace_expired"
    TRIAL_EXPIRED = "trial_expired"
    SCHEDULE_CANCEL = "schedule_cancel"
    UNDO_CANCEL = "undo_cancel"
    CANCEL_NOW = "cancel_now"
    PERIOD_ENDED_CANCELLED = "period_ended_cancelled"
    SUSPEND = "suspend"
    UNSUSPEND = "unsuspend"
    REACTIVATE = "reactivate"


S = Status
_LIVE = {S.TRIALING, S.ACTIVE, S.PAST_DUE, S.GRACE_PERIOD, S.CANCEL_AT_PERIOD_END}

# event -> (allowed source states, target state). UNSUSPEND's target is the remembered
# previous status, so it is resolved in transition().
TRANSITIONS: dict[Event, tuple[frozenset[Status], Status | None]] = {
    Event.ACTIVATE: (frozenset({S.TRIALING, S.PAST_DUE, S.GRACE_PERIOD, S.CANCELLED, S.EXPIRED}), S.ACTIVE),
    Event.RENEW: (frozenset({S.ACTIVE}), S.ACTIVE),
    Event.PAYMENT_FAILED: (frozenset({S.ACTIVE, S.CANCEL_AT_PERIOD_END}), S.PAST_DUE),
    Event.PAYMENT_SUCCEEDED: (frozenset({S.PAST_DUE, S.GRACE_PERIOD}), S.ACTIVE),
    Event.ENTER_GRACE: (frozenset({S.PAST_DUE}), S.GRACE_PERIOD),
    Event.GRACE_EXPIRED: (frozenset({S.GRACE_PERIOD}), S.EXPIRED),
    Event.TRIAL_EXPIRED: (frozenset({S.TRIALING}), S.EXPIRED),
    Event.SCHEDULE_CANCEL: (frozenset({S.ACTIVE}), S.CANCEL_AT_PERIOD_END),
    Event.UNDO_CANCEL: (frozenset({S.CANCEL_AT_PERIOD_END}), S.ACTIVE),
    Event.CANCEL_NOW: (frozenset(_LIVE), S.CANCELLED),
    Event.PERIOD_ENDED_CANCELLED: (frozenset({S.CANCEL_AT_PERIOD_END}), S.CANCELLED),
    Event.SUSPEND: (frozenset(set(Status) - {S.SUSPENDED}), S.SUSPENDED),
    Event.UNSUSPEND: (frozenset({S.SUSPENDED}), None),
    Event.REACTIVATE: (frozenset({S.CANCELLED, S.EXPIRED}), S.ACTIVE),
}


class InvalidTransitionError(ConflictError):
    code = "invalid_transition"


def can_transition(current: Status | str, event: Event) -> bool:
    sources, _ = TRANSITIONS[event]
    return Status(current) in sources


def transition(current: Status | str, event: Event, *, previous: Status | str | None = None) -> Status:
    """The status after ``event``, or InvalidTransitionError if the edge does not exist."""
    status = Status(current)
    sources, target = TRANSITIONS[event]
    if status not in sources:
        raise InvalidTransitionError(
            f"A {status.value.replace('_', ' ')} subscription cannot {event.value.replace('_', ' ')}"
        )
    if event == Event.UNSUSPEND:
        restored = Status(previous) if previous else S.ACTIVE
        return S.ACTIVE if restored == S.SUSPENDED else restored
    assert target is not None
    return target


class Access(StrEnum):
    FULL = "full"
    READ_ONLY = "read_only"
    NONE = "none"


# What each status grants to included features. Grace, cancelled and expired keep data
# readable (so admins can see and export it) but block writes; suspended blocks all
# feature APIs. The subscription and billing pages are always reachable so admins can pay.
ACCESS_BY_STATUS: dict[Status, Access] = {
    S.TRIALING: Access.FULL,
    S.ACTIVE: Access.FULL,
    S.PAST_DUE: Access.FULL,
    S.CANCEL_AT_PERIOD_END: Access.FULL,
    S.GRACE_PERIOD: Access.READ_ONLY,
    S.CANCELLED: Access.READ_ONLY,
    S.EXPIRED: Access.READ_ONLY,
    S.SUSPENDED: Access.NONE,
}

# Statuses that count as a paying customer for revenue estimates.
PAYING_STATUSES = frozenset({S.ACTIVE, S.PAST_DUE, S.GRACE_PERIOD, S.CANCEL_AT_PERIOD_END})
