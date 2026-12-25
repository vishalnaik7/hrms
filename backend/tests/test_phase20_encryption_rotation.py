"""Phase 20, batch 1: versioned encryption keys and key rotation."""

import base64
import hashlib
import logging
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select, text

from app.core import secrets as secret_box
from app.core.config import Settings, get_settings
from app.core.permissions import RoleCode
from app.core.security import create_access_token
from app.integrations.storage import get_storage, new_key
from app.models import (
    AuditLog,
    Base,
    EmployeeStatutoryProfile,
    EncryptionKey,
    EncryptionRotationFailure,
    EncryptionRotationRun,
    StoredFile,
    TaxDeclaration,
)
from app.services import encryption_rotation_service as rotation
from tests.conftest import PLATFORM_HOST, auth_headers

K1 = base64.b64encode(bytes(range(32))).decode()
K2 = base64.urlsafe_b64encode(bytes(range(100, 132))).decode()
K1_OTHER = base64.b64encode(bytes(range(1, 33))).decode()
API = "/api/v1/platform/security/encryption"


@pytest.fixture
def keys(monkeypatch):
    """Configure the keyring for a test: ``keys(active, k1=..., k2=...)``."""
    settings = get_settings()

    def use(active: str, **material: str) -> None:
        monkeypatch.setattr(settings, "secrets_encryption_keys", ",".join(f"{k}:{v}" for k, v in material.items()))
        monkeypatch.setattr(settings, "secrets_active_key_id", active)
        secret_box.reset_keyring()

    yield use
    monkeypatch.undo()
    secret_box.reset_keyring()


def _legacy(value: str) -> str:
    return secret_box.keyring().legacy.encrypt(value.encode()).decode()


# --- the keyring --------------------------------------------------------------------------------


def test_new_values_use_the_active_key_and_every_older_format_stays_readable(keys):
    legacy = _legacy("legacy-value")
    derived = secret_box.encrypt("derived-value")
    assert legacy.startswith("gAAAAA") and secret_box.key_id_of(legacy) == "legacy"
    assert derived.startswith("ench1:k0:")

    keys("k2", k1=K1, k2=K2)
    fresh = secret_box.encrypt("new-value")
    assert fresh.startswith("ench1:k2:") and secret_box.key_id_of(fresh) == "k2"
    old = secret_box.encrypt_with("k1-value", "k1")
    # Pre-Phase-20 Fernet values, values under the derived key and under older keys all decrypt.
    assert secret_box.decrypt(legacy) == "legacy-value"
    assert secret_box.decrypt(derived) == "derived-value"
    assert secret_box.decrypt(old) == "k1-value"
    assert secret_box.decrypt(fresh) == "new-value"
    # Random nonces: the same plaintext never gives the same value.
    assert secret_box.encrypt("same") != secret_box.encrypt("same")


@pytest.mark.parametrize(
    ("mangle", "reason"),
    [
        (lambda t: t[:-4] + ("AAAA" if not t.endswith("AAAA") else "BBBB"), "tampered"),
        (lambda t: t.replace("ench1:k1:", "ench1:k2:"), "tampered"),  # moved to another key id
        (lambda t: t.replace("ench1:k1:", "ench1:zz:"), "unknown_key"),
        (lambda t: t[:20], "malformed"),
        (lambda _t: "plain text", "malformed"),
        (lambda _t: "gAAAAAbroken", "tampered"),
    ],
)
def test_invalid_ciphertext_is_detected(keys, caplog, mangle, reason):
    keys("k2", k1=K1, k2=K2)
    token = secret_box.encrypt_with("4111111111111111", "k1")
    bad = mangle(token)
    with pytest.raises(secret_box.CipherError) as e:
        secret_box.decrypt_strict(bad)
    assert e.value.reason == reason
    caplog.set_level(logging.DEBUG)
    assert secret_box.decrypt(bad) is None
    assert "4111111111111111" not in caplog.text and K1 not in caplog.text


@pytest.mark.parametrize(
    ("raw", "active", "message"),
    [
        ("k1:notbase64!!", "k1", "not valid base64"),
        (f"k1:{base64.b64encode(b'short').decode()}", "k1", "32 bytes"),
        (f"k1:{K1},k1:{K2}", "k1", "appears twice"),
        (f"K1:{K1}", "K1", "lowercase id"),
        (f"legacy:{K1}", "legacy", "lowercase id"),
        (f"k1:{K1}", "k9", "must name one of the keys"),
        ("", "k5", "SECRETS_ENCRYPTION_KEYS is empty"),
    ],
)
def test_invalid_key_configuration_never_starts(raw, active, message):
    with pytest.raises(ValueError, match=message) as e:
        Settings(secrets_encryption_keys=raw, secrets_active_key_id=active)
    assert K1 not in str(e.value) and K2 not in str(e.value)


def test_a_key_management_provider_is_refused_rather_than_faked():
    with pytest.raises(ValueError, match="no key-management service is connected"):
        Settings(secrets_key_provider="kms")


def test_fingerprints_do_not_reveal_keys(keys):
    keys("k1", k1=K1)
    fp = secret_box.fingerprint("k1")
    raw = base64.b64decode(K1)
    assert len(fp) == 32 and K1 not in fp and raw.hex() not in fp and fp != hashlib.sha256(raw).hexdigest()[:32]
    keys("k1", k1=K1_OTHER)
    assert secret_box.fingerprint("k1") != fp


def test_every_encrypted_column_is_registered_for_rotation():
    registered = {(loc.table, loc.column) for loc in rotation.LOCATIONS if loc.kind == "column"}
    found = {
        (t.name, c.name) for t in Base.metadata.tables.values() for c in t.columns if c.name.endswith("_encrypted")
    }
    assert found and found == registered
    assert "tax_declarations.rent.landlord_pan_encrypted" in rotation.BY_NAME
    assert "stored_files.bank_salary_file" in rotation.BY_NAME


# --- rotation -----------------------------------------------------------------------------------


class Seeded:
    """Encrypted values across locations and two companies, with their plaintexts."""

    def __init__(self, db, factory, acme, globex, owner):
        self.db = db
        self.expect: dict[tuple[str, str], str] = {}
        legacy = _legacy  # values from before Phase 20
        k1 = lambda v: secret_box.encrypt_with(v, "k1")  # noqa: E731

        self.acme_emp = factory.employee(acme)
        self.globex_emp = factory.employee(globex)
        self.acme_prof = EmployeeStatutoryProfile(
            tenant_id=acme.org.id,
            employee_id=self.acme_emp.id,
            pan_encrypted=legacy("ACMEP1234A"),
            uan_encrypted=k1("100200300400"),
        )
        self.globex_prof = EmployeeStatutoryProfile(
            tenant_id=globex.org.id, employee_id=self.globex_emp.id, pan_encrypted=k1("GLOBX5678B")
        )
        db.add_all([self.acme_prof, self.globex_prof])
        db.flush()
        self.expect[("employee_statutory_profiles.pan_encrypted", str(self.acme_prof.id))] = "ACMEP1234A"
        self.expect[("employee_statutory_profiles.uan_encrypted", str(self.acme_prof.id))] = "100200300400"
        self.expect[("employee_statutory_profiles.pan_encrypted", str(self.globex_prof.id))] = "GLOBX5678B"

        user = acme.users[RoleCode.EMPLOYEE]
        user.mfa_secret_encrypted = legacy("JBSWY3DPEHPK3PXP")
        self.expect[("users.mfa_secret_encrypted", str(user.id))] = "JBSWY3DPEHPK3PXP"
        owner.membership.mfa_secret_encrypted = k1(owner.test_mfa_secret)
        self.expect[("platform_memberships.mfa_secret_encrypted", str(owner.membership.id))] = owner.test_mfa_secret

        self.decl = TaxDeclaration(
            tenant_id=acme.org.id,
            employee_id=self.acme_emp.id,
            financial_year="2026-27",
            rent=[
                {
                    "from": "2026-04",
                    "to": "2026-09",
                    "landlord_pan_encrypted": legacy("LANDL1111A"),
                    "landlord_pan_last4": "111A",
                },
                {"from": "2026-10", "to": "2027-03", "monthly_rent": "20000"},
            ],
        )
        db.add(self.decl)
        db.flush()
        self.expect[("tax_declarations.rent.landlord_pan_encrypted", f"{self.decl.id}#0")] = "LANDL1111A"

        self.file_plain = "H,ACME,BANKFILE\nD,E00001,4400000\n"
        sealed = legacy(self.file_plain).encode("ascii")
        key = new_key(acme.org.id, "bank_salary_file", "enc")
        get_storage().put(key, sealed, "application/octet-stream")
        self.file = StoredFile(
            tenant_id=acme.org.id,
            purpose="bank_salary_file",
            storage_key=key,
            content_type="application/octet-stream",
            size_bytes=len(sealed),
            sha256=hashlib.sha256(sealed).hexdigest(),
            original_name="BSF-1.enc",
            scan_status="not_required",
        )
        db.add(self.file)
        db.flush()
        self.old_file_key = key

    def values(self) -> dict[tuple[str, str], str]:
        """Current stored values of the seeded rows."""
        self.db.expire_all()
        out = {}
        for loc in rotation.LOCATIONS:
            for ref, _tenant, token in rotation._values(self.db, loc):
                if (loc.name, ref) in self.expect or loc.kind == "file":
                    out[(loc.name, ref)] = token
        return out


@pytest.fixture
def seeded(db, factory, acme, globex, owner, keys):
    keys("k1", k1=K1)
    s = Seeded(db, factory, acme, globex, owner)
    keys("k2", k1=K1, k2=K2)
    return s


def _run_all(db, run_id, batch_size=2) -> EncryptionRotationRun:
    for _ in range(500):
        if not rotation.process_batch(db, batch_size=batch_size):
            break
    db.expire_all()
    return db.get(EncryptionRotationRun, uuid.UUID(str(run_id)))


def _start(client, owner, reason="Quarterly key rotation") -> dict:
    r = client.post(f"{API}/rotations", json={"reason": reason}, headers=auth_headers(owner))
    assert r.status_code == 201, r.text
    return r.json()


def test_rotation_moves_every_value_to_the_active_key(client, db, seeded, owner, caplog):
    caplog.set_level(logging.DEBUG)
    before = client.get(API, headers=auth_headers(owner)).json()
    assert before["active_key_id"] == "k2"
    by_key = {k["key_id"]: k for k in before["keys"]}
    assert by_key["k1"]["values"] >= 3 and by_key["legacy"]["values"] >= 4 and by_key["k2"]["status"] == "active"

    run = _start(client, owner)
    assert run["status"] == "running" and run["target_key_id"] == "k2"
    done = _run_all(db, run["id"])
    assert done.status == "completed", done.error
    assert done.failed == 0 and done.reencrypted >= len(seeded.expect) + 1

    values = seeded.values()
    for (loc, ref), plain in seeded.expect.items():
        token = values[(loc, ref)]
        assert secret_box.key_id_of(token) == "k2", loc
        assert secret_box.decrypt_strict(token) == plain, loc  # each row keeps its own value
    # The untouched rent entry and the rest of the JSON are preserved.
    db.refresh(seeded.decl)
    assert seeded.decl.rent[1] == {"from": "2026-10", "to": "2027-03", "monthly_rent": "20000"}
    assert seeded.decl.rent[0]["landlord_pan_last4"] == "111A"
    # The bank file is a new object under the new key; the old object is gone.
    db.refresh(seeded.file)
    assert seeded.file.storage_key != seeded.old_file_key
    assert get_storage().get(seeded.old_file_key) is None
    data = get_storage().get(seeded.file.storage_key)
    assert secret_box.key_id_of(data.decode()) == "k2" and secret_box.decrypt_strict(data.decode()) == seeded.file_plain
    assert seeded.file.sha256 == hashlib.sha256(data).hexdigest() and seeded.file.size_bytes == len(data)

    after = client.get(API, headers=auth_headers(owner)).json()
    by_key = {k["key_id"]: k for k in after["keys"]}
    assert by_key["k1"]["values"] == 0 and by_key["legacy"]["values"] == 0
    audit = db.scalars(select(AuditLog).where(AuditLog.action.like("encryption.rotation_%"))).all()
    assert {a.action for a in audit} >= {"encryption.rotation_started", "encryption.rotation_completed"}
    # No plaintext or key material reached the logs, the API or the audit trail.
    blob = caplog.text + str(after) + str(before) + " ".join(str(a.meta) for a in audit)
    for plain in seeded.expect.values():
        assert plain not in blob
    assert K1 not in blob and K2 not in blob


def test_a_second_run_re_encrypts_nothing(client, db, seeded, owner, monkeypatch):
    first_id = _start(client, owner)["id"]
    first = _run_all(db, first_id)
    calls = []
    real = secret_box.reencrypt
    monkeypatch.setattr(secret_box, "reencrypt", lambda t, k: (calls.append(1), real(t, k))[1])
    second_id = _start(client, owner, "Second pass to confirm")["id"]
    second = _run_all(db, second_id)
    assert second.status == "completed" and second.reencrypted == 0 and calls == []
    assert second.already_current == first.reencrypted + first.already_current


def test_an_interrupted_run_resumes_without_redoing_work(client, db, seeded, owner, monkeypatch):
    run_id = _start(client, owner)["id"]
    real = secret_box.reencrypt
    calls = {"n": 0}

    def crash_after_three(token, key_id):
        calls["n"] += 1
        if calls["n"] == 4:
            raise RuntimeError("worker killed")
        return real(token, key_id)

    monkeypatch.setattr(secret_box, "reencrypt", crash_after_three)
    with pytest.raises(RuntimeError):
        rotation.process_pending(db, time_budget=30, batch_size=1)
    db.expire_all()
    run = db.get(EncryptionRotationRun, uuid.UUID(run_id))
    assert run.status == "running" and run.reencrypted == 3 and run.cursor
    # Nothing half-written: every value is readable, under k1/legacy or k2.
    for (loc, ref), plain in seeded.expect.items():
        assert secret_box.decrypt_strict(seeded.values()[(loc, ref)]) == plain

    monkeypatch.setattr(secret_box, "reencrypt", real)
    done = _run_all(db, run_id, batch_size=1)
    assert done.id == run.id and done.status == "completed"
    assert done.reencrypted == len(seeded.expect) + 1  # each value exactly once, file included
    for (loc, ref), plain in seeded.expect.items():
        token = seeded.values()[(loc, ref)]
        assert secret_box.key_id_of(token) == "k2" and secret_box.decrypt_strict(token) == plain


def test_a_value_changed_meanwhile_is_never_overwritten(client, db, seeded, owner, monkeypatch):
    run_id = _start(client, owner)["id"]
    real = secret_box.reencrypt
    target = str(seeded.globex_prof.id)
    newer = secret_box.encrypt("GLOBX9999Z")

    def app_writes_first(token, key_id):
        out = real(token, key_id)
        if secret_box.decrypt(token) == "GLOBX5678B":
            db.execute(
                text("UPDATE employee_statutory_profiles SET pan_encrypted = :v WHERE id = :i"),
                {"v": newer, "i": target},
            )
        return out

    monkeypatch.setattr(secret_box, "reencrypt", app_writes_first)
    done = _run_all(db, run_id)
    assert done.conflicts == 1
    assert (
        secret_box.decrypt_strict(seeded.values()[("employee_statutory_profiles.pan_encrypted", target)])
        == "GLOBX9999Z"
    )


def test_values_that_cannot_be_decrypted_are_recorded_and_left_unchanged(client, db, seeded, owner, globex):
    good = secret_box.encrypt_with("SECRET-1", "k1")
    tampered = good[:-4] + ("AAAA" if not good.endswith("AAAA") else "BBBB")
    unknown = good.replace("ench1:k1:", "ench1:gone:")
    seeded.globex_prof.uan_encrypted = tampered
    seeded.globex_prof.esi_number_encrypted = unknown
    seeded.acme_prof.esi_number_encrypted = "not encrypted at all"
    db.flush()
    run_id = _start(client, owner)["id"]
    done = _run_all(db, run_id)
    assert done.status == "completed_with_failures" and done.failed == 3
    db.expire_all()
    assert db.get(EmployeeStatutoryProfile, seeded.globex_prof.id).uan_encrypted == tampered
    assert db.get(EmployeeStatutoryProfile, seeded.globex_prof.id).esi_number_encrypted == unknown
    failures = db.scalars(select(EncryptionRotationFailure).where(EncryptionRotationFailure.run_id == done.id)).all()
    assert {f.reason for f in failures} == {"tampered", "unknown_key", "malformed"}
    assert {f.tenant_id for f in failures if f.reason != "malformed"} == {globex.org.id}
    detail = client.get(f"{API}/rotations/{run_id}", headers=auth_headers(owner))
    assert detail.status_code == 200 and len(detail.json()["failures"]) == 3
    assert "SECRET-1" not in detail.text and tampered not in detail.text

    report = client.post(f"{API}/verify", headers=auth_headers(owner)).json()
    statutory = report["employee_statutory_profiles.esi_number_encrypted"]
    assert statutory.get("unknown_key") == 1 and statutory.get("malformed") == 1
    assert report["employee_statutory_profiles.uan_encrypted"].get("tampered") == 1


def test_only_one_run_at_a_time_and_cancel(client, db, seeded, owner):
    run_id = _start(client, owner)["id"]
    r = client.post(f"{API}/rotations", json={"reason": "A second one at once"}, headers=auth_headers(owner))
    assert r.status_code == 409 and r.json()["error"]["code"] == "rotation_running"
    c = client.post(f"{API}/rotations/{run_id}/cancel", headers=auth_headers(owner))
    assert c.status_code == 200 and c.json()["status"] == "cancelled"
    assert not rotation.process_batch(db)
    # Cancelled midway: everything still readable.
    for (loc, ref), plain in seeded.expect.items():
        assert secret_box.decrypt_strict(seeded.values()[(loc, ref)]) == plain


def test_the_run_stops_if_the_active_key_changes(client, db, seeded, owner, keys):
    _start(client, owner)
    keys("k1", k1=K1, k2=K2)
    assert not rotation.process_batch(db)
    db.expire_all()
    run = db.scalars(select(EncryptionRotationRun)).first()
    assert run.status == "failed" and "active key changed" in run.error


def test_rollback_moves_values_back_to_the_previous_key(client, db, seeded, owner, keys):
    first = _start(client, owner)
    _run_all(db, first["id"])
    # Still k2 active: refused with guidance.
    r = client.post(
        f"{API}/rotations/{first['id']}/rollback",
        json={"reason": "Roll back the rotation"},
        headers=auth_headers(owner),
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "rollback_needs_previous_key"
    keys("k1", k1=K1, k2=K2)  # the operator switched the active key back
    r = client.post(
        f"{API}/rotations/{first['id']}/rollback",
        json={"reason": "Roll back the rotation"},
        headers=auth_headers(owner),
    )
    assert r.status_code == 201 and r.json()["kind"] == "rollback" and r.json()["target_key_id"] == "k1"
    done = _run_all(db, r.json()["id"])
    assert done.status == "completed" and str(done.rollback_of) == first["id"]
    for (loc, ref), plain in seeded.expect.items():
        token = seeded.values()[(loc, ref)]
        assert secret_box.key_id_of(token) == "k1" and secret_box.decrypt_strict(token) == plain


def test_retirement_is_blocked_while_anything_depends_on_the_key(client, db, seeded, owner):
    h = auth_headers(owner)
    body = {"reason": "Old key no longer needed"}
    client.get(API, headers=h)  # registers the configured keys
    r = client.post(f"{API}/keys/k1/retire", json=body, headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "key_in_use"
    assert client.post(f"{API}/keys/k2/retire", json=body, headers=h).json()["error"]["code"] == "key_active"
    run = _start(client, owner)
    assert client.post(f"{API}/keys/k1/retire", json=body, headers=h).json()["error"]["code"] == "rotation_running"
    _run_all(db, run["id"])
    assert client.post(f"{API}/keys/k1/retire", json=body, headers=h).status_code == 204
    assert client.post(f"{API}/keys/legacy/retire", json=body, headers=h).status_code == 204
    db.expire_all()
    assert db.get(EncryptionKey, "k1").status == "retired"
    assert client.post(f"{API}/keys/k1/retire", json=body, headers=h).json()["error"]["code"] == "key_retired"
    assert db.scalar(select(AuditLog).where(AuditLog.action == "encryption.key_retired", AuditLog.resource_id == "k1"))
    assert run["id"]
    # The retired key's material is untouched: still configured until the operator removes it.
    assert "k1" in secret_box.configured_key_ids()


def test_a_retired_key_cannot_become_active_again(client, db, seeded, owner, keys):
    run_id = _start(client, owner)["id"]
    _run_all(db, run_id)
    assert (
        client.post(
            f"{API}/keys/k1/retire", json={"reason": "Old key no longer needed"}, headers=auth_headers(owner)
        ).status_code
        == 204
    )
    keys("k1", k1=K1, k2=K2)
    over = client.get(API, headers=auth_headers(owner)).json()
    assert any("retired" in p for p in over["problems"])
    r = client.post(f"{API}/rotations", json={"reason": "Using a retired key"}, headers=auth_headers(owner))
    assert r.status_code == 409 and r.json()["error"]["code"] == "encryption_key_problem"


def test_changed_key_material_for_a_known_id_stops_rotation(client, db, seeded, owner, keys):
    client.get(API, headers=auth_headers(owner))  # registers k1's fingerprint
    keys("k2", k1=K1_OTHER, k2=K2)
    over = client.get(API, headers=auth_headers(owner)).json()
    assert any("different key material" in p for p in over["problems"])
    r = client.post(f"{API}/rotations", json={"reason": "Rotate with wrong k1"}, headers=auth_headers(owner))
    assert r.status_code == 409
    # The registry keeps the original fingerprint (the old key is never "overwritten").
    db.expire_all()
    assert db.get(EncryptionKey, "k1").fingerprint != secret_box.fingerprint("k1")  # k1 is K1_OTHER now
    keys("k2", k1=K1, k2=K2)
    assert db.get(EncryptionKey, "k1").fingerprint == secret_box.fingerprint("k1")


# --- access -------------------------------------------------------------------------------------


def test_changes_need_step_up_and_the_security_permission(client, db, seeded, owner, acme):
    stale_token, _ = create_access_token(
        user_id=owner.id,
        membership_id=owner.membership.id,
        tenant_id=None,
        mfa_at=datetime.now(UTC) - timedelta(minutes=30),
        session_id=owner.test_session_id,
    )
    stale = {"Authorization": f"Bearer {stale_token}", **PLATFORM_HOST}
    assert client.get(API, headers=stale).status_code == 200  # reading is fine
    for path, body in (
        ("/rotations", {"reason": "Quarterly key rotation"}),
        ("/keys/k1/retire", {"reason": "Old key no longer needed"}),
    ):
        r = client.post(f"{API}{path}", json=body, headers=stale)
        assert r.status_code == 403 and r.json()["error"]["code"] == "mfa_step_up_required"
    short = client.post(f"{API}/rotations", json={"reason": "short"}, headers=auth_headers(owner))
    assert short.status_code == 422
    # Company administrators never reach these endpoints, on either host.
    admin = acme.users[RoleCode.COMPANY_ADMIN]
    for host in (acme.host, PLATFORM_HOST):
        assert client.get(API, headers=auth_headers(admin, host=host)).status_code in (401, 404)
    assert not db.scalars(select(EncryptionRotationRun)).all()


def test_usage_counts_every_company_even_from_platform_scope(db, seeded):
    """Regression: platform requests run with platform row-level security, which hides company rows.
    The counts behind key retirement must still see them (system scope inside ``usage``)."""
    from app.db import rls

    previous = rls.scope_of(db)
    rls.set_platform(db)
    try:
        hidden = db.scalar(text("SELECT count(*) FROM employee_statutory_profiles"))
        counts = rotation.usage(db)["employee_statutory_profiles.pan_encrypted"]
        assert rls.scope_of(db)[0] == "platform"  # the caller's scope is restored
    finally:
        rls.restore(db, previous)
    assert hidden == 0
    assert counts.get("k1", 0) + counts.get("legacy", 0) >= 2
