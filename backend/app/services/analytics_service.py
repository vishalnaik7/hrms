"""People analytics (Phase 7, feature ``analytics.people_analytics``).

Descriptive, aggregated figures computed in SQL from the records the application already
holds. Nothing here scores, ranks or predicts anything about a person, and no individual rows
are returned.

Definitions (also returned with each section):
- Population: employee records that are not archived, filtered by *current* department and
  location. Historical department moves are not reconstructed.
- Exit date: the exit date of a completed or finalised offboarding. Employees marked exited
  without one have no known exit date; they are left out of trends and counted under
  ``data_quality`` instead of being guessed.
- Headcount on a day: joined on or before that day and not exited by then.
- Dates are company-local (the company's time zone); months are calendar months.

Privacy: any group smaller than the company's ``analytics_min_group_size`` (default 5) is shown
as "fewer than N" (``null``), with a second group hidden when only one would be, so it cannot be
worked out from the total. When a department or location filter leaves fewer than N employees,
nothing is shown.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import ASSETS, EXPENSES, LEAVE, OVERTIME, TIME_TRACKING
from app.core.context import AuthContext
from app.core.errors import PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import Department, Location, Tenant
from app.schemas.analytics import AnalyticsOut, Section
from app.services.checklist_service import company_today
from app.services.company_service import load_settings

MAX_MONTHS = 36

DEFINITIONS = {
    "headcount_trend": "Employees joined on or before the last day of each month and not exited by then.",
    "movement": "Joiners: date of joining in the month. Exits: exit date of a completed or finalised offboarding.",
    "attrition": "Monthly attrition rate = exits in the month ÷ average of the opening and closing headcount "
    "of that month × 100. Period rate = exits in the period ÷ the average of the monthly averages × 100; "
    "annualised = period rate × 12 ÷ months in the period (a straight-line projection, not a forecast). "
    "Retention = employees counted on the day before the start who are still counted on the end date, "
    "as a share of the former. Exits without a recorded date are excluded (see data quality). "
    "All exits are counted; voluntary and involuntary exits are not distinguished.",
    "breakdown": "Headcount on the end date, by current department, location and employment type.",
    "tenure": "Time since the date of joining, for employees counted on the end date.",
    "onboarding": "Onboarding checklists started in the period; on time = completed by the target date.",
    "leave": "Approved leave days of requests starting in the period, by leave type.",
    "attendance": "Daily attendance on working days: present includes late and half days.",
    "overtime": "Approved overtime minutes by work date.",
    "expenses": "Approved claims (including those being or already reimbursed) by approval month; "
    "reimbursed amounts only where a reimbursement was recorded.",
    "assets": "Current asset statuses.",
}


def _months_between(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month + 1


def _suppress(rows: list[dict], k: int, key: str = "count") -> list[dict]:
    """Hide counts between 1 and k-1; if exactly one is hidden, also hide the next smallest
    so it cannot be derived from the total."""
    hidden = [r for r in rows if 0 < (r[key] or 0) < k]
    for r in hidden:
        r[key], r["suppressed"] = None, True
    if len(hidden) == 1:
        visible = sorted((r for r in rows if r.get(key)), key=lambda r: r[key])
        if visible:
            visible[0][key], visible[0]["suppressed"] = None, True
    for r in rows:
        r.setdefault("suppressed", False)
    return rows


class _Q:
    """Shared SQL fragments with the population filter bound once."""

    def __init__(self, tenant_id: uuid.UUID, department_id: uuid.UUID | None, location_id: uuid.UUID | None):
        self.params: dict[str, Any] = {"t": tenant_id}
        filters = ""
        if department_id:
            filters += " AND e.department_id = :dept"
            self.params["dept"] = department_id
        if location_id:
            filters += " AND e.location_id = :loc"
            self.params["loc"] = location_id
        # Only fixed fragments are interpolated; every value is a bound parameter.
        self.pop = f"""
            WITH exits AS (
                SELECT employee_id, max(exit_date) AS exit_date
                FROM offboarding_records
                WHERE tenant_id = :t AND status <> 'cancelled' AND (status = 'completed' OR finalized_at IS NOT NULL)
                GROUP BY employee_id
            ), pop AS (
                SELECT e.id, e.date_of_joining AS doj, x.exit_date, e.employment_type, e.department_id,
                       e.location_id, (e.status = 'exited' AND x.exit_date IS NULL) AS exit_unknown
                FROM employees e LEFT JOIN exits x ON x.employee_id = e.id
                WHERE e.tenant_id = :t AND e.archived_at IS NULL{filters}
            )
        """  # noqa: S608

    def run(self, db: Session, sql: str, **params: Any) -> list[Any]:
        return list(db.execute(text(self.pop + sql), {**self.params, **params}).all())


def _section(key: str, title: str, **data: Any) -> Section:
    return Section(key=key, title=title, definition=DEFINITIONS[key], available=True, data=data)


def _unavailable(key: str, title: str, reason: str) -> Section:
    return Section(key=key, title=title, definition=DEFINITIONS[key], available=False, reason=reason, data={})


def _gate(db: Session, ctx: AuthContext, feature: str, perms: tuple[Perm, ...]) -> str | None:
    if not ctx.has_any(*perms):
        return "no_permission"
    if not entitlements.allowed(db, ctx.tenant_id, feature):
        return "not_in_plan"
    return None


def _rate(part: int, whole: float) -> float | None:
    return round(part * 100 / whole, 2) if whole > 0 else None


def _attrition(
    db: Session,
    q: "_Q",
    months: list[Any],
    start: date,
    end: date,
    k: int,
    filtered: bool,
    counted: str,
) -> Section:
    """Attrition and retention from the same monthly rows as the headcount trend (``months``:
    month_start, month_end, closing headcount, joiners, exits)."""
    before = start - timedelta(days=1)
    cohort, retained = q.run(
        db,
        f"""
        SELECT count(*) FILTER (WHERE {counted.replace(":d", ":before")}),
               count(*) FILTER (WHERE {counted.replace(":d", ":before")}
                                AND (p.exit_date IS NULL OR p.exit_date > :end))
        FROM pop p
        """,  # noqa: S608 (constant fragments only)
        before=before,
        end=end,
    )[0]
    opening = cohort
    series: list[dict[str, Any]] = []
    averages: list[float] = []
    total_exits = 0
    for row in months:
        closing, exits = row[2], row[4]
        average = (opening + closing) / 2
        averages.append(average)
        total_exits += exits
        hidden = filtered and 0 < exits < k  # the rate would reveal a suppressed exit count
        series.append(
            {
                "month": row[0].strftime("%Y-%m"),
                "opening": opening,
                "closing": closing,
                "average": round(average, 1),
                "rate_pct": None if hidden else _rate(exits, average),
                "suppressed": hidden,
            }
        )
        opening = closing
    period_average = sum(averages) / len(averages) if averages else 0.0
    period_rate = _rate(total_exits, period_average)
    n_months = len(months)
    leavers = cohort - retained
    retention_hidden = cohort < k or (filtered and 0 < leavers < k)
    return _section(
        "attrition",
        "Attrition and retention",
        monthly=series,
        months=n_months,
        exits=total_exits,
        average_headcount=round(period_average, 1),
        period_rate_pct=period_rate,
        annualised_rate_pct=round(period_rate * 12 / n_months, 2) if period_rate is not None and n_months else None,
        retention={
            "cohort_date": before,
            "cohort": None if retention_hidden else cohort,
            "retained": None if retention_hidden else retained,
            "rate_pct": None if retention_hidden else _rate(retained, cohort),
            "suppressed": retention_hidden,
        },
    )


def people(
    db: Session,
    ctx: AuthContext,
    *,
    start: date | None,
    end: date | None,
    department_id: uuid.UUID | None,
    location_id: uuid.UUID | None,
) -> AnalyticsOut:
    if not ctx.has(Perm.ANALYTICS_READ):
        raise PermissionDeniedError("You cannot view people analytics")
    today = company_today(db, ctx.tenant_id)
    end = min(end or today, today)
    if start is None:  # the last 12 calendar months, including the current one
        year, month = divmod(end.year * 12 + end.month - 1 - 11, 12)
        start = date(year, month + 1, 1)
    if start > end:
        raise ValidationFailedError("The start date is after the end date")
    if _months_between(start, end) > MAX_MONTHS:
        raise ValidationFailedError(f"Choose a range of at most {MAX_MONTHS} months")
    for model, value, field in ((Department, department_id, "department_id"), (Location, location_id, "location_id")):
        if value and not db.scalar(select(model.id).where(model.id == value, model.tenant_id == ctx.tenant_id)):
            raise ValidationFailedError("Invalid filter", details=[{"field": field, "message": "Unknown value"}])
    k = load_settings(db, ctx.tenant_id).analytics_min_group_size
    tz = db.scalar(select(Tenant.timezone).where(Tenant.id == ctx.tenant_id)) or "UTC"
    q = _Q(ctx.tenant_id, department_id, location_id)
    filtered = bool(department_id or location_id)

    counted = "p.doj <= :d AND (p.exit_date IS NULL OR p.exit_date > :d) AND NOT p.exit_unknown"
    headcount = q.run(db, f"SELECT count(*) FROM pop p WHERE {counted}", d=end)[0][0]  # noqa: S608 (constant)
    unknown_exits = q.run(db, "SELECT count(*) FROM pop p WHERE p.exit_unknown")[0][0]
    base = {
        "start": start,
        "end": end,
        "timezone": tz,
        "department_id": department_id,
        "location_id": location_id,
        "min_group_size": k,
        "headcount": headcount,
        "data_quality": {"exited_without_exit_date": unknown_exits},
        "generated_at": datetime.now(UTC),
    }
    if filtered and headcount < k:
        return AnalyticsOut(**base, headcount_hidden=True, sections=[])

    sections: list[Section] = []
    months = q.run(
        db,
        """
        , months AS (
            SELECT ms::date AS month_start, LEAST((ms + interval '1 month - 1 day')::date, :end) AS month_end
            FROM generate_series(date_trunc('month', CAST(:start AS date)), date_trunc('month', CAST(:end AS date)),
                                 interval '1 month') AS ms
        )
        SELECT m.month_start, m.month_end,
            (SELECT count(*) FROM pop p WHERE p.doj <= m.month_end
                AND (p.exit_date IS NULL OR p.exit_date > m.month_end) AND NOT p.exit_unknown) AS headcount,
            (SELECT count(*) FROM pop p WHERE p.doj BETWEEN GREATEST(m.month_start, :start) AND m.month_end) AS joiners,
            (SELECT count(*) FROM pop p WHERE p.exit_date BETWEEN GREATEST(m.month_start, :start) AND m.month_end)
                AS exits
        FROM months m ORDER BY m.month_start
        """,
        start=start,
        end=end,
    )
    sections.append(
        _section(
            "headcount_trend",
            "Headcount",
            series=[{"month": r[0].strftime("%Y-%m"), "headcount": r[2]} for r in months],
        )
    )
    exits_rows = [{"month": r[0].strftime("%Y-%m"), "count": r[4]} for r in months]
    joiner_rows = [{"month": r[0].strftime("%Y-%m"), "count": r[3]} for r in months]
    if filtered:  # in a small part of the company a monthly count can identify a person
        for monthly in (exits_rows, joiner_rows):
            for r in monthly:
                if 0 < r["count"] < k:
                    r["count"], r["suppressed"] = None, True
    sections.append(
        _section(
            "movement",
            "Joiners and exits",
            joiners=joiner_rows,
            exits=exits_rows,
            total_joiners=sum(r[3] for r in months),
            total_exits=sum(r[4] for r in months),
        )
    )
    sections.append(_attrition(db, q, months, start, end, k, filtered, counted))

    def breakdown(join: str, label: str) -> list[dict]:
        rows = q.run(
            db,
            f"SELECT {label}, count(*) FROM pop p {join} WHERE {counted} GROUP BY {label} ORDER BY count(*) DESC",  # noqa: S608
            d=end,
        )
        return _suppress([{"label": r[0] or "Not set", "count": r[1]} for r in rows], k)

    sections.append(
        _section(
            "breakdown",
            "Workforce on the end date",
            by_department=breakdown("LEFT JOIN departments x ON x.id = p.department_id", "x.name"),
            by_location=breakdown("LEFT JOIN locations x ON x.id = p.location_id", "x.name"),
            by_employment_type=breakdown("", "p.employment_type"),
        )
    )
    tenure = q.run(
        db,
        f"""
        SELECT CASE
            WHEN age(:d, p.doj) < interval '1 year' THEN 'Under 1 year'
            WHEN age(:d, p.doj) < interval '3 years' THEN '1–3 years'
            WHEN age(:d, p.doj) < interval '5 years' THEN '3–5 years'
            WHEN age(:d, p.doj) < interval '10 years' THEN '5–10 years'
            ELSE '10+ years' END AS bucket, count(*)
        FROM pop p WHERE {counted} GROUP BY bucket
        """,  # noqa: S608
        d=end,
    )
    order = ["Under 1 year", "1–3 years", "3–5 years", "5–10 years", "10+ years"]
    found = dict((r[0], r[1]) for r in tenure)
    sections.append(
        _section(
            "tenure",
            "Tenure",
            buckets=_suppress([{"label": b, "count": found.get(b, 0)} for b in order], k),
        )
    )
    onb = q.run(
        db,
        """
        SELECT count(*),
               count(*) FILTER (WHERE r.status = 'completed'),
               count(*) FILTER (WHERE r.status = 'completed' AND r.target_date IS NOT NULL
                                AND (r.completed_at AT TIME ZONE :tz)::date <= r.target_date),
               avg(((r.completed_at AT TIME ZONE :tz)::date - r.start_date)) FILTER (WHERE r.status = 'completed'),
               count(*) FILTER (WHERE r.status IN ('not_started', 'in_progress'))
        FROM onboarding_records r JOIN pop p ON p.id = r.employee_id
        WHERE r.tenant_id = :t AND r.start_date BETWEEN :start AND :end AND r.status <> 'cancelled'
        """,
        start=start,
        end=end,
        tz=tz,
    )[0]
    started, completed, on_time, avg_days, open_ = onb
    sections.append(
        _section(
            "onboarding",
            "Onboarding completion",
            started=started,
            completed=completed,
            open=open_,
            completion_rate=round(completed * 100 / started, 1) if started else None,
            on_time_rate=round(on_time * 100 / completed, 1) if completed else None,
            average_days_to_complete=round(float(avg_days), 1) if avg_days is not None else None,
        )
    )

    # Module sections: shown only when the plan includes the module and the user may see it.
    reason = _gate(db, ctx, LEAVE, (Perm.LEAVE_READ_ALL,))
    if reason:
        sections.append(_unavailable("leave", "Leave utilisation", reason))
    else:
        rows = q.run(
            db,
            """
            SELECT lt.name, sum(lr.days), count(DISTINCT lr.employee_id)
            FROM leave_requests lr JOIN pop p ON p.id = lr.employee_id JOIN leave_types lt ON lt.id = lr.leave_type_id
            WHERE lr.tenant_id = :t AND lr.status = 'approved' AND lr.start_date BETWEEN :start AND :end
            GROUP BY lt.name ORDER BY sum(lr.days) DESC
            """,
            start=start,
            end=end,
        )
        by_type = [{"label": x[0], "days": Decimal(x[1]), "count": x[2]} for x in rows]
        _suppress(by_type, k)
        for item in by_type:
            if item["suppressed"]:
                item["days"] = None
        total_days = sum((Decimal(r[1]) for r in rows), Decimal(0))
        sections.append(
            _section(
                "leave",
                "Leave utilisation",
                by_type=by_type,
                total_days=total_days,
                days_per_employee=round(total_days / headcount, 2) if headcount else None,
            )
        )

    reason = _gate(db, ctx, TIME_TRACKING, (Perm.ATTENDANCE_READ_ALL,))
    if reason:
        sections.append(_unavailable("attendance", "Attendance", reason))
    else:
        rows = q.run(
            db,
            """
            SELECT to_char(a.work_date, 'YYYY-MM'),
                   count(*) FILTER (WHERE a.status IN ('present', 'late', 'half_day', 'absent', 'missing_punch')),
                   count(*) FILTER (WHERE a.status IN ('present', 'late', 'half_day')),
                   count(*) FILTER (WHERE a.status = 'late'),
                   count(*) FILTER (WHERE a.status = 'absent'),
                   avg(a.worked_minutes) FILTER (WHERE a.status IN ('present', 'late'))
            FROM daily_attendance_summaries a JOIN pop p ON p.id = a.employee_id
            WHERE a.tenant_id = :t AND a.work_date BETWEEN :start AND :end AND a.is_working_day
            GROUP BY 1 ORDER BY 1
            """,
            start=start,
            end=end,
        )
        sections.append(
            _section(
                "attendance",
                "Attendance",
                series=[
                    {
                        "month": r[0],
                        "expected_days": r[1],
                        "present_days": r[2],
                        "late_days": r[3],
                        "absent_days": r[4],
                        "present_rate": round(r[2] * 100 / r[1], 1) if r[1] else None,
                        "average_worked_hours": round(float(r[5]) / 60, 2) if r[5] is not None else None,
                    }
                    for r in rows
                ],
            )
        )

    reason = _gate(db, ctx, OVERTIME, (Perm.ATTENDANCE_READ_ALL,))
    if reason:
        sections.append(_unavailable("overtime", "Overtime", reason))
    else:
        rows = q.run(
            db,
            """
            SELECT to_char(o.work_date, 'YYYY-MM'), sum(o.approved_minutes), count(DISTINCT o.employee_id)
            FROM overtime_requests o JOIN pop p ON p.id = o.employee_id
            WHERE o.tenant_id = :t AND o.status = 'approved' AND o.work_date BETWEEN :start AND :end
            GROUP BY 1 ORDER BY 1
            """,
            start=start,
            end=end,
        )
        series = [{"month": x[0], "hours": round((x[1] or 0) / 60, 1), "count": x[2]} for x in rows]
        for item in series:
            if 0 < item["count"] < k:
                item["count"], item["hours"], item["suppressed"] = None, None, True
        sections.append(_section("overtime", "Overtime", series=series))

    reason = _gate(db, ctx, EXPENSES, (Perm.EXPENSES_READ_ALL,))
    if reason:
        sections.append(_unavailable("expenses", "Expenses", reason))
    else:
        rows = q.run(
            db,
            """
            SELECT to_char((c.reviewed_at AT TIME ZONE :tz)::date, 'YYYY-MM'), c.currency, count(*),
                   sum(c.total_amount), sum(c.total_amount) FILTER (WHERE c.status = 'reimbursed')
            FROM expense_claims c JOIN pop p ON p.id = c.employee_id
            WHERE c.tenant_id = :t AND c.status IN ('approved', 'reimbursement_processing', 'reimbursed')
              AND (c.reviewed_at AT TIME ZONE :tz)::date BETWEEN :start AND :end
            GROUP BY 1, 2 ORDER BY 1, 2
            """,
            start=start,
            end=end,
            tz=tz,
        )
        sections.append(
            _section(
                "expenses",
                "Expenses",
                series=[
                    {
                        "month": r[0],
                        "currency": r[1],
                        "claims": r[2],
                        "approved_amount": Decimal(r[3] or 0),
                        "reimbursed_amount": Decimal(r[4] or 0),
                    }
                    for r in rows
                ],
            )
        )

    reason = _gate(db, ctx, ASSETS, (Perm.ASSETS_READ, Perm.ASSETS_MANAGE))
    if reason:
        sections.append(_unavailable("assets", "Assets", reason))
    else:
        statuses = db.execute(
            text("SELECT status, count(*) FROM assets WHERE tenant_id = :t GROUP BY status"), {"t": ctx.tenant_id}
        ).all()
        sections.append(_section("assets", "Assets", by_status={r[0]: r[1] for r in statuses}))
    return AnalyticsOut(**base, headcount_hidden=False, sections=sections)
