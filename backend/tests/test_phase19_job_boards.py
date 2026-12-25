"""Phase 19 batch 2, module 1: job board channels. Only the aggregator feed provider is live (the
named boards are listed as not connected and cannot be created); the feed token is shown once and
stored hashed; only published, open jobs posted to an active channel appear on its feed, with safe
fields and a tracked apply link; applications are attributed to the channel; wrong tokens,
disabled channels, a hidden career page and a plan without recruitment all answer 404; isolation."""

# ruff: noqa: F811 - pytest fixtures imported from test_recruitment are used as parameters
import hashlib
import time
import xml.etree.ElementTree as ET
from datetime import date, timedelta

from sqlalchemy import delete, func, select

from app.core.permissions import RoleCode as R
from app.db import rls
from app.models import AuditLog, Candidate, CareerSubmission, JobBoardChannel, TenantEntitlementOverride
from app.services import careers_service
from tests.conftest import auth_headers
from tests.test_phase19_careers import apply, enable, published
from tests.test_recruitment import URL, approved, grant, h, rec  # noqa: F401

J = f"{URL}/job-boards"
FEED = "/api/v1/job-feeds"
FEED_KEYS = {
    "id",
    "title",
    "department",
    "location",
    "employment_type",
    "workplace",
    "published_at",
    "deadline",
    "description",
    "salary_text",
    "url",
}


def channel(client, fx, name="Aggregator feed", **kw):
    r = client.post(f"{J}/channels", json={"provider": "xml_feed", "name": name, **kw}, headers=h(fx, R.HR_EXECUTIVE))
    assert r.status_code == 201, r.text
    return r.json()


def post(client, fx, job_id, *channel_ids):
    return client.post(
        f"{J}/requisitions/{job_id}/postings", json={"channel_ids": list(channel_ids)}, headers=h(fx, R.HR_EXECUTIVE)
    )


def feed(client, fx, token, kind="json"):
    return client.get(f"{FEED}/{token}.{kind}", headers=fx.host)


def test_providers_and_channel_secrets(client, db, rec):
    providers = {p["key"]: p for p in client.get(f"{J}/providers", headers=h(rec, R.HR_EXECUTIVE)).json()}
    assert providers["xml_feed"]["live"] is True
    # Named boards are honest about not being connected, and cannot be created.
    for key in ("linkedin", "indeed", "naukri", "monster"):
        assert providers[key]["live"] is False
        r = client.post(f"{J}/channels", json={"provider": key, "name": key}, headers=h(rec, R.HR_EXECUTIVE))
        assert r.status_code == 409 and r.json()["error"]["code"] == "provider_not_connected"
    assert (
        client.post(f"{J}/channels", json={"provider": "nope", "name": "x1"}, headers=h(rec, R.HR_EXECUTIVE)).json()[
            "error"
        ]["code"]
        == "unknown_provider"
    )
    # Only recruiters manage channels.
    assert client.get(f"{J}/channels", headers=h(rec, R.EMPLOYEE)).status_code == 403
    assert (
        client.post(f"{J}/channels", json={"provider": "xml_feed", "name": "xx"}, headers=h(rec, R.MANAGER)).status_code
        == 403
    )
    c = channel(client, rec)
    token = c["feed_token"]
    assert c["feed_urls"]["xml"].endswith(f"/api/v1/job-feeds/{token}.xml")
    assert c["token_hint"].endswith(token[-4:])
    row = db.get(JobBoardChannel, c["id"])
    assert row.feed_token_hash == hashlib.sha256(token.encode()).hexdigest() and token not in row.feed_token_hash
    # Never shown again.
    listed = client.get(f"{J}/channels", headers=h(rec, R.HR_EXECUTIVE)).json()
    assert len(listed) == 1 and "feed_token" not in listed[0] and "feed_urls" not in listed[0]
    dup = client.post(
        f"{J}/channels", json={"provider": "xml_feed", "name": "Aggregator feed"}, headers=h(rec, R.HR_EXECUTIVE)
    )
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "duplicate_name"
    assert (
        db.scalar(select(func.count()).select_from(AuditLog).where(AuditLog.action == "job_board.channel_created")) == 1
    )


def test_posting_lifecycle_and_public_feed(client, db, rec):
    enable(client, rec)
    c = channel(client, rec)
    token = c["feed_token"]
    draft = approved(client, rec, title="Not yet published")
    r = post(client, rec, draft["id"], c["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "not_published"
    job = published(client, rec, title="Platform Engineer", description="Build the platform")
    other = published(client, rec, title="Data Analyst")
    expired = published(client, rec, title="Old role", deadline=str(date.today() + timedelta(days=1)))
    # Nothing is posted yet: the feed is empty (not auto-post).
    assert feed(client, rec, token).json()["jobs"] == []
    r = post(client, rec, job["id"], c["id"])
    assert r.status_code == 200, r.text
    assert r.json()[0]["status"] == "live" and r.json()[0]["visible"] is True
    assert post(client, rec, expired["id"], c["id"]).status_code == 200
    db.execute(
        JobBoardChannel.__table__.update().where(JobBoardChannel.id == c["id"]).values(fetch_count=0)
    )  # keep counter deterministic
    from app.models import JobRequisition

    db.execute(
        JobRequisition.__table__.update()
        .where(JobRequisition.id == expired["id"])
        .values(deadline=date.today() - timedelta(days=1))
    )
    db.commit()
    out = feed(client, rec, token).json()
    assert [j["title"] for j in out["jobs"]] == ["Platform Engineer"]  # unposted and expired jobs excluded
    j = out["jobs"][0]
    assert set(j) <= FEED_KEYS and "salary_text" not in j  # salary only when the requisition makes it public
    assert j["url"].endswith(f"/careers/jobs/{job['id']}?ch={c['id']}")
    xml = feed(client, rec, token, "xml")
    assert xml.status_code == 200 and xml.headers["content-type"].startswith("application/xml")
    root = ET.fromstring(xml.content)  # noqa: S314 - our own feed, generated by ElementTree
    assert [e.findtext("title") for e in root.findall("job")] == ["Platform Engineer"]
    assert "hiring_manager" not in xml.text and "vacancies" not in xml.text
    assert db.get(JobBoardChannel, c["id"]).fetch_count == 2
    # Wrong token, unpublished career page: one answer.
    assert feed(client, rec, "x" * 32).status_code == 404
    # Removing the posting takes the job off the feed.
    r = client.delete(f"{J}/requisitions/{job['id']}/postings/{c['id']}", headers=h(rec, R.HR_EXECUTIVE))
    assert r.status_code == 200 and r.json()[0]["status"] == "removed"
    assert feed(client, rec, token).json()["jobs"] == []
    # An auto-post channel carries every published, open job.
    auto = channel(client, rec, name="Everything", auto_post=True)
    titles = {j["title"] for j in feed(client, rec, auto["feed_token"]).json()["jobs"]}
    assert titles == {"Platform Engineer", other["title"]}
    # Rotating the token retires the old one.
    rot = client.post(f"{J}/channels/{auto['id']}/rotate-token", headers=h(rec, R.HR_EXECUTIVE))
    assert rot.status_code == 200
    assert feed(client, rec, auto["feed_token"]).status_code == 404
    assert feed(client, rec, rot.json()["feed_token"]).status_code == 200
    # A disabled channel has no feed and takes no postings.
    r = client.patch(f"{J}/channels/{auto['id']}", json={"status": "disabled"}, headers=h(rec, R.HR_EXECUTIVE))
    assert r.status_code == 200 and r.json()["status"] == "disabled"
    assert feed(client, rec, rot.json()["feed_token"]).status_code == 404
    r = post(client, rec, job["id"], auto["id"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "channel_disabled"
    # A hidden career page hides every feed.
    enable(client, rec, enabled=False)
    assert post(client, rec, job["id"], c["id"]).status_code == 200
    assert feed(client, rec, token).status_code == 404
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.action.like("job_board.%"))))
    assert {"job_board.channel_created", "job_board.removed"} <= actions


def test_applications_are_attributed_to_the_channel(client, db, rec, globex):
    enable(client, rec)
    c = channel(client, rec)
    job = published(client, rec, title="Platform Engineer")
    assert post(client, rec, job["id"], c["id"]).status_code == 200
    token = careers_service.form_token(db, rec.org.id, job["id"], now=time.time() - 60)["token"]
    assert apply(client, rec, job["id"], token=token, channel=str(c["id"])).status_code == 201
    # A garbage or foreign channel id is ignored, never an error.
    assert apply(client, rec, job["id"], token=token, email="b@example.org", channel="not-a-uuid").status_code == 201
    subs = dict(
        db.execute(
            select(Candidate.normalized_email, CareerSubmission.channel_id).join(
                Candidate, Candidate.id == CareerSubmission.candidate_id
            )
        )
        .tuples()
        .all()
    )
    assert str(subs["asha@example.org"]) == str(c["id"]) and subs["b@example.org"] is None
    listed = client.get(f"{J}/channels", headers=h(rec, R.HR_EXECUTIVE)).json()[0]
    assert listed["applications"] == 1 and listed["live_postings"] == 1
    postings = client.get(f"{J}/requisitions/{job['id']}/postings", headers=h(rec, R.HR_EXECUTIVE)).json()
    assert postings[0]["applications"] == 1


def test_plan_gating_and_isolation(client, db, rec, globex):
    enable(client, rec)
    c = channel(client, rec)
    job = published(client, rec, title="Platform Engineer")
    assert post(client, rec, job["id"], c["id"]).status_code == 200
    # Another company's host never serves this feed, and its admins never see the channel.
    assert feed(client, globex, c["feed_token"]).status_code == 404
    grant(db, globex)
    g = auth_headers(globex.users[R.COMPANY_ADMIN])
    assert client.get(f"{J}/channels", headers=g).json() == []
    assert client.patch(f"{J}/channels/{c['id']}", json={"status": "disabled"}, headers=g).status_code == 404
    assert client.post(f"{J}/channels/{c['id']}/rotate-token", headers=g).status_code == 404
    assert client.get(f"{J}/requisitions/{job['id']}/postings", headers=g).status_code == 404
    with rls.tenant_scope(db, globex.org.id):
        assert db.scalar(select(func.count()).select_from(JobBoardChannel)) == 0
    # Without the recruitment add-on the feed disappears.
    db.execute(delete(TenantEntitlementOverride).where(TenantEntitlementOverride.tenant_id == rec.org.id))
    db.commit()
    assert feed(client, rec, c["feed_token"]).status_code == 404
    assert client.get(f"{J}/channels", headers=h(rec, R.HR_EXECUTIVE)).status_code in (402, 403)
