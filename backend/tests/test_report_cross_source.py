"""Cross-source reports (Phase 9): per-employee related measures from leave, expenses and assets on
the Employees source. Values are checked against fixture rows; each measure keeps its own company
filter (a row from another company is never counted, even if it names this company's employee),
needs its module's permission, and works with grouping and totals."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from app.core.permissions import RoleCode as R
from app.models import ExpenseClaim, LeaveRequest, LeaveType
from tests.test_report_builder import preview


def leave_type(db, fx, code="CL"):
    lt = LeaveType(id=uuid.uuid4(), tenant_id=fx.org.id, name=f"Casual {code}", code=code)
    db.add(lt)
    db.flush()
    return lt


def leave(db, tenant_id, emp, lt, start, days, status="approved"):
    db.add(
        LeaveRequest(
            id=uuid.uuid4(),
            tenant_id=tenant_id,
            employee_id=emp.id,
            leave_type_id=lt.id,
            start_date=start,
            end_date=start + timedelta(days=int(days) - 1 if days >= 1 else 0),
            days=Decimal(str(days)),
            status=status,
        )
    )


def claim(db, fx, emp, amount, status, submitted):
    db.add(
        ExpenseClaim(
            id=uuid.uuid4(),
            tenant_id=fx.org.id,
            number=f"EXP-{uuid.uuid4().hex[:8]}",
            employee_id=emp.id,
            title="Trip",
            currency="INR",
            total_amount=Decimal(amount),
            status=status,
            submitted_at=submitted,
        )
    )


def fixture_rows(db, acme, globex):
    today = datetime.now(UTC).date()
    this_year = date(today.year, 1, 1)
    me, outsider = acme.employees["me"], acme.employees["outsider"]
    lt = leave_type(db, acme)
    leave(db, acme.org.id, me, lt, this_year, 2)
    leave(db, acme.org.id, me, lt, this_year + timedelta(days=10), 1.5)
    leave(db, acme.org.id, me, lt, this_year + timedelta(days=20), 3, status="rejected")  # not approved
    leave(db, acme.org.id, me, lt, date(today.year - 1, 6, 1), 4)  # last year
    leave(db, acme.org.id, outsider, lt, this_year, 1)
    # A corrupted row in another company that points at Acme's employee: never counted.
    glt = leave_type(db, globex, "GL")
    leave(db, globex.org.id, me, glt, this_year, 9)
    jan = datetime(today.year, 1, 15, tzinfo=UTC)
    claim(db, acme, me, "1200.50", "approved", jan)
    claim(db, acme, me, "300.00", "reimbursed", jan)
    claim(db, acme, me, "999.00", "submitted", jan)  # not approved yet
    db.commit()


def by_name(rows, name_index=0):
    return {r[name_index]: r[1:] for r in rows}


def test_related_measures_per_employee(client, db, acme, globex):
    fixture_rows(db, acme, globex)
    d = {
        "source": "employees",
        "fields": ["employee_name", "leave_days_this_year", "expenses_approved_this_year", "assets_held"],
        "sort": [{"key": "employee_name", "direction": "asc"}],
    }
    r = preview(client, acme.users[R.COMPANY_ADMIN], d)  # holds every module permission
    assert r.status_code == 200, r.text
    body = r.json()
    assert [c["label"] for c in body["columns"]][1:] == [
        "Approved leave days (this year)",
        "Approved expense claims (this year)",
        "Assets currently held",
    ]
    rows = by_name(body["rows"])
    assert [float(v) for v in rows["Esha Employee"]] == [3.5, 1500.5, 0]
    assert [float(v) for v in rows["Omar Outsider"]] == [1.0, 0, 0]
    assert [float(v) for v in rows["Maya Manager"]] == [0, 0, 0]


def test_measures_group_filter_and_total(client, db, acme, globex):
    fixture_rows(db, acme, globex)
    hr = acme.users[R.HR_ADMIN]
    grouped = {
        "source": "employees",
        "group_by": [{"field": "department"}],
        "aggregations": [{"fn": "sum", "field": "leave_days_this_year"}, {"fn": "count"}],
    }
    r = preview(client, hr, grouped)
    assert r.status_code == 200, r.text
    totals = {row[0]: float(row[1]) for row in r.json()["rows"]}
    assert totals["Finance"] == 1.0 and sum(totals.values()) == 4.5
    filtered = {
        "source": "employees",
        "fields": ["employee_name"],
        "filters": [{"field": "leave_days_this_year", "op": "gt", "value": 2}],
    }
    assert [row[0] for row in preview(client, hr, filtered).json()["rows"]] == ["Esha Employee"]


def test_measures_need_their_module_permission(client, acme):
    """HR Executive can report on employees but not on expense claims."""
    from tests.conftest import auth_headers
    from tests.test_report_builder import URL

    sources = client.get(f"{URL}/sources", headers=auth_headers(acme.users[R.HR_EXECUTIVE])).json()
    fields = {f["id"]: f for f in next(s for s in sources if s["key"] == "employees")["fields"]}
    assert fields["expenses_approved_this_year"]["available"] is False
    assert fields["leave_days_this_year"]["available"] is True
    d = {"source": "employees", "fields": ["employee_name", "expenses_approved_this_year"]}
    assert preview(client, acme.users[R.HR_EXECUTIVE], d).status_code == 403


def test_measures_respect_plan_features(client, db, acme, monkeypatch):
    from app.billing import entitlements
    from app.billing.features import EXPENSES

    real = entitlements.allowed
    monkeypatch.setattr(entitlements, "allowed", lambda db_, t, f: False if f == EXPENSES else real(db_, t, f))
    d = {"source": "employees", "fields": ["employee_name", "expenses_approved_this_year"]}
    assert preview(client, acme.users[R.HR_ADMIN], d).status_code == 403
