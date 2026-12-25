from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AuditLog, TenantMembership
from tests.conftest import auth_headers

URL = "/api/v1/employees"


def payload(code="NEW001", **extra):
    return {
        "employee_code": code,
        "first_name": "Nina",
        "last_name": "Newhire",
        "work_email": f"{code.lower()}@Example.com",
        "date_of_joining": "2026-02-01",
        "employment_type": "full_time",
        **extra,
    }


class TestCreate:
    def test_create_and_fetch(self, client, acme, db):
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        r = client.post(
            URL,
            headers=h,
            json=payload(
                department_id=str(acme.departments["ENG"].id),
                manager_id=str(acme.employees["manager"].id),
                annual_ctc="1500000.50",
            ),
        )
        assert r.status_code == 201, r.text
        body = r.json()
        assert body["work_email"] == "new001@example.com"
        assert body["department"]["name"] == "Engineering"
        assert body["manager"]["full_name"] == "Maya Manager"
        assert body["status"] == "probation"
        assert body["version"] == 1
        assert client.get(f"{URL}/{body['id']}", headers=h).json()["annual_ctc"] == "1500000.50"

        log = db.scalar(
            select(AuditLog).where(AuditLog.resource_id == body["id"], AuditLog.action == "employee.created")
        )
        assert log.meta["annual_ctc"] == {"redacted": True}
        assert log.meta["first_name"] == {"from": None, "to": "Nina"}

    def test_duplicate_code_or_email_conflicts(self, client, acme):
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        assert client.post(URL, headers=h, json=payload()).status_code == 201
        r = client.post(URL, headers=h, json=payload())
        assert r.status_code == 409
        assert {d["field"] for d in r.json()["error"]["details"]} == {"employee_code", "work_email"}

    def test_validation_errors_are_field_level(self, client, acme):
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        r = client.post(URL, headers=h, json=payload(work_email="not-an-email", employee_code="bad code!"))
        assert r.status_code == 422
        fields = {d["field"] for d in r.json()["error"]["details"]}
        assert {"work_email", "employee_code"} <= fields

    def test_rejects_underage_and_future_birth_dates(self, client, acme):
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        assert client.post(URL, headers=h, json=payload(date_of_birth="2020-01-01")).status_code == 422
        assert client.post(URL, headers=h, json=payload(date_of_birth="2999-01-01")).status_code == 422


class TestSearch:
    def test_pagination(self, client, acme, factory):
        for i in range(30):
            factory.employee(acme, first_name="Bulk", last_name=f"Row{i:02d}")
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        page1 = client.get(URL, params={"q": "bulk", "page_size": 10, "sort": "name"}, headers=h).json()
        page3 = client.get(URL, params={"q": "bulk", "page_size": 10, "page": 3, "sort": "name"}, headers=h).json()
        assert page1["total"] == 30 and page1["pages"] == 3
        assert [i["last_name"] for i in page1["items"]][:2] == ["Row00", "Row01"]
        assert [i["last_name"] for i in page3["items"]][-1] == "Row29"

    def test_search_matches_name_code_and_email(self, client, acme):
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        outsider = acme.employees["outsider"]
        for q in ("omar", "OUTSIDER", "omar outs", outsider.employee_code.lower(), outsider.work_email[:10]):
            names = [i["full_name"] for i in client.get(URL, params={"q": q}, headers=h).json()["items"]]
            assert "Omar Outsider" in names, q

    def test_like_wildcards_are_escaped(self, client, acme):
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        assert client.get(URL, params={"q": "%"}, headers=h).json()["total"] == 0
        assert client.get(URL, params={"q": "_"}, headers=h).json()["total"] == 0

    def test_filters_and_sorting(self, client, acme):
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        fin = client.get(URL, params={"department_id": str(acme.departments["FIN"].id)}, headers=h).json()
        assert [i["full_name"] for i in fin["items"]] == ["Omar Outsider"]
        reports = client.get(URL, params={"manager_id": str(acme.employees["manager"].id)}, headers=h).json()
        assert {i["full_name"] for i in reports["items"]} == {"Ravi Report", "Esha Employee"}
        desc = client.get(URL, params={"sort": "employee_code", "order": "desc"}, headers=h).json()["items"]
        codes = [i["employee_code"] for i in desc]
        assert codes == sorted(codes, reverse=True)

    def test_invalid_query_params(self, client, acme):
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        assert client.get(URL, params={"page_size": 1000}, headers=h).status_code == 422
        assert client.get(URL, params={"sort": "password"}, headers=h).status_code == 422
        assert client.get(URL, params={"order": "sideways"}, headers=h).status_code == 422


class TestUpdate:
    def test_partial_update_and_audit(self, client, acme, db):
        emp = acme.employees["outsider"]
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        version = emp.version
        r = client.patch(f"{URL}/{emp.id}", headers=h, json={"version": version, "status": "on_notice"})
        assert r.status_code == 200
        assert r.json()["status"] == "on_notice" and r.json()["version"] == version + 1
        log = db.scalar(
            select(AuditLog).where(AuditLog.resource_id == str(emp.id), AuditLog.action == "employee.updated")
        )
        assert log.meta == {"status": {"from": "active", "to": "on_notice"}}

    def test_stale_version_is_rejected(self, client, acme):
        emp = acme.employees["outsider"]
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        assert (
            client.patch(f"{URL}/{emp.id}", headers=h, json={"version": 1, "phone": "+91 12345 67890"}).status_code
            == 200
        )
        r = client.patch(f"{URL}/{emp.id}", headers=h, json={"version": 1, "phone": "+91 00000 00000"})
        assert r.status_code == 409
        assert r.json()["error"]["code"] == "stale_version"

    def test_required_fields_cannot_be_nulled(self, client, acme):
        emp = acme.employees["outsider"]
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        r = client.patch(f"{URL}/{emp.id}", headers=h, json={"version": emp.version, "first_name": None})
        assert r.status_code == 422

    def test_reporting_cycles_are_rejected(self, client, acme):
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        manager = acme.employees["manager"]
        r = client.patch(
            f"{URL}/{manager.id}",
            headers=h,
            json={"version": manager.version, "manager_id": str(acme.employees["report_a1"].id)},
        )
        assert r.status_code == 422
        assert r.json()["error"]["details"][0]["field"] == "manager_id"
        r = client.patch(
            f"{URL}/{manager.id}", headers=h, json={"version": manager.version, "manager_id": str(manager.id)}
        )
        assert r.status_code == 422


class TestArchive:
    def test_manager_with_reports_cannot_be_archived(self, client, acme):
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        r = client.delete(f"{URL}/{acme.employees['manager'].id}", headers=h)
        assert r.status_code == 409 and r.json()["error"]["code"] == "has_reports"

    def test_archiving_hides_record_and_disables_login(self, client, acme, db):
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        me = acme.employees["me"]
        employee_headers = auth_headers(acme.users[RoleCode.EMPLOYEE])
        assert client.delete(f"{URL}/{me.id}", headers=h).status_code == 204
        assert me.id not in {i["id"] for i in client.get(URL, params={"page_size": 100}, headers=h).json()["items"]}
        archived = client.get(URL, params={"include_archived": True, "q": "esha"}, headers=h).json()
        assert archived["total"] == 1
        status = db.scalar(select(TenantMembership.status).where(TenantMembership.employee_id == me.id))
        assert status == "deactivated"
        assert client.get("/api/v1/auth/me", headers=employee_headers).status_code == 401
        assert client.delete(f"{URL}/{me.id}", headers=h).status_code == 404

    def test_cannot_archive_self(self, client, acme):
        user = acme.users[RoleCode.HR_ADMIN]
        assert client.delete(f"{URL}/{user.membership.employee_id}", headers=auth_headers(user)).status_code == 422


class TestDashboards:
    def test_org_dashboard_counts_and_cache_invalidation(self, client, acme):
        h = auth_headers(acme.users[RoleCode.HR_ADMIN])
        before = client.get("/api/v1/dashboard/company", headers=h).json()
        assert before["headcount"] == 10  # 5 role users + manager, 2 reports, employee, outsider
        assert len(before["joiners_by_month"]) == 12
        assert {b["label"] for b in before["by_department"]} == {"Engineering", "Finance"}
        client.post(URL, headers=h, json=payload())
        after = client.get("/api/v1/dashboard/company", headers=h).json()
        assert after["headcount"] == before["headcount"] + 1
        assert after["probation"] == before["probation"] + 1

    def test_team_dashboard(self, client, acme):
        body = client.get("/api/v1/dashboard/team", headers=auth_headers(acme.users[RoleCode.MANAGER])).json()
        assert body["team_size"] == 3
        assert body["direct_reports"] == 2
        assert {e["full_name"] for e in body["direct_report_list"]} == {"Ravi Report", "Esha Employee"}

    def test_self_dashboard(self, client, acme):
        body = client.get("/api/v1/dashboard/me", headers=auth_headers(acme.users[RoleCode.EMPLOYEE])).json()
        assert body["full_name"] == "Esha Employee"
        assert body["manager"]["full_name"] == "Maya Manager"
        assert body["tenure_days"] > 0


def test_audit_log_filters(client, acme):
    from datetime import UTC, datetime, timedelta

    admin = acme.users[RoleCode.COMPANY_ADMIN]
    h = auth_headers(admin)
    client.patch("/api/v1/company/profile", json={"legal_name": "Acme Ltd"}, headers=h)
    client.post(f"/api/v1/company/users/{acme.users[RoleCode.EMPLOYEE].id}/deactivate", json={}, headers=h)

    def total(**params):
        return client.get("/api/v1/audit-logs", params=params, headers=h).json()["total"]

    assert total(action="user.deactivated") == 1
    assert total(resource_type="company") == 1
    assert total(actor_user_id=str(admin.id)) == 2
    # Rows are created inside the test transaction, so now() is the transaction start time.
    future = (datetime.now(UTC) + timedelta(days=1)).isoformat()
    assert total(created_from=future) == 0
    # The two changes above, plus the subscription created with the company.
    assert total(created_to=future) == 3
