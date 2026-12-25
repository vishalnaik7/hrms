"""Phase 19 batch 3, module 13: course content. HR adds documents (type-checked uploads), https
links, external video links (no video is hosted) and text; learners see the outline before enrolling
but open content only once enrolled; modules marked done drive progress (never 100% on their own);
required content must be done before self-completion; isolation; audit."""

from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import AuditLog, Enrolment
from tests.conftest import auth_headers

C = "/api/v1/learning/courses"
PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def h(fx, role):
    return auth_headers(fx.users[role])


def course(client, fx):
    r = client.post(C, json={"title": "Data protection", "status": "published"}, headers=h(fx, R.HR_ADMIN))
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_adding_content_is_hr_only_and_validated(client, acme, globex):
    cid = course(client, acme)
    url = f"{C}/{cid}/modules"
    text = {"kind": "text", "title": "Why it matters", "body": "Personal data must be protected."}
    assert client.post(url, json=text, headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert client.post(url, json=text, headers=h(acme, R.MANAGER)).status_code == 403
    insecure = client.post(
        url, json={"kind": "link", "title": "Policy", "url": "http://example.com"}, headers=h(acme, R.HR_ADMIN)
    )
    assert insecure.status_code == 422 and insecure.json()["error"]["code"] == "invalid_url"
    script = client.post(
        url, json={"kind": "video_link", "title": "Intro", "url": "javascript:alert(1)"}, headers=h(acme, R.HR_ADMIN)
    )
    assert script.status_code == 422
    assert (
        client.post(url, json={"kind": "text", "title": "Empty", "body": "  "}, headers=h(acme, R.HR_ADMIN)).status_code
        == 422
    )
    assert client.post(url, json=text, headers=h(acme, R.HR_ADMIN)).status_code == 201
    video = client.post(
        url,
        json={"kind": "video_link", "title": "Intro video", "url": "https://video.example.com/watch/1"},
        headers=h(acme, R.HR_ADMIN),
    )
    assert video.status_code == 201 and video.json()["external"] is True
    # Uploads are type-checked.
    bad = client.post(
        f"{url}/upload",
        files={"file": ("x.exe", b"MZ\x90\x00binary", "application/octet-stream")},
        data={"title": "Not a document"},
        headers=h(acme, R.HR_ADMIN),
    )
    assert bad.status_code in (415, 422)
    up = client.post(
        f"{url}/upload",
        files={"file": ("handbook.pdf", PDF, "application/pdf")},
        data={"title": "Handbook", "required": "true"},
        headers=h(acme, R.HR_ADMIN),
    )
    assert up.status_code == 201, up.text
    assert up.json()["kind"] == "document" and up.json()["file"]["name"] == "handbook.pdf"
    assert client.get(url, headers=auth_headers(globex.users[R.COMPANY_ADMIN])).status_code == 404


def test_enrolment_gates_content_and_drives_progress(client, db, acme):
    cid = course(client, acme)
    url = f"{C}/{cid}/modules"
    t = client.post(
        url, json={"kind": "text", "title": "Read me", "body": "Lock your screen."}, headers=h(acme, R.HR_ADMIN)
    ).json()
    doc = client.post(
        f"{url}/upload",
        files={"file": ("guide.pdf", PDF, "application/pdf")},
        data={"title": "Guide"},
        headers=h(acme, R.HR_ADMIN),
    ).json()
    client.post(
        url,
        json={"kind": "link", "title": "Extra reading", "url": "https://example.com/x", "required": False},
        headers=h(acme, R.HR_ADMIN),
    )
    # Before enrolling: the outline only.
    outline = client.get(url, headers=h(acme, R.EMPLOYEE)).json()
    assert outline["can_open"] is False and len(outline["modules"]) == 3
    assert all(m["body"] is None and m["url"] is None for m in outline["modules"])
    assert client.get(f"{url}/{doc['id']}/file", headers=h(acme, R.EMPLOYEE)).status_code == 403
    assert client.post(f"{url}/{t['id']}/done", headers=h(acme, R.EMPLOYEE)).status_code == 409
    e = client.post(f"{C}/{cid}/enrolments", json={}, headers=h(acme, R.EMPLOYEE)).json()[0]
    opened = client.get(url, headers=h(acme, R.EMPLOYEE)).json()
    assert opened["can_open"] is True and opened["modules"][0]["body"] == "Lock your screen."
    f = client.get(f"{url}/{doc['id']}/file", headers=h(acme, R.EMPLOYEE))
    assert f.status_code == 200 and f.content == PDF and "attachment" in f.headers["content-disposition"]
    # Self-completion needs the required modules.
    early = client.patch(
        f"/api/v1/learning/enrolments/{e['id']}", json={"action": "complete"}, headers=h(acme, R.EMPLOYEE)
    )
    assert early.status_code == 409 and early.json()["error"]["code"] == "content_incomplete"
    r = client.post(f"{url}/{t['id']}/done", headers=h(acme, R.EMPLOYEE))
    assert r.status_code == 200
    assert client.post(f"{url}/{t['id']}/done", headers=h(acme, R.EMPLOYEE)).status_code == 200  # idempotent
    db.expire_all()
    assert db.get(Enrolment, e["id"]).progress == 50
    client.post(f"{url}/{doc['id']}/done", headers=h(acme, R.EMPLOYEE))
    db.expire_all()
    assert db.get(Enrolment, e["id"]).progress == 99  # 100 only on completion
    done = client.patch(
        f"/api/v1/learning/enrolments/{e['id']}", json={"action": "complete"}, headers=h(acme, R.EMPLOYEE)
    )
    assert done.status_code == 200 and done.json()["status"] == "completed"
    # Archived modules disappear for learners.
    client.patch(f"{url}/{t['id']}", json={"status": "archived"}, headers=h(acme, R.HR_ADMIN))
    assert len(client.get(url, headers=h(acme, R.EMPLOYEE)).json()["modules"]) == 2
    assert len(client.get(url, headers=h(acme, R.HR_ADMIN)).json()["modules"]) == 3
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.action.like("learning.module%"))))
    assert {"learning.module_added", "learning.module_updated"} <= actions
