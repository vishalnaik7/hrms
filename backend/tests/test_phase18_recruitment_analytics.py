"""Phase 18 feature 9: recruitment analytics from real recruitment records (requisitions,
applications and their stage history, interviews, offers). Empty data gives zeros, not sample
numbers; hiring managers see only their requisitions; RBAC, validation, export and tenant isolation."""

# ruff: noqa: F811 - pytest fixtures imported from test_recruitment are used as parameters
from datetime import UTC, datetime, timedelta

from sqlalchemy import update

from app.core.permissions import RoleCode as R
from app.models import Application, ApplicationEvent
from tests.conftest import auth_headers
from tests.test_hiring import interview, offer
from tests.test_recruitment import URL, approved, candidate, grant, h, rec  # noqa: F401

A = f"{URL}/analytics"


def window():
    today = datetime.now(UTC).date()
    return {"from": (today - timedelta(days=60)).isoformat(), "to": today.isoformat()}


def apply(client, fx, req, email, first):
    c = candidate(client, fx, email=email, first_name=first, phone=None)
    r = client.post(
        f"{URL}/applications",
        json={"candidate_id": c["id"], "requisition_id": req["id"]},
        headers=h(fx, R.HR_EXECUTIVE),
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_empty_company_has_zeros_not_samples(client, rec):
    a = client.get(A, params=window(), headers=h(rec, R.HR_ADMIN)).json()
    assert a["applications"]["total"] == 0 and a["sources"] == [] and a["hires_by_department"] == []
    assert a["time_to_hire"] == {"count": 0, "median_days": None, "average_days": None}
    assert a["offers"]["acceptance_rate_pct"] is None and a["interviews"]["per_hire"] is None
    assert "No estimated or sample data" in a["note"]


def test_metrics_follow_recorded_data(client, db, rec):
    hr = h(rec, R.HR_EXECUTIVE)
    req = approved(client, rec, title="Data Engineer")
    a1 = apply(client, rec, req, "a1@example.org", "Asha")
    a2 = apply(client, rec, req, "a2@example.org", "Bilal")
    apply(client, rec, req, "a3@example.org", "Chen")
    stages = {s["key"]: s["id"] for s in client.get(f"{URL}/stages", headers=hr).json()}
    # a1: screening → interview → offer accepted (hired). a2: screening → rejected. a3: stays applied.
    for app in (a1, a2):
        assert (
            client.post(
                f"{URL}/applications/{app['id']}/move", json={"stage_id": stages["screening"]}, headers=hr
            ).status_code
            == 200
        )
    client.post(f"{URL}/applications/{a1['id']}/move", json={"stage_id": stages["interview"]}, headers=hr)
    client.post(f"{URL}/applications/{a2['id']}/reject", json={"reason": "Notice period"}, headers=hr)
    starts = datetime.now(UTC) - timedelta(days=2)
    assert (
        interview(
            client, rec, a1, starts_at=starts.isoformat(), ends_at=(starts + timedelta(hours=1)).isoformat()
        ).status_code
        == 201
    )
    o = offer(client, rec, a1).json()
    client.post(f"{URL}/offers/{o['id']}/submit", json={}, headers=hr)
    client.post(f"{URL}/offers/{o['id']}/approve", json={}, headers=h(rec, R.HR_ADMIN))
    client.post(f"{URL}/offers/{o['id']}/mark-sent", json={}, headers=hr)
    r = client.post(
        f"{URL}/offers/{o['id']}/response",
        json={"accepted": True, "note": "Signed", "responded_on": datetime.now(UTC).date().isoformat()},
        headers=hr,
    )
    assert r.json()["status"] == "accepted"
    # Make the dates deterministic: a1 applied ten days before it was hired; a2 came from a referral.
    db.execute(
        update(Application).where(Application.id == a1["id"]).values(created_at=datetime.now(UTC) - timedelta(days=10))
    )
    db.execute(update(Application).where(Application.id == a2["id"]).values(source="referral"))
    db.execute(
        update(ApplicationEvent)
        .where(ApplicationEvent.application_id == a1["id"], ApplicationEvent.status == "hired")
        .values(created_at=datetime.now(UTC))
    )
    db.commit()

    a = client.get(A, params=window(), headers=h(rec, R.HR_ADMIN)).json()
    assert a["applications"] == {"total": 3, "active": 1, "hired": 1, "rejected": 1, "withdrawn": 0}
    funnel = {f["key"]: f["count"] for f in a["funnel"]}
    assert funnel["applied"] == 3 and funnel["screening"] == 2 and funnel["interview"] == 1 and funnel["hired"] == 1
    assert {s["source"]: (s["applications"], s["hired"]) for s in a["sources"]} == {
        "manual": (2, 1),
        "referral": (1, 0),
    }
    assert a["time_to_hire"]["count"] == 1 and abs(float(a["time_to_hire"]["median_days"]) - 10.0) < 0.2
    assert a["time_to_fill"]["count"] == 1
    assert a["offers"]["sent"] == 1 and a["offers"]["accepted"] == 1 and a["offers"]["acceptance_rate_pct"] == "100.0"
    assert a["interviews"]["total"] == 1 and a["interviews"]["per_hire"] == "1.0"
    assert a["top_rejection_reasons"] == [{"reason": "Notice period", "count": 1}]
    assert a["requisitions"]["by_status"].get("approved", 0) + a["requisitions"]["by_status"].get("published", 0) >= 1
    # A window before anything happened is empty.
    old = {"from": "2020-01-01", "to": "2020-03-31"}
    assert client.get(A, params=old, headers=h(rec, R.HR_ADMIN)).json()["applications"]["total"] == 0
    # Filter by requisition and export.
    other = approved(client, rec, title="Designer")
    assert (
        client.get(A, params={**window(), "requisition_id": other["id"]}, headers=h(rec, R.HR_ADMIN)).json()[
            "applications"
        ]["total"]
        == 0
    )
    csv = client.get(A, params={**window(), "format": "csv"}, headers=h(rec, R.HR_ADMIN))
    assert csv.status_code == 200 and b"Funnel" in csv.content and b"Arjun" not in csv.content


def test_access_and_validation(client, db, rec, globex):
    req = approved(client, rec)
    apply(client, rec, req, "x@example.org", "Xavi")
    # The hiring manager (no recruitment:read) sees only their own requisitions.
    mine = client.get(A, params=window(), headers=h(rec, R.MANAGER)).json()
    assert mine["scope"] == "my_requisitions" and mine["applications"]["total"] == 1
    approved(client, rec, title="Not hers", manager=rec.employees["outsider"])
    assert client.get(A, params=window(), headers=h(rec, R.MANAGER)).json()["requisitions"]["open"] == 1
    # Employees and finance are refused.
    for role in (R.EMPLOYEE, R.FINANCE):
        assert client.get(A, params=window(), headers=h(rec, role)).status_code == 403
    # Validation.
    assert (
        client.get(A, params={"from": "2026-05-01", "to": "2026-01-01"}, headers=h(rec, R.HR_ADMIN)).status_code == 422
    )
    assert (
        client.get(A, params={"from": "2020-01-01", "to": "2026-01-01"}, headers=h(rec, R.HR_ADMIN)).status_code == 422
    )
    assert client.get(A, headers=h(rec, R.HR_ADMIN)).status_code == 422
    # Another company sees nothing of Acme's.
    grant(db, globex)
    g = client.get(A, params=window(), headers=auth_headers(globex.users[R.COMPANY_ADMIN])).json()
    assert g["applications"]["total"] == 0 and g["requisitions"]["open"] == 0
