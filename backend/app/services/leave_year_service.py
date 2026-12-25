"""Configurable leave year (Phase 18).

The leave year is calendar (start month 1) unless a company configures another start month, e.g.
April for the Indian financial year. A configuration is effective-dated: it starts on the first
day of its start month, and the year running under the previous configuration ends the day before
(a shorter transition year). Leave years are recorded in ``leave_years`` as they are used and
closed by the year-end job; that table is the history.

Rules enforced here:
- a new configuration starts on the first day of its own start month;
- it cannot start on a date that already has a configuration;
- it must change the start month in force at that date (otherwise it is pointless);
- it must start in the future, except while the company has no leave ledger entries yet
  (initial set-up), so no credited or closed year is ever redefined;
- only future configurations can be withdrawn.

Period keys stay unchanged for calendar years ("2026"), so ledgers written before Phase 18 keep
their meaning; other full years are labelled "2026-27", transition years by their start date.
"""

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, ValidationFailedError
from app.models import LeaveBalanceTransaction, LeaveYear, LeaveYearConfig
from app.services import approval_service, audit_service
from app.services.schedule_service import local_today

MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)


@dataclass(frozen=True)
class YearSpan:
    start: date
    end: date
    start_month: int

    @property
    def full(self) -> bool:
        return add_months(self.start, 12) - timedelta(days=1) == self.end

    @property
    def label(self) -> str:
        if self.full and self.start_month == 1:
            return str(self.start.year)
        if self.full:
            return f"{self.start.year}-{(self.start.year + 1) % 100:02d}"
        return self.start.isoformat()

    @property
    def months(self) -> int:
        """Whole or part calendar months the year covers (12 for a full year)."""
        return (self.end.year - self.start.year) * 12 + self.end.month - self.start.month + 1

    def as_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "label": self.label,
            "start_month": self.start_month,
            "kind": kind_of(self.start_month),
            "transition": not self.full,
        }


def kind_of(start_month: int) -> str:
    return "calendar" if start_month == 1 else "financial" if start_month == 4 else "custom"


def add_months(day: date, months: int) -> date:
    """``day`` moved by whole months, clamped to the month's last day."""
    month = day.month - 1 + months
    year = day.year + month // 12
    month = month % 12 + 1
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    return date(year, month, min(day.day, (nxt - timedelta(days=1)).day))


def configs(db: Session, tenant_id: uuid.UUID) -> list[LeaveYearConfig]:
    return list(
        db.scalars(
            select(LeaveYearConfig)
            .where(LeaveYearConfig.tenant_id == tenant_id)
            .order_by(LeaveYearConfig.effective_from)
        )
    )


def _start_month_on(rows: list[LeaveYearConfig], day: date) -> tuple[int, date | None]:
    month, since = 1, None
    for c in rows:
        if c.effective_from <= day:
            month, since = c.start_month, c.effective_from
    return month, since


def year_for(db: Session, tenant_id: uuid.UUID, day: date, rows: list[LeaveYearConfig] | None = None) -> YearSpan:
    rows = configs(db, tenant_id) if rows is None else rows
    month, since = _start_month_on(rows, day)
    start = date(day.year if day.month >= month else day.year - 1, month, 1)
    if since is not None and start < since:
        start = since
    end = add_months(start.replace(day=1), 12) - timedelta(days=1)
    for c in rows:
        if day < c.effective_from <= end:
            end = c.effective_from - timedelta(days=1)
            break
    return YearSpan(start, end, month)


def previous_year(db: Session, tenant_id: uuid.UUID, span: YearSpan) -> YearSpan:
    return year_for(db, tenant_id, span.start - timedelta(days=1))


def ensure_year(db: Session, tenant_id: uuid.UUID, span: YearSpan) -> None:
    """Record the year (history). An open year shortened by a later configuration is updated."""
    db.execute(
        insert(LeaveYear)
        .values(
            tenant_id=tenant_id,
            start_date=span.start,
            end_date=span.end,
            label=span.label,
            start_month=span.start_month,
        )
        .on_conflict_do_update(
            index_elements=["tenant_id", "start_date"],
            set_={"end_date": span.end, "label": span.label},
            where=LeaveYear.status == "open",
        )
    )


def mark_closed(db: Session, tenant_id: uuid.UUID, span: YearSpan) -> None:
    ensure_year(db, tenant_id, span)
    row = db.scalar(select(LeaveYear).where(LeaveYear.tenant_id == tenant_id, LeaveYear.start_date == span.start))
    if row is not None and row.status == "open":
        row.status = "closed"
        row.closed_at = datetime.now(UTC)


# --- API ------------------------------------------------------------------------------------


def _config_out(c: LeaveYearConfig, today: date) -> dict[str, Any]:
    return {
        "id": c.id,
        "start_month": c.start_month,
        "start_month_name": MONTHS[c.start_month - 1],
        "kind": kind_of(c.start_month),
        "effective_from": c.effective_from,
        "note": c.note,
        "created_at": c.created_at,
        "future": c.effective_from > today,
    }


def overview(db: Session, ctx: AuthContext) -> dict[str, Any]:
    today = local_today(db, ctx.tenant_id)
    rows = configs(db, ctx.tenant_id)
    current = year_for(db, ctx.tenant_id, today, rows)
    nxt = year_for(db, ctx.tenant_id, current.end + timedelta(days=1), rows)
    history = db.scalars(
        select(LeaveYear).where(LeaveYear.tenant_id == ctx.tenant_id).order_by(LeaveYear.start_date.desc()).limit(50)
    ).all()
    return {
        "current": current.as_dict(),
        "next": nxt.as_dict(),
        "configs": [_config_out(c, today) for c in reversed(rows)],
        "history": [
            {
                "id": y.id,
                "start": y.start_date,
                "end": y.end_date,
                "label": y.label,
                "kind": kind_of(y.start_month),
                "status": y.status,
                "closed_at": y.closed_at,
            }
            for y in history
        ],
    }


def add_config(db: Session, ctx: AuthContext, start_month: int, effective_from: date, note: str | None) -> dict:
    approval_service.lock(db, ctx.tenant_id, "leave_year")
    today = local_today(db, ctx.tenant_id)
    if effective_from.day != 1 or effective_from.month != start_month:
        raise ValidationFailedError(
            f"A leave year starting in {MONTHS[start_month - 1]} must take effect on 1 {MONTHS[start_month - 1]}",
            details=[{"field": "effective_from"}],
        )
    rows = configs(db, ctx.tenant_id)
    if any(c.effective_from == effective_from for c in rows):
        raise ConflictError("A leave year configuration already starts on this date", code="leave_year_exists")
    in_force, _ = _start_month_on(rows, effective_from)
    if in_force == start_month:
        raise ValidationFailedError(f"The leave year already starts in {MONTHS[start_month - 1]} on that date")
    has_ledger = db.scalar(
        select(LeaveBalanceTransaction.id).where(LeaveBalanceTransaction.tenant_id == ctx.tenant_id).limit(1)
    )
    if effective_from <= today and has_ledger is not None:
        raise ValidationFailedError(
            "A new leave year must start in the future: balances were already credited under the current year",
            details=[{"field": "effective_from"}],
        )
    closed_until = db.scalar(
        select(LeaveYear.end_date)
        .where(LeaveYear.tenant_id == ctx.tenant_id, LeaveYear.status == "closed")
        .order_by(LeaveYear.end_date.desc())
        .limit(1)
    )
    if closed_until is not None and effective_from <= closed_until:
        raise ValidationFailedError("This date falls in a leave year that is already closed")
    c = LeaveYearConfig(
        tenant_id=ctx.tenant_id,
        start_month=start_month,
        effective_from=effective_from,
        note=note,
        created_by=ctx.user_id,
    )
    db.add(c)
    db.flush()
    # A year already recorded as open is shortened to end the day before.
    span = year_for(db, ctx.tenant_id, effective_from - timedelta(days=1))
    existing = db.scalar(
        select(LeaveYear).where(LeaveYear.tenant_id == ctx.tenant_id, LeaveYear.start_date == span.start)
    )
    if existing is not None and existing.status == "open":
        existing.end_date, existing.label = span.end, span.label
    audit_service.record(
        db,
        action="leave_year.configured",
        resource_type="leave_year_config",
        resource_id=c.id,
        ctx=ctx,
        metadata={
            "start_month": start_month,
            "effective_from": effective_from.isoformat(),
            "transition_year": {"start": span.start.isoformat(), "end": span.end.isoformat()},
        },
    )
    db.commit()
    return _config_out(c, today)


def delete_config(db: Session, ctx: AuthContext, config_id: uuid.UUID) -> None:
    approval_service.lock(db, ctx.tenant_id, "leave_year")
    today = local_today(db, ctx.tenant_id)
    c = db.scalar(
        select(LeaveYearConfig).where(LeaveYearConfig.tenant_id == ctx.tenant_id, LeaveYearConfig.id == config_id)
    )
    if c is None:
        raise NotFoundError("Leave year configuration not found")
    if c.effective_from <= today:
        raise ConflictError("Only a configuration that has not started yet can be withdrawn", code="already_effective")
    before = year_for(db, ctx.tenant_id, c.effective_from - timedelta(days=1))
    db.delete(c)
    db.flush()
    after = year_for(db, ctx.tenant_id, before.start)
    existing = db.scalar(
        select(LeaveYear).where(LeaveYear.tenant_id == ctx.tenant_id, LeaveYear.start_date == before.start)
    )
    if existing is not None and existing.status == "open":
        existing.end_date, existing.label = after.end, after.label
    audit_service.record(
        db,
        action="leave_year.withdrawn",
        resource_type="leave_year_config",
        resource_id=config_id,
        ctx=ctx,
        metadata={"start_month": c.start_month, "effective_from": c.effective_from.isoformat()},
    )
    db.commit()
