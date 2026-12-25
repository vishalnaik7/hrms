"""Recruitment (Phase 10, increment 2): add-on entitlement, requisition state machine with
maker-checker approval and history, salary visibility, candidates (duplicates, merge, anonymize,
scanned documents, restricted notes), the application pipeline (configurable stages, append-only
history, no manual "hired", reasons for rejection), hiring-manager limited access and tenant
isolation."""

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import AuditLog, Candidate, Feature, StoredFile, TenantEntitlementOverride
from tests.conftest import auth_headers

URL = "/api/v1/recruitment"


def grant(db, fx, key="recruitment.candidate_management"):
    feature = db.scalar(select(Feature).where(Feature.key == key))
    db.add(TenantEntitlementOverride(tenant_id=fx.org.id, feature_id=feature.id, enabled=True, reason="test"))
    db.commit()


@pytest.fixture
def rec(db, acme):
    grant(db, acme)
    return acme


def h(fx, role):
    return auth_headers(fx.users[role])


def requisition(client, fx, *, manager=None, **extra):
    body = {
        "title": "Backend Engineer",
        "skills": ["Python", "PostgreSQL", "python"],
        "vacancies": 2,
        "hiring_manager_id": str((manager or fx.employees["manager"]).id),
        **extra,
    }
    r = client.post(f"{URL}/requisitions", json=body, headers=h(fx, R.HR_EXECUTIVE))
    assert r.status_code == 201, r.text
    return r.json()


def approved(client, fx, **extra):
    req = requisition(client, fx, **extra)
    assert (
        client.post(f"{URL}/requisitions/{req['id']}/submit", json={}, headers=h(fx, R.HR_EXECUTIVE)).status_code == 200
    )
    r = client.post(f"{URL}/requisitions/{req['id']}/approve", json={}, headers=h(fx, R.HR_ADMIN))
    assert r.status_code == 200, r.text
    return r.json()


def candidate(client, fx, **extra):
    body = {
        "first_name": "Arjun",
        "last_name": "Mehta",
        "email": "arjun@example.org",
        "phone": "+91 98765 43210",
        **extra,
    }
    r = client.post(f"{URL}/candidates", json=body, headers=h(fx, R.HR_EXECUTIVE))
    assert r.status_code == 201, r.text
    return r.json()


def test_module_needs_the_add_on(client, acme):
    r = client.get(f"{URL}/requisitions", headers=h(acme, R.HR_ADMIN))
    assert r.status_code == 403 and r.json()["error"]["code"] == "entitlement_denied"


def test_requisition_lifecycle_and_maker_checker(client, db, rec):
    req = requisition(client, rec)
    assert req["code"].startswith("REQ-") and req["status"] == "draft" and req["skills"] == ["Python", "PostgreSQL"]
    rid = req["id"]
    # Cannot publish before approval; the creator cannot approve their own requisition.
    assert client.post(f"{URL}/requisitions/{rid}/publish", json={}, headers=h(rec, R.HR_EXECUTIVE)).status_code == 409
    client.post(f"{URL}/requisitions/{rid}/submit", json={}, headers=h(rec, R.HR_EXECUTIVE))
    # HR executive has no approve permission at all.
    assert client.post(f"{URL}/requisitions/{rid}/approve", json={}, headers=h(rec, R.HR_EXECUTIVE)).status_code == 403
    assert (
        client.patch(f"{URL}/requisitions/{rid}", json={"vacancies": 5}, headers=h(rec, R.HR_EXECUTIVE)).status_code
        == 409
    )
    assert client.post(f"{URL}/requisitions/{rid}/reject", json={}, headers=h(rec, R.HR_ADMIN)).status_code == 422
    r = client.post(
        f"{URL}/requisitions/{rid}/reject", json={"comment": "Budget not confirmed"}, headers=h(rec, R.HR_ADMIN)
    )
    assert r.json()["status"] == "rejected"
    assert (
        client.patch(f"{URL}/requisitions/{rid}", json={"vacancies": 1}, headers=h(rec, R.HR_EXECUTIVE)).status_code
        == 200
    )
    client.post(f"{URL}/requisitions/{rid}/submit", json={}, headers=h(rec, R.HR_EXECUTIVE))
    client.post(f"{URL}/requisitions/{rid}/approve", json={}, headers=h(rec, R.HR_ADMIN))
    for action, status in (
        ("publish", "published"),
        ("pause", "paused"),
        ("publish", "published"),
        ("close", "closed"),
        ("archive", "archived"),
    ):
        r = client.post(f"{URL}/requisitions/{rid}/{action}", json={}, headers=h(rec, R.HR_EXECUTIVE))
        assert r.status_code == 200 and r.json()["status"] == status, (action, r.text)
    history = client.get(f"{URL}/requisitions/{rid}/history", headers=h(rec, R.HR_ADMIN)).json()
    assert [e["to_status"] for e in history] == [
        "draft",
        "pending_approval",
        "rejected",
        "pending_approval",
        "approved",
        "published",
        "paused",
        "published",
        "closed",
        "archived",
    ]
    assert history[2]["comment"] == "Budget not confirmed"


def test_self_approval_refused(client, rec):
    body = {"title": "Head of People", "hiring_manager_id": str(rec.employees["manager"].id)}
    rid = client.post(f"{URL}/requisitions", json=body, headers=h(rec, R.HR_ADMIN)).json()["id"]
    client.post(f"{URL}/requisitions/{rid}/submit", json={}, headers=h(rec, R.HR_ADMIN))
    r = client.post(f"{URL}/requisitions/{rid}/approve", json={}, headers=h(rec, R.HR_ADMIN))
    assert r.status_code == 403 and r.json()["error"]["code"] == "self_approval"


def test_salary_visibility(client, rec):
    body = {"title": "Designer", "salary_min": "800000", "salary_max": "1200000", "salary_currency": "INR"}
    assert client.post(f"{URL}/requisitions", json=body, headers=h(rec, R.HR_EXECUTIVE)).status_code == 403
    rid = client.post(f"{URL}/requisitions", json=body, headers=h(rec, R.HR_ADMIN)).json()["id"]
    assert client.get(f"{URL}/requisitions/{rid}", headers=h(rec, R.HR_ADMIN)).json()["salary_min"] == "800000.00"
    hidden = client.get(f"{URL}/requisitions/{rid}", headers=h(rec, R.HR_EXECUTIVE)).json()
    assert hidden["salary_min"] is None and hidden["salary_visible"] is False


def test_candidates_duplicates_and_merge(client, db, rec):
    a = candidate(client, rec, skills=["Python"])
    r = client.post(
        f"{URL}/candidates",
        json={"first_name": "A.", "last_name": "Mehta", "email": "ARJUN@example.org"},
        headers=h(rec, R.HR_EXECUTIVE),
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "possible_duplicate"
    assert r.json()["error"]["details"][0]["candidate_id"] == a["id"]
    # Same phone written differently also matches.
    r = client.post(
        f"{URL}/candidates", json={"first_name": "Arjun", "phone": "9876543210"}, headers=h(rec, R.HR_EXECUTIVE)
    )
    assert r.status_code == 409
    b = client.post(
        f"{URL}/candidates?force=true",
        json={"first_name": "Arjun", "last_name": "M", "phone": "9876543210", "skills": ["Go"]},
        headers=h(rec, R.HR_EXECUTIVE),
    ).json()
    req = approved(client, rec)
    client.post(
        f"{URL}/applications",
        json={"candidate_id": b["id"], "requisition_id": req["id"]},
        headers=h(rec, R.HR_EXECUTIVE),
    )
    merged = client.post(
        f"{URL}/candidates/{b['id']}/merge", json={"into_id": a["id"]}, headers=h(rec, R.HR_EXECUTIVE)
    ).json()
    assert sorted(merged["skills"]) == ["Go", "Python"]
    apps = client.get(f"{URL}/applications?requisition_id={req['id']}", headers=h(rec, R.HR_ADMIN)).json()["items"]
    assert apps[0]["candidate"]["id"] == a["id"]
    assert db.get(Candidate, b["id"]).status == "merged"
    assert db.scalar(select(AuditLog).where(AuditLog.action == "recruitment.candidates_merged")) is not None


def test_merge_conflict_on_same_requisition(client, rec):
    a = candidate(client, rec)
    b = client.post(
        f"{URL}/candidates?force=true",
        json={"first_name": "Arjun", "email": "arjun@example.org"},
        headers=h(rec, R.HR_EXECUTIVE),
    ).json()
    req = approved(client, rec)
    for c in (a, b):
        client.post(
            f"{URL}/applications",
            json={"candidate_id": c["id"], "requisition_id": req["id"]},
            headers=h(rec, R.HR_EXECUTIVE),
        )
    r = client.post(f"{URL}/candidates/{b['id']}/merge", json={"into_id": a["id"]}, headers=h(rec, R.HR_EXECUTIVE))
    assert r.status_code == 409 and r.json()["error"]["code"] == "merge_conflict"


DOCX_OK = None


def docx_bytes(text="Python developer"):
    import io
    import zipfile

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr(
            "word/document.xml",
            f'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>{text}</w:t></w:r></w:p></w:body></w:document>',
        )
    return buf.getvalue()


def test_documents_are_scanned_before_download(client, db, rec):
    c = candidate(client, rec)
    r = client.post(
        f"{URL}/candidates/{c['id']}/documents",
        files={"file": ("cv.docx", docx_bytes(), "application/octet-stream")},
        data={"kind": "resume"},
        headers=h(rec, R.HR_EXECUTIVE),
    )
    assert r.status_code == 201, r.text
    doc = r.json()
    url = f"{URL}/candidates/{c['id']}/documents/{doc['id']}"
    f = db.scalar(select(StoredFile).where(StoredFile.purpose == "candidate_document"))
    f.scan_status = "pending_scan"
    db.commit()
    blocked = client.get(url, headers=h(rec, R.HR_ADMIN))
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "file_not_available"
    f.scan_status = "clean"
    db.commit()
    ok = client.get(url, headers=h(rec, R.HR_ADMIN))
    assert ok.status_code == 200 and "attachment" in ok.headers["content-disposition"]
    bad = client.post(
        f"{URL}/candidates/{c['id']}/documents",
        files={"file": ("x.exe", b"MZ\x90\x00binary", "application/octet-stream")},
        headers=h(rec, R.HR_EXECUTIVE),
    )
    assert bad.status_code == 422


def test_notes_need_notes_permission(client, rec):
    c = candidate(client, rec)
    assert (
        client.post(
            f"{URL}/candidates/{c['id']}/notes", json={"body": "Strong system design"}, headers=h(rec, R.HR_EXECUTIVE)
        ).status_code
        == 201
    )
    # Company admin has every permission; a payroll admin has none of recruitment.
    assert len(client.get(f"{URL}/candidates/{c['id']}/notes", headers=h(rec, R.COMPANY_ADMIN)).json()) == 1
    assert client.get(f"{URL}/candidates/{c['id']}/notes", headers=h(rec, R.PAYROLL_ADMIN)).status_code == 403


def test_pipeline_moves_history_and_rules(client, db, rec):
    req = approved(client, rec)
    c = candidate(client, rec)
    hr = h(rec, R.HR_EXECUTIVE)
    draft = requisition(client, rec, title="Not open")
    assert (
        client.post(
            f"{URL}/applications", json={"candidate_id": c["id"], "requisition_id": draft["id"]}, headers=hr
        ).json()["error"]["code"]
        == "requisition_not_open"
    )
    app = client.post(
        f"{URL}/applications", json={"candidate_id": c["id"], "requisition_id": req["id"]}, headers=hr
    ).json()
    assert app["stage"]["key"] == "applied"
    dup = client.post(f"{URL}/applications", json={"candidate_id": c["id"], "requisition_id": req["id"]}, headers=hr)
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "duplicate_application"
    stages = {s["key"]: s["id"] for s in client.get(f"{URL}/stages", headers=hr).json()}
    moved = client.post(
        f"{URL}/applications/{app['id']}/move",
        json={"stage_id": stages["screening"], "version": app["version"]},
        headers=hr,
    )
    assert moved.status_code == 200 and moved.json()["stage"]["key"] == "screening"
    stale = client.post(
        f"{URL}/applications/{app['id']}/move",
        json={"stage_id": stages["interview"], "version": app["version"]},
        headers=hr,
    )
    assert stale.status_code == 409 and stale.json()["error"]["code"] == "stale_version"
    hired = client.post(f"{URL}/applications/{app['id']}/move", json={"stage_id": stages["hired"]}, headers=hr)
    assert hired.json()["error"]["code"] == "hire_via_offer"
    assert client.post(f"{URL}/applications/{app['id']}/reject", json={"reason": ""}, headers=hr).status_code == 422
    r = client.post(f"{URL}/applications/{app['id']}/reject", json={"reason": "Salary expectations"}, headers=hr)
    assert r.json()["status"] == "rejected" and r.json()["rejection_reason"] == "Salary expectations"
    assert (
        client.post(
            f"{URL}/applications/{app['id']}/move", json={"stage_id": stages["interview"]}, headers=hr
        ).status_code
        == 409
    )
    history = client.get(f"{URL}/applications/{app['id']}/history", headers=hr).json()
    assert [(e["to_stage"], e["status"]) for e in history] == [
        ("Applied", "active"),
        ("Screening", "active"),
        ("Rejected", "rejected"),
    ]
    counts = {s["key"]: s["count"] for s in client.get(f"{URL}/requisitions/{req['id']}/pipeline", headers=hr).json()}
    assert counts["rejected"] == 1 and counts["applied"] == 0


def test_bulk_move_is_all_or_nothing(client, rec):
    req = approved(client, rec)
    hr = h(rec, R.HR_EXECUTIVE)
    ids = []
    for i in range(3):
        c = client.post(
            f"{URL}/candidates", json={"first_name": f"C{i}", "email": f"c{i}@example.org"}, headers=hr
        ).json()
        ids.append(
            client.post(
                f"{URL}/applications", json={"candidate_id": c["id"], "requisition_id": req["id"]}, headers=hr
            ).json()["id"]
        )
    stages = {s["key"]: s["id"] for s in client.get(f"{URL}/stages", headers=hr).json()}
    client.post(f"{URL}/applications/{ids[2]}/withdraw", json={"reason": "Accepted elsewhere"}, headers=hr)
    r = client.post(f"{URL}/applications/bulk-move", json={"ids": ids, "stage_id": stages["review"]}, headers=hr)
    assert r.status_code == 409
    apps = client.get(f"{URL}/applications?requisition_id={req['id']}&status=active", headers=hr).json()["items"]
    assert {a["stage"]["key"] for a in apps} == {"applied"}  # nothing moved
    assert client.post(
        f"{URL}/applications/bulk-move", json={"ids": ids[:2], "stage_id": stages["review"]}, headers=hr
    ).json() == {"moved": 2}


def test_stage_configuration_keeps_history(client, rec):
    hr = h(rec, R.HR_EXECUTIVE)
    stages = client.get(f"{URL}/stages", headers=hr).json()
    items = [{"key": s["key"], "label": s["label"], "kind": s["kind"]} for s in stages if s["key"] != "screening"]
    items.insert(2, {"key": "tech_test", "label": "Technical test", "kind": "active"})
    r = client.put(f"{URL}/stages", json={"items": items}, headers=hr)
    assert r.status_code == 200, r.text
    by_key = {s["key"]: s for s in r.json()}
    assert by_key["screening"]["active"] is False and by_key["tech_test"]["position"] == 2
    no_hired = [i for i in items if i["kind"] != "hired"]
    assert client.put(f"{URL}/stages", json={"items": no_hired}, headers=hr).status_code == 422


def test_hiring_manager_limited_view(client, db, rec):
    req = approved(client, rec)  # hiring manager = Maya (manager role)
    other = approved(client, rec, title="Other team", manager=rec.employees["outsider"])
    c = candidate(client, rec)
    hr = h(rec, R.HR_EXECUTIVE)
    client.post(f"{URL}/applications", json={"candidate_id": c["id"], "requisition_id": req["id"]}, headers=hr)
    mgr = h(rec, R.MANAGER)
    listed = client.get(f"{URL}/requisitions", headers=mgr).json()["items"]
    assert [r["id"] for r in listed] == [req["id"]]
    assert client.get(f"{URL}/requisitions/{other['id']}", headers=mgr).status_code == 404
    view = client.get(f"{URL}/candidates/{c['id']}", headers=mgr).json()
    assert view["full_name"] == "Arjun Mehta" and view["email"] is None and view["phone"] is None
    assert client.get(f"{URL}/candidates", headers=mgr).status_code == 403
    apps = client.get(f"{URL}/applications", headers=mgr).json()["items"]
    stages = {s["key"]: s["id"] for s in client.get(f"{URL}/stages", headers=mgr).json()}
    assert (
        client.post(
            f"{URL}/applications/{apps[0]['id']}/move", json={"stage_id": stages["review"]}, headers=mgr
        ).status_code
        == 403
    )
    # An ordinary employee sees nothing.
    assert client.get(f"{URL}/requisitions", headers=h(rec, R.EMPLOYEE)).json()["items"] == []
    assert client.get(f"{URL}/candidates/{c['id']}", headers=h(rec, R.EMPLOYEE)).status_code == 404


def test_anonymize_erases_identity_and_documents(client, db, rec):
    c = candidate(client, rec)
    client.post(
        f"{URL}/candidates/{c['id']}/documents",
        files={"file": ("cv.docx", docx_bytes(), "application/octet-stream")},
        headers=h(rec, R.HR_EXECUTIVE),
    )
    client.post(f"{URL}/candidates/{c['id']}/notes", json={"body": "note"}, headers=h(rec, R.HR_EXECUTIVE))
    assert client.delete(f"{URL}/candidates/{c['id']}", headers=h(rec, R.HR_EXECUTIVE)).status_code == 204
    row = db.get(Candidate, c["id"])
    db.refresh(row)
    assert row.status == "anonymized" and row.email is None and row.first_name == "Anonymized"
    assert db.scalar(select(StoredFile).where(StoredFile.purpose == "candidate_document")) is None


def test_retention_job(client, db, rec):
    from datetime import UTC, datetime, timedelta

    from app.services import recruitment_service

    c = candidate(client, rec)
    assert recruitment_service.apply_retention(db, now=datetime.now(UTC) + timedelta(days=4000)) == 0  # no period set
    client.put(f"{URL}/settings", json={"retention_days": 365}, headers=h(rec, R.HR_EXECUTIVE))
    assert recruitment_service.apply_retention(db, now=datetime.now(UTC) + timedelta(days=366)) == 1
    db.expire_all()
    assert db.get(Candidate, c["id"]).status == "anonymized"


def test_tenant_isolation(client, db, rec, globex):
    grant(db, globex)
    c = candidate(client, rec)
    req = approved(client, rec)
    g = h(globex, R.COMPANY_ADMIN)
    assert client.get(f"{URL}/candidates/{c['id']}", headers=g).status_code == 404
    assert client.get(f"{URL}/requisitions/{req['id']}", headers=g).status_code == 404
    assert client.get(f"{URL}/candidates", headers=g).json()["items"] == []
    r = client.post(f"{URL}/applications", json={"candidate_id": c["id"], "requisition_id": req["id"]}, headers=g)
    assert r.status_code == 404
