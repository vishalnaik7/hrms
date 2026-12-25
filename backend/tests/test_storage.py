"""Shared object storage (Phase 9) against a real S3-compatible service: the MinIO container of
docker compose (127.0.0.1:9000). Tests are skipped — and reported as skipped — when it is not
running; nothing here is mocked.
"""

import hashlib
import io
import os
import time
import uuid

import httpx
import pytest
from sqlalchemy import select

from app.integrations import storage as storage_mod
from app.integrations.storage import FallbackStorage, LocalStorage, S3Storage, check_key, new_key, s3_client
from app.models import StorageMigration, StoredFile
from app.scripts.migrate_storage import delete_verified_sources, migrate

ENDPOINT = os.environ.get("STORAGE_TEST_ENDPOINT", "http://127.0.0.1:9000")
BUCKET = os.environ.get("STORAGE_TEST_BUCKET", "hrms-files")
ACCESS = os.environ.get("STORAGE_TEST_ACCESS_KEY", "hrms-minio")
SECRET = os.environ.get("STORAGE_TEST_SECRET_KEY", "dev-only-minio-password-change-me")


def _reachable() -> bool:
    try:
        return httpx.get(f"{ENDPOINT}/minio/health/live", timeout=2).status_code == 200
    except httpx.HTTPError:
        return False


pytestmark = pytest.mark.skipif(not _reachable(), reason="MinIO (docker compose service 'minio') is not running")


@pytest.fixture
def s3(monkeypatch) -> S3Storage:
    s = storage_mod.get_settings()
    monkeypatch.setattr(s, "storage_s3_access_key", ACCESS)
    monkeypatch.setattr(s, "storage_s3_secret_key", SECRET)
    client = s3_client(ENDPOINT)
    return S3Storage(client, BUCKET, presign_client=client)


def key(tenant=None, ext="pdf") -> str:
    return new_key(tenant or uuid.uuid4(), "employee_document", ext)


def test_put_get_head_delete_and_health(s3):
    k = key()
    s3.put(k, b"%PDF-1.4 hello", "application/pdf")
    assert s3.get(k) == b"%PDF-1.4 hello"
    info = s3.head(k)
    assert info is not None and info.size == 14 and info.content_type == "application/pdf"
    assert b"".join(s3.open(k)) == b"%PDF-1.4 hello"
    s3.delete(k)
    assert s3.get(k) is None and s3.head(k) is None and s3.open(k) is None
    assert s3.health().ok
    assert not S3Storage(s3.client, f"missing-{uuid.uuid4().hex[:8]}").health().ok


def test_streaming_upload_of_a_large_file(s3):
    k = key(ext="bin")
    data = os.urandom(9 * 1024 * 1024 + 123)  # above the multipart threshold
    digest = s3.put_stream(k, io.BytesIO(data), "application/octet-stream")
    assert digest == hashlib.sha256(data).hexdigest()
    assert s3.head(k).size == len(data)
    assert hashlib.sha256(b"".join(s3.open(k))).hexdigest() == digest
    s3.delete(k)


def test_objects_are_private_and_presigned_urls_expire(s3):
    k = key()
    s3.put(k, b"secret bytes", "application/pdf")
    anonymous = httpx.get(f"{ENDPOINT}/{BUCKET}/{k}")
    assert anonymous.status_code == 403
    url = s3.signed_url(k, expires_seconds=2, filename="../../etc/passwd.pdf", content_type="application/pdf")
    assert url is not None
    ok = httpx.get(url)
    assert ok.status_code == 200 and ok.content == b"secret bytes"
    assert 'filename=".._.._etc_passwd.pdf"' in ok.headers["content-disposition"]
    time.sleep(3)
    assert httpx.get(url).status_code == 403
    s3.delete(k)


def test_keys_are_validated():
    for bad in (
        "../x",
        "a/b/c.pdf",
        f"{uuid.uuid4()}/employee_document/../../x.pdf",
        f"{uuid.uuid4()}/Bad/{uuid.uuid4()}.pdf",
    ):
        with pytest.raises(ValueError):
            check_key(bad)


def test_fallback_reads_local_files_during_migration(s3, tmp_path):
    local = LocalStorage(str(tmp_path))
    k = key()
    local.put(k, b"old local file")
    both = FallbackStorage(s3, local)
    assert both.get(k) == b"old local file"
    assert both.signed_url(k, expires_seconds=60, filename="a.pdf", content_type="application/pdf") is None
    both.put(k2 := key(), b"new")
    assert s3.get(k2) == b"new" and local.get(k2) is None
    s3.delete(k2)


def _stored(db, fx, data: bytes, local: LocalStorage, *, corrupt=False) -> StoredFile:
    k = key(fx.org.id)
    local.put(k, b"tampered" if corrupt else data)
    f = StoredFile(
        tenant_id=fx.org.id,
        purpose="employee_document",
        storage_key=k,
        content_type="application/pdf",
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
    )
    db.add(f)
    db.flush()
    return f


def test_migration_verifies_checksums_retries_and_keeps_sources(db, acme, s3, tmp_path, monkeypatch):
    local = LocalStorage(str(tmp_path))
    good = _stored(db, acme, b"good document", local)
    bad = _stored(db, acme, b"original", local, corrupt=True)
    flaky = _stored(db, acme, b"flaky upload", local)
    real_put = s3.put
    calls = {"n": 0}

    def put_failing_once(k, data, ct=None):
        if k == flaky.storage_key and calls["n"] == 0:
            calls["n"] += 1
            raise ConnectionError("network glitch")
        return real_put(k, data, ct)

    monkeypatch.setattr(s3, "put", put_failing_once)
    r1 = migrate(db, local, s3)
    status = dict(db.execute(select(StorageMigration.stored_file_id, StorageMigration.status)).all())
    assert status[good.id] == "verified" and status[bad.id] == "failed" and status[flaky.id] == "failed"
    assert s3.get(bad.storage_key) is None  # a corrupt source is never uploaded
    assert (r1.verified, r1.failed) == (1, 2)
    # Re-running retries the failures and skips what is verified.
    r2 = migrate(db, local, s3)
    assert r2.already_verified >= 1 and r2.verified == 1  # the flaky one
    assert db.get(StorageMigration, flaky.id).attempts == 2
    # Sources are kept until explicitly deleted after the rollback window.
    assert local.get(good.storage_key) == b"good document"
    assert delete_verified_sources(db, local, s3, older_than_days=7) == 0
    assert delete_verified_sources(db, local, s3, older_than_days=0) == 2
    assert local.get(good.storage_key) is None and s3.get(good.storage_key) == b"good document"
    assert local.get(bad.storage_key) is not None  # failed: untouched
    for f in (good, flaky):
        s3.delete(f.storage_key)


def test_documents_upload_and_download_through_object_storage(client, db, acme, globex, s3, monkeypatch):
    """The employee document flow end to end with STORAGE_BACKEND=s3: stored in MinIO, served only
    after authorisation, never to another company."""
    from app.core.permissions import RoleCode
    from tests.conftest import auth_headers

    monkeypatch.setattr(storage_mod, "get_storage", lambda: s3)
    for mod in ("document_service", "file_service"):
        monkeypatch.setattr(f"app.services.{mod}.get_storage", lambda: s3, raising=False)
    hr = auth_headers(acme.users[RoleCode.HR_ADMIN])
    cats = client.get("/api/v1/documents/categories", headers=hr).json()
    emp = acme.employees["me"]
    pdf = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"
    r = client.post(
        f"/api/v1/employees/{emp.id}/documents",
        data={"category_id": cats[0]["id"]},
        files={"file": ("contract.pdf", pdf, "application/pdf")},
        headers=hr,
    )
    assert r.status_code == 201, r.text
    doc = r.json()
    stored = db.scalars(
        select(StoredFile).where(StoredFile.tenant_id == acme.org.id).order_by(StoredFile.created_at.desc())
    ).first()
    assert s3.get(stored.storage_key) == pdf  # the bytes live in MinIO
    assert stored.storage_key.split("/")[0] == str(acme.org.id)
    link = client.post(f"/api/v1/documents/{doc['id']}/download", headers=hr)
    assert link.status_code == 200, link.text
    url = link.json()["url"]
    path = url[url.index("/api/v1") :]
    got = client.get(path, headers=acme.host)
    assert got.status_code == 200 and got.content == pdf
    # Another company: neither a link nor the same link on its own host.
    g = auth_headers(globex.users[RoleCode.COMPANY_ADMIN])
    assert client.post(f"/api/v1/documents/{doc['id']}/download", headers=g).status_code == 404
    assert client.get(path, headers=globex.host).status_code in (403, 404)
    s3.delete(stored.storage_key)
