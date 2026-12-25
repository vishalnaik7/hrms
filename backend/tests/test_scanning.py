"""Malware scanning (Phase 9) against the real ClamAV daemon of docker compose (127.0.0.1:3310).

Skipped — and reported as skipped — when clamd is not running. The EICAR string is the industry
standard harmless test signature; it never touches a real employee record outside this test's
rolled-back transaction.
"""

import hashlib
import io
import logging
import os
import socket
import zipfile

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.integrations import scanner as scanner_mod
from app.integrations.scanner import ClamdScanner
from app.integrations.storage import get_storage, new_key
from app.models import AuditLog, StoredFile
from app.services import file_service
from tests.conftest import auth_headers

R = RoleCode
HOST = os.environ.get("CLAMAV_TEST_HOST", "127.0.0.1")
PORT = int(os.environ.get("CLAMAV_TEST_PORT", "3310"))
# The EICAR test file, assembled so this source file itself is not flagged.
EICAR = ("X5O!P%@AP[4\\PZX54(P^)7CC)7}$" + "EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*").encode()
PDF = b"%PDF-1.7\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n"


def infected_docx() -> bytes:
    """A Word file (accepted by the content check) carrying the EICAR file as a member; ClamAV
    unpacks archives, so it is detected."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", "<w:document/>")
        z.writestr("word/eicar.com", EICAR)
    return buf.getvalue()


def _clamd_up() -> bool:
    try:
        with socket.create_connection((HOST, PORT), timeout=2) as s:
            s.sendall(b"zPING\0")
            return s.recv(16).startswith(b"PONG")
    except OSError:
        return False


pytestmark = pytest.mark.skipif(not _clamd_up(), reason="ClamAV (docker compose service 'clamav') is not running")


@pytest.fixture
def clamav(monkeypatch):
    real = ClamdScanner(HOST, PORT)
    monkeypatch.setattr(scanner_mod, "get_scanner", lambda: real)
    monkeypatch.setattr(file_service, "get_scanner", lambda: real)
    return real


@pytest.fixture
def scanner_down(monkeypatch):
    down = ClamdScanner(HOST, 3999, timeout=1)  # nothing listens there
    monkeypatch.setattr(file_service, "get_scanner", lambda: down)
    return down


def upload(client, acme, data, name="contract.pdf"):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    cats = client.get("/api/v1/documents/categories", headers=hr).json()
    return client.post(
        f"/api/v1/employees/{acme.employees['me'].id}/documents",
        data={"category_id": cats[0]["id"]},
        files={"file": (name, data, "application/pdf")},
        headers=hr,
    )


def download(client, acme, doc_id):
    hr = auth_headers(acme.users[R.HR_ADMIN])
    link = client.post(f"/api/v1/documents/{doc_id}/download", headers=hr)
    if link.status_code != 200:
        return link
    url = link.json()["url"]
    return client.get(url[url.index("/api/v1") :], headers=acme.host)


def test_live_scanner_verdicts(clamav):
    assert clamav.version().startswith("ClamAV ")
    assert clamav.scan(PDF).result == "clean"
    v = clamav.scan(EICAR)
    assert v.result == "infected" and "Eicar" in v.detail
    assert ClamdScanner(HOST, 3999, timeout=1).scan(PDF).result == "error"  # never "clean"


def test_clean_upload_is_served(client, db, acme, clamav):
    r = upload(client, acme, PDF)
    assert r.status_code == 201, r.text
    assert r.json()["scan_status"] == "clean"
    f = db.scalars(select(StoredFile).where(StoredFile.tenant_id == acme.org.id)).one()
    assert f.scan_engine.startswith("ClamAV") and f.scanned_at is not None
    got = download(client, acme, r.json()["id"])
    assert got.status_code == 200 and got.content == PDF


def test_infected_upload_is_refused_and_logged(client, db, acme, clamav, caplog):
    # A PDF header makes it pass the type check; the EICAR body makes ClamAV flag it.
    with caplog.at_level(logging.WARNING):
        r = upload(client, acme, infected_docx(), name="contract.docx")
    assert r.status_code == 422 and r.json()["error"]["code"] == "file_infected"
    assert db.scalars(select(StoredFile).where(StoredFile.tenant_id == acme.org.id)).all() == []
    assert any("rejected by malware scanner" in m for m in caplog.messages)


def test_scanner_outage_fails_closed_then_worker_scans(client, db, acme, scanner_down, monkeypatch):
    r = upload(client, acme, PDF)
    assert r.status_code == 201
    assert r.json()["scan_status"] == "pending_scan"
    blocked = download(client, acme, r.json()["id"])
    assert blocked.status_code == 409 and blocked.json()["error"]["code"] == "file_not_available"
    # The worker retries with the scanner back.
    real = ClamdScanner(HOST, PORT)
    monkeypatch.setattr(file_service, "get_scanner", lambda: real)
    f = db.scalars(select(StoredFile).where(StoredFile.tenant_id == acme.org.id)).one()
    f.scan_next_at = None
    db.flush()
    assert file_service.scan_pending(db)["clean"] == 1
    assert download(client, acme, r.json()["id"]).status_code == 200


def _legacy(db, acme, data: bytes) -> StoredFile:
    """A file stored before scanning existed (migration 0013 marks such files pending_scan)."""
    key = new_key(acme.org.id, "employee_document", "pdf")
    get_storage().put(key, data)
    f = StoredFile(
        tenant_id=acme.org.id,
        purpose="employee_document",
        storage_key=key,
        content_type="application/pdf",
        size_bytes=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        scan_status="pending_scan",
    )
    db.add(f)
    db.flush()
    return f


def test_infected_legacy_file_is_quarantined(db, acme, clamav):
    f = _legacy(db, acme, infected_docx())
    report = file_service.scan_pending(db)
    assert report["quarantined"] == 1
    db.refresh(f)
    assert f.scan_status == "quarantined" and "Eicar" in f.scan_detail
    with pytest.raises(Exception, match="quarantined"):
        file_service.ensure_servable(f)
    audit = db.scalar(select(AuditLog).where(AuditLog.action == "security.file_quarantined"))
    assert audit.resource_id == str(f.id) and "contents" not in str(audit.meta)


def test_repeated_scan_errors_end_in_scan_failed(db, acme, scanner_down, monkeypatch):
    monkeypatch.setattr(file_service.get_settings(), "scan_max_attempts", 3)
    f = _legacy(db, acme, PDF)
    for _ in range(5):
        f.scan_next_at = None
        db.flush()
        file_service.scan_pending(db)
        db.refresh(f)
        if f.scan_status == "scan_failed":
            break
    assert f.scan_status == "scan_failed" and f.scan_attempts == 3
    assert not file_service.is_servable(f)


def test_import_files_are_scanned_before_parsing(client, acme, clamav, scanner_down, monkeypatch):
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    csv = b"email,first_name,last_name\n"
    # Scanner down: refused rather than parsed unscanned.
    r = client.post("/api/v1/company/imports", files={"file": ("u.csv", csv, "text/csv")}, headers=admin)
    assert r.status_code == 409 and r.json()["error"]["code"] == "scanner_unavailable"
    real = ClamdScanner(HOST, PORT)
    monkeypatch.setattr(file_service, "get_scanner", lambda: real)
    r = client.post("/api/v1/company/imports", files={"file": ("u.csv", EICAR, "text/csv")}, headers=admin)
    assert r.status_code == 422 and r.json()["error"]["code"] == "file_infected"
