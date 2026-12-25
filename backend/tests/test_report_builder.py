"""Custom report builder (Phase 8): catalog-only definitions, typed filters, grouping and totals,
sensitive fields, chart rules, private-by-default sharing to roles, queued formula-safe exports,
tenant isolation and plan gating."""

from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import Notification, Role
from app.services import report_library_service
from tests.conftest import auth_headers

R = RoleCode
URL = "/api/v1/report-builder"


def definition(**kw):
    return {"source": "employees", "fields": ["employee_code", "employee_name", "department"], **kw}


def preview(client, user, d):
    return client.post(f"{URL}/preview", json=d, headers=auth_headers(user))


def save(client, user, d=None, name="Engineering list"):
    r = client.post(f"{URL}/reports", json={"name": name, "definition": d or definition()}, headers=auth_headers(user))
    assert r.status_code == 201, r.text
    return r.json()


def test_catalog_marks_availability(client, acme):
    sources = {
        s["key"]: s for s in client.get(f"{URL}/sources", headers=auth_headers(acme.users[R.HR_EXECUTIVE])).json()
    }
    assert sources["employees"]["available"] and not sources["expenses"]["available"]
    fields = {f["id"]: f for f in sources["employees"]["fields"]}
    assert fields["annual_ctc"]["sensitivity"] == "compensation" and fields["annual_ctc"]["available"] is False
    assert "password_hash" not in fields and "date_of_birth" not in fields
    for role in (R.MANAGER, R.EMPLOYEE, R.FINANCE):
        assert client.get(f"{URL}/sources", headers=auth_headers(acme.users[role])).status_code == 403


def test_detail_preview_with_filters(client, acme):
    hr = acme.users[R.HR_ADMIN]
    fin = str(acme.departments["FIN"].id)
    r = preview(client, hr, definition(filters=[{"field": "department", "op": "eq", "value": fin}]))
    assert r.status_code == 200, r.text
    body = r.json()
    assert [c["label"] for c in body["columns"]] == ["Employee code", "Employee", "Department"]
    assert [row[1] for row in body["rows"]] == ["Omar Outsider"] and body["truncated"] is False
    r = preview(
        client,
        hr,
        definition(
            filters=[{"field": "employee_name", "op": "contains", "value": "%"}],
            sort=[{"key": "employee_code", "direction": "desc"}],
        ),
    )
    assert r.status_code == 200 and r.json()["rows"] == []  # wildcards are matched literally


def test_grouping_totals_and_charts(client, acme):
    hr = acme.users[R.HR_ADMIN]
    d = {
        "source": "employees",
        "group_by": [{"field": "department"}],
        "aggregations": [{"fn": "count"}, {"fn": "sum", "field": "annual_ctc"}],
        "sort": [{"key": "agg:0", "direction": "desc"}],
        "chart": "bar",
    }
    r = preview(client, hr, d)
    assert r.status_code == 200, r.text
    rows = r.json()["rows"]
    assert [(row[0], row[1]) for row in rows] == [("Engineering", 9), ("Finance", 1)]
    kpi = preview(client, hr, {"source": "employees", "aggregations": [{"fn": "count"}], "chart": "kpi"}).json()
    assert kpi["rows"] == [[10]]
    bad_charts = [
        {**d, "chart": "kpi"},
        {**d, "chart": "pie"},  # two totals
        {**d, "chart": "line"},  # not a date group
        {"source": "employees", "fields": ["employee_code"], "chart": "bar"},
    ]
    for b in bad_charts:
        assert preview(client, hr, b).status_code == 422, b
    month = {
        "source": "employees",
        "group_by": [{"field": "date_of_joining", "bucket": "year"}],
        "aggregations": [{"fn": "count"}],
        "chart": "line",
    }
    r = preview(client, hr, month)
    assert r.status_code == 200, r.text
    assert r.json()["rows"] == [["2024-01-01", 10]]


def test_only_catalog_identifiers_and_typed_values(client, acme, globex):
    hr = acme.users[R.HR_ADMIN]
    bad = [
        definition(fields=["password_hash"]),
        definition(fields=["employee_code; DROP TABLE employees"]),
        definition(source="users"),
        definition(source="pg_catalog.pg_user"),
        definition(filters=[{"field": "department", "op": "contains", "value": "Eng"}]),
        definition(filters=[{"field": "department", "op": "eq", "value": "1 OR 1=1"}]),
        definition(filters=[{"field": "department", "op": "eq", "value": str(globex.departments["ENG"].id)}]),
        definition(filters=[{"field": "date_of_joining", "op": "after", "value": "yesterday"}]),
        definition(filters=[{"field": "status", "op": "eq", "value": "fired"}]),
        definition(sort=[{"key": "employee_code DESC; --"}]),
        definition(sort=[{"key": "work_email"}]),  # not one of the columns
        {"source": "attendance", "fields": ["employee_code"]},  # needs a period
        {"source": "attendance", "fields": ["employee_code"], "date_range": {"period": "last_year"}},  # > 93 days
        {**definition(), "sql": "select 1"},
        {
            **definition(),
            "fields": ["employee_code"],
            "filters": [{"field": "x", "op": "eq", "value": 1, "raw": "1=1"}],
        },
    ]
    for d in bad:
        assert preview(client, hr, d).status_code == 422, d


def test_compensation_needs_its_permission(client, acme):
    d = definition(fields=["employee_code", "annual_ctc"])
    assert preview(client, acme.users[R.HR_ADMIN], d).status_code == 200
    r = preview(client, acme.users[R.HR_EXECUTIVE], d)
    assert r.status_code == 403
    grouped = {"source": "employees", "aggregations": [{"fn": "avg", "field": "annual_ctc"}], "chart": "kpi"}
    assert preview(client, acme.users[R.HR_EXECUTIVE], grouped).status_code == 403
    filtered = definition(filters=[{"field": "annual_ctc", "op": "gt", "value": 1000000}])
    assert preview(client, acme.users[R.HR_EXECUTIVE], filtered).status_code == 403


def test_private_by_default_and_role_sharing(client, db, acme, globex):
    hr = acme.users[R.HR_ADMIN]
    exec_ = acme.users[R.HR_EXECUTIVE]
    rep = save(client, hr)
    assert rep["visibility"] == "private"
    assert client.get(f"{URL}/reports", headers=auth_headers(exec_)).json() == []
    assert client.get(f"{URL}/reports/{rep['id']}", headers=auth_headers(exec_)).status_code == 404
    exec_role = db.scalar(select(Role.id).where(Role.code == "hr_executive", Role.tenant_id.is_(None)))
    # Sharing needs reports:share, only the owner shares, and only company roles.
    assert (
        client.put(
            f"{URL}/reports/{rep['id']}/sharing",
            json={"visibility": "shared", "role_ids": [exec_role]},
            headers=auth_headers(exec_),
        ).status_code
        == 403
    )
    assert (
        client.put(
            f"{URL}/reports/{rep['id']}/sharing",
            json={"visibility": "shared", "role_ids": []},
            headers=auth_headers(hr),
        ).status_code
        == 422
    )
    platform_role = db.scalar(select(Role.id).where(Role.scope == "platform"))
    assert (
        client.put(
            f"{URL}/reports/{rep['id']}/sharing",
            json={"visibility": "shared", "role_ids": [platform_role]},
            headers=auth_headers(hr),
        ).status_code
        == 422
    )
    r = client.put(
        f"{URL}/reports/{rep['id']}/sharing",
        json={"visibility": "shared", "role_ids": [exec_role]},
        headers=auth_headers(hr),
    )
    assert r.status_code == 200 and r.json()["visibility"] == "shared"
    seen = client.get(f"{URL}/reports", headers=auth_headers(exec_)).json()
    assert [x["id"] for x in seen] == [rep["id"]] and seen[0]["can_edit"] is False and seen[0]["shared_role_ids"] == []
    assert client.post(f"{URL}/reports/{rep['id']}/run", headers=auth_headers(exec_)).status_code == 200
    # Viewers cannot change it but may copy it privately.
    assert (
        client.put(
            f"{URL}/reports/{rep['id']}",
            json={"name": "Hijack", "definition": definition()},
            headers=auth_headers(exec_),
        ).status_code
        == 403
    )
    assert client.delete(f"{URL}/reports/{rep['id']}", headers=auth_headers(exec_)).status_code == 403
    copy = client.post(f"{URL}/reports/{rep['id']}/clone", headers=auth_headers(exec_)).json()
    assert copy["is_owner"] and copy["visibility"] == "private"
    # Never across companies.
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"{URL}/reports/{rep['id']}", headers=g).status_code == 404
    assert client.get(f"{URL}/reports", headers=g).json() == []
    # A shared viewer whose role loses the data permission no longer sees data.
    comp = save(client, hr, definition(fields=["employee_code", "annual_ctc"]), name="Pay list")
    client.put(
        f"{URL}/reports/{comp['id']}/sharing",
        json={"visibility": "shared", "role_ids": [exec_role]},
        headers=auth_headers(hr),
    )
    assert client.post(f"{URL}/reports/{comp['id']}/run", headers=auth_headers(exec_)).status_code == 403


def test_export_is_queued_formula_safe_and_private(client, db, acme, factory):
    factory.employee(acme, first_name='=HYPERLINK("x")', last_name="Evil")
    hr_user = acme.users[R.HR_ADMIN]
    hr = auth_headers(hr_user)
    rep = save(client, hr_user, definition(fields=["employee_code", "employee_name"]))
    r = client.post(f"{URL}/reports/{rep['id']}/export", headers=hr)
    assert r.status_code == 202 and r.json()["status"] == "queued" and r.json()["report_title"] == "Engineering list"
    assert report_library_service.process_runs(db) == 1
    runs = client.get(f"{URL}/exports", headers=hr).json()["items"]
    assert len(runs) == 1 and runs[0]["status"] == "succeeded" and runs[0]["row_count"] == 11
    csv = client.get(f"{URL}/exports/{runs[0]['id']}/download", headers=hr)
    assert csv.status_code == 200 and csv.text.startswith("Employee code,Employee")
    assert "'=HYPERLINK" in csv.text and "\n=HYPERLINK" not in csv.text and ",=HYPERLINK" not in csv.text
    assert db.scalar(select(Notification).where(Notification.type == "report.ready")).recipient_user_id == hr_user.id
    other = auth_headers(acme.users[R.COMPANY_ADMIN])
    assert client.get(f"{URL}/exports/{runs[0]['id']}/download", headers=other).status_code == 404
    # The export queue re-checks the report: deleting it fails a queued export.
    r2 = client.post(f"{URL}/reports/{rep['id']}/export", headers=hr).json()
    client.delete(f"{URL}/reports/{rep['id']}", headers=hr)
    report_library_service.process_runs(db)
    failed = client.get(f"/api/v1/reports/library/runs/{r2['id']}", headers=hr).json()
    assert failed["status"] == "failed" and failed["report_title"] == "Custom report (deleted)"
    # HR executives can build but not export.
    rep2 = save(client, acme.users[R.HR_EXECUTIVE])
    assert (
        client.post(f"{URL}/reports/{rep2['id']}/export", headers=auth_headers(acme.users[R.HR_EXECUTIVE])).status_code
        == 403
    )


def test_plan_gating(client, factory):
    fx = factory.org("small", plan="strength")
    admin = factory.user(fx, R.COMPANY_ADMIN)
    assert client.get(f"{URL}/sources", headers=auth_headers(admin)).status_code == 403
