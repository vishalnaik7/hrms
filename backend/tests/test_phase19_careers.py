"""Phase 19 module 5: the public career portal. Only published, open jobs are listed with safe
fields (no internal recruitment data); a disabled page, a plan without recruitment and an unknown
company look the same (404); applications pass honeypot, signed form token, minimum fill time,
consent and rate limits; candidates are reused by email and duplicate applications refused;
the status check needs the reference and the private code; isolation and audit."""

# ruff: noqa: F811 - pytest fixtures imported from test_recruitment are used as parameters
import time
from datetime import date, timedelta

from sqlalchemy import func, select, update

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import Application, AuditLog, Candidate, CandidateNote, CareerSubmission, JobRequisition
from app.services import careers_service
from tests.conftest import auth_headers
from tests.test_recruitment import URL, approved, docx_bytes, grant, h, rec  # noqa: F401

P = "/api/v1/careers"
S = f"{URL}/careers/settings"
SITE = {
    "enabled": True,
    "headline": "Build with us",
    "intro": "We hire",
    "privacy_notice": "We keep your data 1 year.",
    "min_fill_seconds": 0,
}

SAFE = {"id", "title", "department", "location", "employment_type", "workplace", "published_at", "deadline", "salary"}


def enable(client, fx, **kw):
    r = client.put(S, json={**SITE, **kw}, headers=h(fx, R.HR_ADMIN))
    assert r.status_code == 200, r.text
    return r.json()


def published(client, fx, **extra):
    req = approved(client, fx, **extra)
    r = client.post(f"{URL}/requisitions/{req['id']}/publish", json={}, headers=h(fx, R.HR_EXECUTIVE))
    assert r.status_code == 200, r.text
    return r.json()


def form(client, fx, job_id):
    r = client.get(f"{P}/jobs/{job_id}/form", headers=fx.host)
    assert r.status_code == 200, r.text
    return r.json()["token"]


def apply(client, fx, job_id, *, token=None, email="asha@example.org", **fields):
    data = {
        "first_name": "Asha",
        "last_name": "Rao",
        "email": email,
        "phone": "+91 99887 76655",
        "consent": "true",
        "form_token": token if token is not None else form(client, fx, job_id),
        **fields,
    }
    return client.post(
        f"{P}/jobs/{job_id}/apply",
        data=data,
        files={
            "resume": (
                "cv.docx",
                docx_bytes(),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        headers=fx.host,
    )


def test_settings_need_permission_and_privacy_notice(client, rec):
    assert client.put(S, json=SITE, headers=h(rec, R.EMPLOYEE)).status_code == 403
    r = client.put(S, json={**SITE, "privacy_notice": ""}, headers=h(rec, R.HR_ADMIN))
    assert r.status_code == 422 and r.json()["error"]["code"] == "privacy_notice_required"
    assert enable(client, rec)["enabled"] is True
    assert client.get(S, headers=h(rec, R.HR_ADMIN)).json()["headline"] == "Build with us"


def test_public_listing_exposes_only_open_jobs_and_safe_fields(client, db, rec):
    # Disabled and unknown pages look the same.
    assert client.get(f"{P}/site", headers=rec.host).status_code == 404
    assert client.get(f"{P}/jobs", headers=rec.host).status_code == 404
    enable(client, rec)
    site = client.get(f"{P}/site", headers=rec.host).json()
    assert site["company"] == rec.org.name and site["privacy_notice"]
    eng = rec.departments[next(iter(rec.departments))]
    open_job = published(
        client,
        rec,
        title="Platform Engineer",
        department_id=str(eng.id),
        location="Pune",
        description="Build the platform",
    )
    paid = published(client, rec, title="Data Analyst")
    for jid, public in ((open_job["id"], False), (paid["id"], True)):
        db.execute(
            update(JobRequisition)
            .where(JobRequisition.id == jid)
            .values(salary_min=50000, salary_max=80000, salary_currency="INR", salary_public=public)
        )
    draft = approved(client, rec, title="Hidden Approved Role")
    expired = published(client, rec, title="Expired Role")
    db.execute(
        update(JobRequisition)
        .where(JobRequisition.id == expired["id"])
        .values(deadline=date.today() - timedelta(days=1))
    )
    db.commit()
    page = client.get(f"{P}/jobs", headers=rec.host).json()
    titles = {j["title"] for j in page["items"]}
    assert titles == {"Platform Engineer", "Data Analyst"} and page["total"] == 2
    for job in page["items"]:
        assert set(job) <= SAFE
    by = {j["title"]: j for j in page["items"]}
    assert "salary" not in by["Platform Engineer"] and by["Data Analyst"]["salary"]["currency"] == "INR"
    assert page["departments"] == [eng.name]
    assert client.get(f"{P}/jobs", params={"q": "data"}, headers=rec.host).json()["total"] == 1
    assert client.get(f"{P}/jobs", params={"location": "pune"}, headers=rec.host).json()["total"] == 1
    detail = client.get(f"{P}/jobs/{open_job['id']}", headers=rec.host).json()
    assert detail["description"] == "Build the platform"
    leaked = {"hiring_manager_id", "vacancies", "priority", "status", "created_by", "salary_min", "internal_notes"}
    assert not leaked & set(detail)
    assert client.get(f"{P}/jobs/{draft['id']}", headers=rec.host).status_code == 404
    assert client.get(f"{P}/jobs/{expired['id']}", headers=rec.host).status_code == 404
    assert client.get(f"{P}/jobs/{paid['id']}/form", headers=rec.host).status_code == 200
    # Turning the page off hides everything again.
    enable(client, rec, enabled=False)
    assert client.get(f"{P}/jobs/{open_job['id']}", headers=rec.host).status_code == 404


def test_application_creates_candidate_and_status_check(client, db, rec, outbox):
    enable(client, rec)
    job = published(client, rec, title="Platform Engineer")
    r = apply(client, rec, job["id"], cover_note="I love Postgres")
    assert r.status_code == 201, r.text
    out = r.json()
    assert out["reference"].startswith("CH-") and out["status_token"]
    cand = db.scalar(
        select(Candidate).where(Candidate.tenant_id == rec.org.id, Candidate.normalized_email == "asha@example.org")
    )
    assert cand is not None and cand.source == "careers" and cand.consent_at is not None
    app_ = db.scalar(select(Application).where(Application.candidate_id == cand.id))
    assert app_ is not None and app_.source == "careers"
    assert db.scalar(select(CandidateNote.body).where(CandidateNote.candidate_id == cand.id)).endswith(
        "I love Postgres"
    )
    sub = db.scalar(select(CareerSubmission).where(CareerSubmission.reference == out["reference"]))
    assert sub is not None and out["status_token"] not in sub.status_token_hash  # stored hashed
    assert any(m.kind == "career_application_received" and m.to == "asha@example.org" for m in outbox)
    assert (
        db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "careers.application_received"))
        == 1
    )
    # Status needs both the reference and the private code; the answer is coarse.
    st = client.post(
        f"{P}/status", json={"reference": out["reference"], "token": out["status_token"]}, headers=rec.host
    )
    assert (
        st.status_code == 200
        and st.json()["status"] == "received"
        and set(st.json()) == {"reference", "job_title", "submitted_at", "status"}
    )
    bad = client.post(f"{P}/status", json={"reference": out["reference"], "token": "x" * 20}, headers=rec.host)
    assert bad.status_code == 404
    # The same person again: duplicate refused, candidate reused for another job.
    assert apply(client, rec, job["id"]).json()["error"]["code"] == "already_applied"
    other = published(client, rec, title="Data Analyst")
    assert apply(client, rec, other["id"], email="ASHA@example.org").status_code == 201
    assert (
        db.scalar(select(func.count()).select_from(Candidate).where(Candidate.normalized_email == "asha@example.org"))
        == 1
    )


def test_spam_protection(client, db, rec, monkeypatch):
    enable(client, rec, min_fill_seconds=30)
    job = published(client, rec, title="Platform Engineer")
    assert apply(client, rec, job["id"]).json()["error"]["code"] == "too_fast"
    aged = careers_service.form_token(db, rec.org.id, job["id"], now=time.time() - 60)["token"]
    assert (
        apply(client, rec, job["id"], token=aged, website="http://spam.example").json()["error"]["code"] == "rejected"
    )
    assert apply(client, rec, job["id"], token="123.deadbeef").json()["error"]["code"] == "form_expired"
    stale = careers_service.form_token(db, rec.org.id, job["id"], now=time.time() - 3 * 3600)["token"]
    assert apply(client, rec, job["id"], token=stale).json()["error"]["code"] == "form_expired"
    other = published(client, rec, title="Data Analyst")
    wrong_job = careers_service.form_token(db, rec.org.id, other["id"], now=time.time() - 60)["token"]
    assert apply(client, rec, job["id"], token=wrong_job).json()["error"]["code"] == "form_expired"
    assert apply(client, rec, job["id"], token=aged, consent="false").json()["error"]["code"] == "consent_required"
    assert apply(client, rec, job["id"], token=aged, email="not-an-email").status_code == 422
    monkeypatch.setattr(careers_service, "IP_LIMIT_HOUR", 2)
    assert apply(client, rec, job["id"], token=aged, email="a1@example.org").status_code == 201
    assert (
        apply(
            client,
            rec,
            other["id"],
            token=careers_service.form_token(db, rec.org.id, other["id"], now=time.time() - 60)["token"],
            email="a2@example.org",
        ).status_code
        == 201
    )
    third = published(client, rec, title="Support Lead")
    t3 = careers_service.form_token(db, rec.org.id, third["id"], now=time.time() - 60)["token"]
    assert apply(client, rec, third["id"], token=t3, email="a3@example.org").status_code == 429
    assert db.scalar(select(func.count()).select_from(CareerSubmission)) == 2


def test_plan_gating_and_isolation(client, db, acme, globex):
    # Without the recruitment add-on the page does not exist, even if it was configured.
    assert client.put(S, json=SITE, headers=h(acme, R.HR_ADMIN)).status_code in (402, 403)
    grant(db, acme)
    enable(client, acme)
    job = published(client, acme, title="Platform Engineer")
    # Another company's host never shows or accepts this job.
    assert client.get(f"{P}/jobs/{job['id']}", headers=globex.host).status_code == 404
    assert client.get(f"{P}/jobs/{job['id']}/form", headers=globex.host).status_code == 404
    token = careers_service.form_token(db, acme.org.id, job["id"], now=time.time() - 60)["token"]
    assert apply(client, globex, job["id"], token=token).status_code == 404
    assert client.get(S, headers=auth_headers(globex.users[R.COMPANY_ADMIN])).status_code in (402, 403)
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(CareerSubmission)) == 0
