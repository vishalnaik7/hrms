"""Selfie and geofenced attendance (Phase 7): consent, required checks, exemptions as the
alternative, geofence boundary, accuracy, flag vs block, no blocking on a missing selfie,
reviewer-only access to photos and coordinates, retention, plan gating."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AttendanceVerification, AuditLog, StoredFile
from app.services import verification_service
from tests.conftest import auth_headers

R = RoleCode
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
HQ = (12.971600, 77.594600)  # Bengaluru


def setup_policy(client, acme, **policy):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    r = client.post(
        "/api/v1/attendance/geofences",
        json={"name": "HQ", "latitude": str(HQ[0]), "longitude": str(HQ[1]), "radius_m": 200},
        headers=hr,
    )
    assert r.status_code == 201, r.text
    body = {
        "selfie_mode": "required",
        "location_mode": "required",
        "outside_action": "flag",
        "max_accuracy_m": 100,
        **policy,
    }
    r = client.put("/api/v1/attendance/verification/policy", json=body, headers=hr)
    assert r.status_code == 200, r.text
    return r.json()


def consent(client, user, kind):
    me = client.get("/api/v1/attendance/verification/mine", headers=auth_headers(user)).json()
    r = client.post(
        "/api/v1/attendance/verification/consent",
        json={"kind": kind, "version": me["consent_version"]},
        headers=auth_headers(user),
    )
    assert r.status_code == 200, r.text
    return r.json()


def punch(client, user, kind="in", *, lat=None, lon=None, acc=None, selfie=True, **form):
    data = {
        k: str(v) for k, v in {"latitude": lat, "longitude": lon, "accuracy_m": acc, **form}.items() if v is not None
    }
    files = {"selfie": ("p.png", PNG, "image/png")} if selfie else None
    return client.post(f"/api/v1/attendance/verified-punch/{kind}", data=data, files=files, headers=auth_headers(user))


def offset(lat, metres):
    return lat + metres / 111_195  # metres north


def test_boundary_distance():
    inside = verification_service.distance_m(HQ[0], HQ[1], offset(HQ[0], 199.5), HQ[1])
    outside = verification_service.distance_m(HQ[0], HQ[1], offset(HQ[0], 200.5), HQ[1])
    assert inside < 200 < outside


def test_plain_clock_in_refused_and_consent_required(client, acme):
    setup_policy(client, acme)
    emp = acme.users[R.EMPLOYEE]
    r = client.post("/api/v1/attendance/clock-in", headers=auth_headers(emp))
    assert r.status_code == 409 and r.json()["error"]["code"] == "verification_required"
    r = punch(client, emp, lat=HQ[0], lon=HQ[1], acc=10)
    assert r.status_code == 409 and r.json()["error"]["code"] == "consent_required"
    mine = client.get("/api/v1/attendance/verification/mine", headers=auth_headers(emp)).json()
    assert mine["verified_punch_required"] and "never in the background" in mine["purpose_text"]


def test_inside_punch_with_selfie_and_reviewer_access(client, db, acme):
    setup_policy(client, acme)
    emp = acme.users[R.EMPLOYEE]
    consent(client, emp, "location")
    consent(client, emp, "selfie")
    r = punch(client, emp, lat=offset(HQ[0], 150), lon=HQ[1], acc=20)
    assert r.status_code == 200, r.text
    assert r.json()["clocked_in"] is True
    v = db.scalar(select(AttendanceVerification))
    assert v.location_result == "inside" and v.selfie_result == "captured" and v.review_status == "pending"
    hr = auth_headers(acme.users[R.HR_ADMIN])
    listed = client.get("/api/v1/attendance/verifications", headers=hr).json()["items"][0]
    assert listed["has_selfie"] and listed["latitude"] is not None
    photo = client.get(f"/api/v1/attendance/verifications/{v.id}/selfie", headers=hr)
    assert photo.status_code == 200 and photo.content == PNG
    assert db.scalar(select(AuditLog).where(AuditLog.action == "attendance.selfie_viewed"))
    # Nobody else sees photos or coordinates.
    for role in (R.EMPLOYEE, R.MANAGER, R.HR_EXECUTIVE):
        assert (
            client.get(
                f"/api/v1/attendance/verifications/{v.id}/selfie", headers=auth_headers(acme.users[role])
            ).status_code
            == 403
        )
        assert client.get("/api/v1/attendance/verifications", headers=auth_headers(acme.users[role])).status_code == 403
    # Review records a decision; it does not change attendance.
    r = client.post(f"/api/v1/attendance/verifications/{v.id}/review", json={"status": "accepted"}, headers=hr)
    assert r.json()["review_status"] == "accepted"


def test_outside_flagged_or_blocked(client, db, acme):
    setup_policy(client, acme)
    emp = acme.users[R.EMPLOYEE]
    consent(client, emp, "location")
    consent(client, emp, "selfie")
    far = offset(HQ[0], 250)
    r = punch(client, emp, lat=far, lon=HQ[1], acc=10)
    assert r.status_code == 200  # flag: recorded for review
    v = db.scalar(select(AttendanceVerification))
    assert v.location_result == "outside" and v.distance_m == 50 and v.review_status == "pending"
    client.put(
        "/api/v1/attendance/verification/policy",
        json={"selfie_mode": "required", "location_mode": "required", "outside_action": "block", "max_accuracy_m": 100},
        headers=auth_headers(acme.users[R.HR_ADMIN]),
    )
    # The purpose text did not change, so consent stays valid.
    r = punch(client, emp, "out", lat=far, lon=HQ[1], acc=10)
    assert r.status_code == 422 and r.json()["error"]["code"] == "location_outside"
    r = punch(client, emp, "out", lat=HQ[0], lon=HQ[1], acc=500)
    assert r.status_code == 422 and r.json()["error"]["code"] == "location_low_accuracy"
    r = punch(client, emp, "out", location_error="permission_denied")
    assert r.status_code == 422 and r.json()["error"]["code"] == "location_unavailable"
    assert "Allow location access" in r.json()["error"]["message"]


def test_missing_selfie_never_blocks(client, db, acme):
    setup_policy(client, acme, location_mode="off")
    emp = acme.users[R.EMPLOYEE]
    consent(client, emp, "selfie")
    r = punch(client, emp, selfie=False, selfie_error="camera_unavailable")
    assert r.status_code == 200
    v = db.scalar(select(AttendanceVerification))
    assert v.selfie_result == "unavailable" and v.review_status == "pending"
    # Not an image: refused by content check.
    r = client.post(
        "/api/v1/attendance/verified-punch/out",
        files={"selfie": ("x.png", b"not an image", "image/png")},
        headers=auth_headers(emp),
    )
    assert r.status_code == 422


def test_exemption_is_the_alternative(client, db, acme):
    setup_policy(client, acme)
    hr = auth_headers(acme.users[R.HR_ADMIN])
    emp = acme.users[R.EMPLOYEE]
    r = client.post(
        "/api/v1/attendance/verification/exemptions",
        json={"employee_id": str(acme.employees["me"].id), "reason": "No camera on device"},
        headers=hr,
    )
    assert r.status_code == 200 and len(r.json()) == 1
    assert client.get("/api/v1/attendance/verification/mine", headers=auth_headers(emp)).json()["exempt"] is True
    r = client.post("/api/v1/attendance/clock-in", headers=auth_headers(emp))
    assert r.status_code == 200, r.text
    assert (
        client.post(
            "/api/v1/attendance/verification/exemptions",
            json={"employee_id": str(acme.employees["me"].id), "reason": "x y"},
            headers=auth_headers(emp),
        ).status_code
        == 403
    )


def test_new_purpose_text_needs_new_consent(client, acme):
    setup_policy(client, acme)
    emp = acme.users[R.EMPLOYEE]
    old = consent(client, emp, "location")["consent_version"]
    client.put(
        "/api/v1/attendance/verification/policy",
        json={"selfie_mode": "off", "location_mode": "required", "purpose_text": "We now also check clock-outs."},
        headers=auth_headers(acme.users[R.HR_ADMIN]),
    )
    mine = client.get("/api/v1/attendance/verification/mine", headers=auth_headers(emp)).json()
    assert mine["consent_version"] == old + 1 and mine["location_consent"] is False
    stale = client.post(
        "/api/v1/attendance/verification/consent", json={"kind": "location", "version": old}, headers=auth_headers(emp)
    )
    assert stale.status_code == 409


def test_location_check_stores_nothing_and_employee_sees_no_coordinates(client, db, acme):
    setup_policy(client, acme)
    emp = acme.users[R.EMPLOYEE]
    consent(client, emp, "location")
    r = client.post(
        "/api/v1/attendance/location-check",
        json={"latitude": HQ[0], "longitude": HQ[1], "accuracy_m": 5},
        headers=auth_headers(emp),
    )
    assert r.json() == {"result": "inside", "geofence": "HQ", "distance_m": 0, "max_accuracy_m": 100, "accepted": True}
    assert db.scalar(select(AttendanceVerification)) is None
    fences = client.get("/api/v1/attendance/geofences", headers=auth_headers(emp)).json()
    assert fences[0]["name"] == "HQ" and fences[0]["latitude"] is None


def test_retention_erases_photos_and_coordinates(client, db, acme):
    setup_policy(client, acme)
    emp = acme.users[R.EMPLOYEE]
    consent(client, emp, "location")
    consent(client, emp, "selfie")
    punch(client, emp, lat=HQ[0], lon=HQ[1], acc=10)
    v = db.scalar(select(AttendanceVerification))
    file_id = v.selfie_file_id
    assert verification_service.apply_retention(db) == 0
    assert verification_service.apply_retention(db, now=datetime.now(UTC) + timedelta(days=200)) == 2
    db.refresh(v)
    assert v.selfie_file_id is None and v.selfie_result == "erased" and v.latitude is None and v.location_erased_at
    assert v.location_result == "inside"  # the outcome is kept
    assert db.get(StoredFile, file_id) is None


def test_retention_skips_employees_under_legal_hold_until_released(client, db, acme):
    """Phase 17: a legal hold preserves verification media; release lets retention resume."""
    setup_policy(client, acme)
    emp = acme.users[R.EMPLOYEE]
    consent(client, emp, "location")
    consent(client, emp, "selfie")
    punch(client, emp, lat=HQ[0], lon=HQ[1], acc=10)
    v = db.scalar(select(AttendanceVerification))
    assert v.employee_id == acme.employees["me"].id
    hr = auth_headers(acme.users[R.HR_ADMIN])
    hold = client.post(
        "/api/v1/privacy/legal-holds",
        json={"employee_id": str(v.employee_id), "matter": "Case 7", "reason": "Pending litigation"},
        headers=hr,
    )
    assert hold.status_code == 201, hold.text
    later = datetime.now(UTC) + timedelta(days=200)
    assert verification_service.apply_retention(db, now=later) == 0
    db.refresh(v)
    assert v.selfie_file_id is not None and v.latitude is not None

    released = client.post(
        f"/api/v1/privacy/legal-holds/{hold.json()['id']}/release", json={"reason": "Case closed"}, headers=hr
    )
    assert released.status_code == 200, released.text
    assert verification_service.apply_retention(db, now=later) == 2
    db.refresh(v)
    assert v.selfie_file_id is None and v.latitude is None


def test_plan_gating(client, factory):
    fx = factory.org("small", plan="foundation")
    hr = factory.user(fx, R.HR_ADMIN)
    r = client.put("/api/v1/attendance/verification/policy", json={"selfie_mode": "required"}, headers=auth_headers(hr))
    assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"
    # Ordinary clock-in keeps working.
    emp = factory.user(fx, R.EMPLOYEE)
    assert client.post("/api/v1/attendance/clock-in", headers=auth_headers(emp)).status_code == 200
