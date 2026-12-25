"""Employee timeline (Phase 7): events from existing records only, per-source visibility,
no salary or exit reasons, filters, pagination, access rules and isolation."""

from datetime import date, timedelta

from app.core.permissions import RoleCode
from tests.conftest import auth_headers

R = RoleCode
PDF = b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF"


def timeline(client, user, employee, **params):
    return client.get(f"/api/v1/employees/{employee.id}/timeline", params=params, headers=auth_headers(user))


def seed(client, acme):
    """Real events through the APIs: record change, salary change, documents (one sensitive),
    an approved trip, an asset assignment and an offboarding with a reason."""
    hr = auth_headers(acme.users[R.HR_ADMIN])
    me = acme.employees["me"]
    emp = client.get(f"/api/v1/employees/{me.id}", headers=hr).json()
    r = client.patch(
        f"/api/v1/employees/{me.id}", json={"version": emp["version"], "phone": "+91 9000000001"}, headers=hr
    )
    assert r.status_code == 200, r.text
    r = client.patch(
        f"/api/v1/employees/{me.id}", json={"version": r.json()["version"], "annual_ctc": "999999.00"}, headers=hr
    )
    assert r.status_code == 200, r.text
    cats = {c["code"]: c["id"] for c in client.get("/api/v1/documents/categories", headers=hr).json()}
    for code, title in (("offer_letter", "Offer letter 2026"), ("identity_document", "Passport")):
        r = client.post(
            f"/api/v1/employees/{me.id}/documents",
            data={"category_id": cats[code], "title": title},
            files={"file": ("x.pdf", PDF, "application/pdf")},
            headers=hr,
        )
        assert r.status_code == 201, r.text
    start = date.today() + timedelta(days=7)
    trip = client.post(
        "/api/v1/travel-requests",
        json={
            "purpose": "Client visit",
            "destination": "Delhi",
            "start_date": start.isoformat(),
            "end_date": start.isoformat(),
            "submit": True,
        },
        headers=auth_headers(acme.users[R.EMPLOYEE]),
    ).json()
    assert (
        client.post(
            f"/api/v1/travel-requests/{trip['id']}/approve", headers=auth_headers(acme.users[R.MANAGER])
        ).status_code
        == 200
    )
    cat = next(c["id"] for c in client.get("/api/v1/assets/categories", headers=hr).json() if c["name"] == "Laptop")
    asset = client.post("/api/v1/assets", json={"asset_tag": "TL-1", "category_id": cat}, headers=hr).json()
    client.post(f"/api/v1/assets/{asset['id']}/assign", json={"employee_id": str(me.id)}, headers=hr)
    r = client.post(
        "/api/v1/offboarding",
        json={
            "employee_id": str(me.id),
            "exit_date": (date.today() + timedelta(days=30)).isoformat(),
            "reason_category": "resignation",
            "reason_notes": "Confidential reason text",
        },
        headers=hr,
    )
    assert r.status_code == 201, r.text


def test_hr_sees_events_without_salary_or_exit_reason(client, acme):
    seed(client, acme)
    body = timeline(client, acme.users[R.HR_ADMIN], acme.employees["me"]).json()
    titles = [e["title"] for e in body["items"]]
    for expected in (
        "Record details updated",
        "Document uploaded",
        "Travel approved",
        "Asset assigned",
        "Offboarding started",
        "Employee record created",
    ):
        assert expected in titles, expected
    details = " ".join(e["detail"] or "" for e in body["items"])
    assert "Passport" in details  # HR Admin may read sensitive documents
    assert "phone" in details
    assert "annual_ctc" not in details and "salary" not in details.lower() and "999999" not in details
    assert "Confidential reason" not in details and "resignation" not in details
    # Newest first.
    times = [e["occurred_at"] for e in body["items"]]
    assert times == sorted(times, reverse=True)


def test_employee_sees_own_limited_view(client, acme):
    seed(client, acme)
    own = client.get("/api/v1/me/timeline", headers=auth_headers(acme.users[R.EMPLOYEE])).json()
    titles = {e["title"] for e in own["items"]}
    assert {"Travel approved", "Asset assigned", "Document uploaded"} <= titles
    assert "Offboarding started" not in titles
    # Not someone else's.
    r = timeline(client, acme.users[R.EMPLOYEE], acme.employees["outsider"])
    assert r.status_code == 403


def test_manager_sees_team_member_without_documents(client, acme):
    seed(client, acme)
    body = timeline(client, acme.users[R.MANAGER], acme.employees["me"]).json()
    titles = {e["title"] for e in body["items"]}
    assert "Travel approved" in titles
    assert "Document uploaded" not in titles  # managers have no document permission
    assert "Asset assigned" not in titles  # nor asset permission
    assert timeline(client, acme.users[R.MANAGER], acme.employees["outsider"]).status_code == 404


def test_hr_executive_does_not_see_sensitive_documents(client, acme):
    seed(client, acme)
    body = timeline(client, acme.users[R.HR_EXECUTIVE], acme.employees["me"]).json()
    details = " ".join(e["detail"] or "" for e in body["items"])
    assert "Offer letter 2026" in details and "Passport" not in details


def test_filters_and_pagination(client, acme):
    seed(client, acme)
    hr = acme.users[R.HR_ADMIN]
    docs = timeline(client, hr, acme.employees["me"], type="document").json()
    assert {e["type"] for e in docs["items"]} == {"document"} and len(docs["items"]) == 2
    p1 = timeline(client, hr, acme.employees["me"], page_size=3).json()
    p2 = timeline(client, hr, acme.employees["me"], page_size=3, page=2).json()
    assert p1["has_more"] and len(p1["items"]) == 3
    assert not {e["id"] for e in p1["items"]} & {e["id"] for e in p2["items"]}
    future = timeline(client, hr, acme.employees["me"], start=(date.today() + timedelta(days=1)).isoformat()).json()
    assert future["items"] == []
    assert timeline(client, hr, acme.employees["me"], type="payroll").status_code == 422


def test_isolation_and_plan(client, acme, globex, factory):
    g = globex.users[R.COMPANY_ADMIN]
    assert timeline(client, g, acme.employees["me"]).status_code == 404
    small = factory.org("small", plan="foundation")
    u = factory.user(small, R.HR_ADMIN)
    r = client.get("/api/v1/me/timeline", headers=auth_headers(u))
    assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"
