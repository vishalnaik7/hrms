"""Phase 20, batch 1: encryption key rotation.

Every place that stores a value from ``app.core.secrets`` is listed in ``LOCATIONS`` (a test checks
that every ``*_encrypted`` column of the models is listed). A rotation run re-encrypts the values
that are not yet under the target key (the active key), batch by batch:

* each value is decrypted, encrypted under the target key and verified by decrypting the result;
* the row is updated only if it still holds the value that was read (compare-and-swap), so a value
  the application changed meanwhile is never overwritten (it was written under the active key);
* a value that cannot be decrypted is left unchanged and recorded as a failure (location and row
  id only, never the value);
* the cursor (last row id per location) and the totals are committed with every batch, so an
  interrupted run resumes where it stopped; values already under the target are skipped, so nothing
  is re-encrypted twice;
* the run row is locked per batch (``FOR UPDATE SKIP LOCKED``), so parallel workers never process
  the same run at the same time.

Keys are never deleted here. A key is retired only when no stored value uses it, it is not the
active key and no run is open; the operator then removes it from the configuration. Rollback: set
``SECRETS_ACTIVE_KEY_ID`` back to the previous key (still configured, because it cannot be retired
while values use it) and start a rollback run, which moves values back the same way.

Tenant isolation: the worker reads every company's rows in system scope; each row is updated only
by its own primary key with its own value, and nothing is copied between rows or companies.
"""

import hashlib
import json
import logging
import re
import time
import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.core import secrets as secret_box
from app.core.context import PlatformContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.db import rls
from app.integrations.storage import get_storage, new_key
from app.models import EncryptionKey, EncryptionRotationFailure, EncryptionRotationRun
from app.services import audit_service

log = logging.getLogger(__name__)

BATCH_SIZE = 200
REASON_MIN = 10
UNRECOGNISED = "(unrecognised)"
MISSING = "(missing)"
_IDENT = re.compile(r"[a-z_][a-z0-9_]*")


@dataclass(frozen=True)
class Location:
    table: str
    column: str
    kind: str = "column"  # "column" | "rent" (tax_declarations.rent JSONB) | "file" (stored objects)
    tenant: bool = True
    purpose: str | None = None  # stored files: the purpose whose objects are encrypted

    @property
    def name(self) -> str:
        if self.kind == "rent":
            return "tax_declarations.rent.landlord_pan_encrypted"
        if self.kind == "file":
            return f"stored_files.{self.purpose}"
        return f"{self.table}.{self.column}"

    def __post_init__(self) -> None:
        assert _IDENT.fullmatch(self.table) and _IDENT.fullmatch(self.column), self


LOCATIONS: tuple[Location, ...] = (
    Location("ats_connections", "secret_encrypted"),
    Location("bank_accounts", "account_number_encrypted"),
    Location("biometric_devices", "secret_encrypted"),
    Location("employee_statutory_profiles", "pan_encrypted"),
    Location("employee_statutory_profiles", "uan_encrypted"),
    Location("employee_statutory_profiles", "esi_number_encrypted"),
    Location("esignature_configs", "api_key_encrypted"),
    Location("esignature_configs", "webhook_secret_encrypted"),
    Location("integration_connections", "secret_encrypted"),
    Location("job_board_channels", "secret_encrypted"),
    Location("platform_memberships", "mfa_secret_encrypted", tenant=False),
    Location("platform_memberships", "mfa_pending_secret_encrypted", tenant=False),
    Location("sso_configs", "client_secret_encrypted"),
    Location("users", "mfa_secret_encrypted", tenant=False),
    Location("users", "mfa_pending_secret_encrypted", tenant=False),
    Location("workflows", "webhook_secret_encrypted"),
    Location("tax_declarations", "rent", kind="rent"),
    Location("stored_files", "storage_key", kind="file", purpose="bank_salary_file"),
)
BY_NAME = {loc.name: loc for loc in LOCATIONS}


def _now() -> datetime:
    return datetime.now(UTC)


def _require(ctx: PlatformContext) -> None:
    if not ctx.has(Perm.PLATFORM_SECURITY_MANAGE):
        raise PermissionDeniedError("You do not have permission to perform this action")


def _reason(reason: str) -> str:
    reason = (reason or "").strip()
    if len(reason) < REASON_MIN:
        raise ValidationFailedError(f"Give a reason of at least {REASON_MIN} characters", details=[{"field": "reason"}])
    return reason


def _audit(db: Session, action: str, resource_type: str, resource_id: Any, ctx: PlatformContext | None, **meta) -> None:
    audit_service.record(
        db,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        tenant_id=None,
        actor_user_id=ctx.user_id if ctx else None,
        ip_address=ctx.ip_address if ctx else None,
        metadata=meta or None,
    )


# --- key registry -------------------------------------------------------------------------------


def sync_registry(db: Session) -> list[str]:
    """Record the configured key ids (fingerprints only) and their roles. Returns problems that
    must stop any rotation: a key id whose material changed, or a retired key made active."""
    problems: list[str] = []
    active = secret_box.active_key_id()
    now = _now()
    for key_id in secret_box.configured_key_ids():
        fp = secret_box.fingerprint(key_id)
        row = db.get(EncryptionKey, key_id)
        wanted = "active" if key_id == active else "decrypt_only"
        if row is None:
            db.add(
                EncryptionKey(
                    key_id=key_id,
                    fingerprint=fp,
                    algorithm=secret_box.algorithm_of(key_id),
                    status=wanted,
                    activated_at=now if wanted == "active" else None,
                )
            )
            continue
        if row.fingerprint != fp:
            problems.append(
                f"Key {key_id!r} is configured with different key material than when it was first used. "
                "Restore the original key; values encrypted under it cannot be read otherwise."
            )
            continue
        if row.status == "retired":
            if key_id == active:
                problems.append(f"Key {key_id!r} was retired and must not be the active key.")
            continue
        if row.status != wanted:
            row.status = wanted
            if wanted == "active":
                row.activated_at = now
    db.flush()
    return problems


def _ensure_registry(db: Session) -> None:
    problems = sync_registry(db)
    if problems:
        db.commit()
        raise ConflictError(" ".join(problems), code="encryption_key_problem")


# --- usage and integrity ------------------------------------------------------------------------

_KEY_OF_SQL = (
    "CASE WHEN {v} LIKE 'gAAAAA%' THEN 'legacy' "
    "WHEN {v} LIKE 'ench1:%:%' THEN split_part({v}, ':', 2) "
    f"ELSE '{UNRECOGNISED}' END"
)


def _file_rows(db: Session, loc: Location, after: str | None = None, limit: int | None = None) -> list[Any]:
    sql = "SELECT id, storage_key, tenant_id FROM stored_files WHERE purpose = :p"
    if after:
        sql += " AND id > :after"
    sql += " ORDER BY id"
    if limit:
        sql += " LIMIT :n"
    return list(db.execute(text(sql), {"p": loc.purpose, "after": after, "n": limit}).all())


def _file_token(storage_key: str) -> str | None:
    data = get_storage().get(storage_key)
    if data is None:
        return None
    try:
        return data.decode("ascii")
    except UnicodeDecodeError:
        return ""


def usage(db: Session) -> dict[str, dict[str, int]]:
    """How many stored values each key protects, per location (from the envelopes; nothing is
    decrypted). Always counts every company's rows (system scope), whatever the caller's scope:
    a platform-scope count would miss company rows and could let a key in use be retired."""
    with rls.elevated(db, "encryption: count stored values by key"):
        return _usage(db)


def _usage(db: Session) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for loc in LOCATIONS:
        counts: dict[str, int] = defaultdict(int)
        if loc.kind == "column":
            expr = _KEY_OF_SQL.format(v=loc.column)
            rows = db.execute(
                text(f"SELECT {expr} AS k, count(*) FROM {loc.table} WHERE {loc.column} IS NOT NULL GROUP BY 1")  # noqa: S608
            ).all()
            for k, n in rows:
                counts[k] += n
        elif loc.kind == "rent":
            expr = _KEY_OF_SQL.format(v="(e->>'landlord_pan_encrypted')")
            rows = db.execute(
                text(
                    f"SELECT {expr} AS k, count(*) FROM tax_declarations d, "  # noqa: S608
                    "jsonb_array_elements(CASE WHEN jsonb_typeof(d.rent) = 'array' THEN d.rent ELSE '[]' END) e "
                    "WHERE coalesce(e->>'landlord_pan_encrypted', '') <> '' GROUP BY 1"
                )
            ).all()
            for k, n in rows:
                counts[k] += n
        else:
            for row in _file_rows(db, loc):
                token = _file_token(row.storage_key)
                counts[MISSING if token is None else (secret_box.key_id_of(token) or UNRECOGNISED)] += 1
        out[loc.name] = dict(counts)
    return out


def _values(db: Session, loc: Location) -> list[tuple[str, uuid.UUID | None, str | None]]:
    """(row ref, tenant, value) of every stored value of a location (for verification)."""
    if loc.kind == "column":
        tenant = "tenant_id" if loc.tenant else "NULL"
        rows = db.execute(
            text(f"SELECT id, {tenant}, {loc.column} FROM {loc.table} WHERE {loc.column} IS NOT NULL")  # noqa: S608
        ).all()
        return [(str(r[0]), r[1], r[2]) for r in rows]
    if loc.kind == "rent":
        rows = db.execute(
            text("SELECT id, tenant_id, rent FROM tax_declarations WHERE jsonb_typeof(rent) = 'array'")
        ).all()
        out = []
        for rid, tid, rent in rows:
            for n, entry in enumerate(rent or []):
                if isinstance(entry, dict) and entry.get("landlord_pan_encrypted"):
                    out.append((f"{rid}#{n}", tid, entry["landlord_pan_encrypted"]))
        return out
    return [(str(r.id), r.tenant_id, _file_token(r.storage_key)) for r in _file_rows(db, loc)]


def verify(db: Session, ctx: PlatformContext | None = None) -> dict[str, dict[str, int]]:
    """Integrity check: decrypt (in memory, discarded) every stored value. Counts per location of
    ``ok`` and of each failure reason; never values."""
    if ctx is not None:
        _require(ctx)
    report: dict[str, dict[str, int]] = {}
    with rls.elevated(db, "encryption: integrity check of stored values"):
        rows = {loc.name: _values(db, loc) for loc in LOCATIONS}
    for loc in LOCATIONS:
        counts: dict[str, int] = defaultdict(int)
        for _ref, _tenant, token in rows[loc.name]:
            if token is None:
                counts["missing"] += 1
                continue
            try:
                secret_box.decrypt_strict(token)
                counts["ok"] += 1
            except secret_box.CipherError as e:
                counts[e.reason] += 1
        report[loc.name] = dict(counts)
    if ctx is not None:
        bad = sum(n for c in report.values() for k, n in c.items() if k != "ok")
        _audit(db, "encryption.integrity_checked", "encryption", None, ctx, problems=bad)
        db.commit()
    return report


# --- runs ---------------------------------------------------------------------------------------


def _open_run(db: Session) -> EncryptionRotationRun | None:
    return db.scalar(select(EncryptionRotationRun).where(EncryptionRotationRun.status == "running"))


def start(
    db: Session, ctx: PlatformContext, reason: str, *, kind: str = "rotate", rollback_of: uuid.UUID | None = None
) -> EncryptionRotationRun:
    """Open a run that moves every stored value to the active key (processed by the worker)."""
    _require(ctx)
    reason = _reason(reason)
    _ensure_registry(db)
    if _open_run(db) is not None:
        raise ConflictError("A rotation is already running", code="rotation_running")
    target = secret_box.active_key_id()
    run = EncryptionRotationRun(
        kind=kind,
        target_key_id=target,
        status="running",
        rollback_of=rollback_of,
        reason=reason,
        requested_by=ctx.user_id,
        cursor={},
        current_location=LOCATIONS[0].name,
    )
    db.add(run)
    db.flush()
    _audit(
        db,
        "encryption.rotation_started",
        "encryption_rotation",
        run.id,
        ctx,
        target_key_id=target,
        kind=kind,
        reason=reason,
        rollback_of=str(rollback_of) if rollback_of else None,
    )
    db.commit()
    return run


def rollback(db: Session, ctx: PlatformContext, run_id: uuid.UUID, reason: str) -> EncryptionRotationRun:
    """Move values back after a rotation: the operator has set the previous key active again."""
    _require(ctx)
    run = db.get(EncryptionRotationRun, run_id)
    if run is None:
        raise NotFoundError("Rotation not found")
    if run.status == "running":
        raise ConflictError("Cancel the rotation before rolling it back", code="rotation_running")
    if secret_box.active_key_id() == run.target_key_id:
        raise ConflictError(
            f"The active key is still {run.target_key_id!r}. Set SECRETS_ACTIVE_KEY_ID back to the previous key "
            "(it is still configured) and restart the application, then roll back.",
            code="rollback_needs_previous_key",
        )
    return start(db, ctx, reason, kind="rollback", rollback_of=run.id)


def cancel(db: Session, ctx: PlatformContext, run_id: uuid.UUID) -> EncryptionRotationRun:
    """Stop a run after its current batch. Every value stays readable (each carries its key id)."""
    _require(ctx)
    run = db.scalar(select(EncryptionRotationRun).where(EncryptionRotationRun.id == run_id).with_for_update())
    if run is None:
        raise NotFoundError("Rotation not found")
    if run.status != "running":
        raise ConflictError("This rotation is not running", code="rotation_not_running")
    run.status, run.finished_at = "cancelled", _now()
    _audit(db, "encryption.rotation_cancelled", "encryption_rotation", run.id, ctx, reencrypted=run.reencrypted)
    db.commit()
    return run


def _fail_run(db: Session, run: EncryptionRotationRun, message: str) -> None:
    run.status, run.error, run.finished_at = "failed", message[:300], _now()
    _audit(db, "encryption.rotation_failed", "encryption_rotation", run.id, None, error=run.error)
    db.commit()
    log.error("encryption rotation stopped", extra={"run_id": str(run.id), "error": run.error})


def _record_failure(
    db: Session,
    run: EncryptionRotationRun,
    loc: Location,
    ref: str,
    tenant: uuid.UUID | None,
    key_id: str | None,
    reason: str,
) -> None:
    exists = db.scalar(
        select(EncryptionRotationFailure.id).where(
            EncryptionRotationFailure.run_id == run.id,
            EncryptionRotationFailure.location == loc.name,
            EncryptionRotationFailure.row_ref == ref,
        )
    )
    if exists is None:
        db.add(
            EncryptionRotationFailure(
                run_id=run.id, location=loc.name, row_ref=ref, tenant_id=tenant, key_id=key_id, reason=reason
            )
        )
        run.failed += 1


def _batch_column(db: Session, run: EncryptionRotationRun, loc: Location, after: str | None, size: int) -> str | None:
    tenant = "tenant_id" if loc.tenant else "NULL"
    sql = f"SELECT id, {tenant} AS t, {loc.column} AS v FROM {loc.table} WHERE {loc.column} IS NOT NULL"  # noqa: S608
    if after:
        sql += " AND id > :after"
    rows = db.execute(text(sql + " ORDER BY id LIMIT :n"), {"after": after, "n": size}).all()
    for rid, tid, value in rows:
        run.scanned += 1
        key_id = secret_box.key_id_of(value)
        if key_id == run.target_key_id:
            run.already_current += 1
            continue
        try:
            new = secret_box.reencrypt(value, run.target_key_id)
        except secret_box.CipherError as e:
            _record_failure(db, run, loc, str(rid), tid, key_id, e.reason)
            continue
        changed = db.execute(
            text(f"UPDATE {loc.table} SET {loc.column} = :new WHERE id = :id AND {loc.column} = :old"),  # noqa: S608
            {"new": new, "id": rid, "old": value},
        ).rowcount  # type: ignore[attr-defined]
        if changed == 1:
            run.reencrypted += 1
        else:
            run.conflicts += 1  # changed meanwhile: the application wrote it under the active key
    return str(rows[-1][0]) if len(rows) == size else None


def _batch_rent(db: Session, run: EncryptionRotationRun, loc: Location, after: str | None, size: int) -> str | None:
    sql = (
        "SELECT id, tenant_id, rent FROM tax_declarations WHERE jsonb_typeof(rent) = 'array' "
        "AND rent::text LIKE '%landlord_pan_encrypted%'"
    )
    if after:
        sql += " AND id > :after"
    rows = db.execute(text(sql + " ORDER BY id LIMIT :n"), {"after": after, "n": size}).all()
    for rid, tid, rent in rows:
        new_rent, moved = [], 0
        for n, entry in enumerate(rent):
            value = entry.get("landlord_pan_encrypted") if isinstance(entry, dict) else None
            if not value:
                new_rent.append(entry)
                continue
            run.scanned += 1
            key_id = secret_box.key_id_of(value)
            if key_id == run.target_key_id:
                run.already_current += 1
                new_rent.append(entry)
                continue
            try:
                new_rent.append({**entry, "landlord_pan_encrypted": secret_box.reencrypt(value, run.target_key_id)})
                moved += 1
            except secret_box.CipherError as e:
                _record_failure(db, run, loc, f"{rid}#{n}", tid, key_id, e.reason)
                new_rent.append(entry)
        if not moved:
            continue
        changed = db.execute(
            text(
                "UPDATE tax_declarations SET rent = CAST(:new AS jsonb) WHERE id = :id AND rent = CAST(:old AS jsonb)"
            ),
            {"new": _json(new_rent), "old": _json(rent), "id": rid},
        ).rowcount  # type: ignore[attr-defined]
        if changed == 1:
            run.reencrypted += moved
        else:
            run.conflicts += moved
    return str(rows[-1][0]) if len(rows) == size else None


def _json(value: Any) -> str:
    return json.dumps(value)


def _batch_file(
    db: Session, run: EncryptionRotationRun, loc: Location, after: str | None, size: int, cleanup: list[str]
) -> str | None:
    storage = get_storage()
    rows = _file_rows(db, loc, after, size)
    for row in rows:
        run.scanned += 1
        token = _file_token(row.storage_key)
        if token is None:
            _record_failure(db, run, loc, str(row.id), row.tenant_id, None, "missing")
            continue
        key_id = secret_box.key_id_of(token)
        if key_id == run.target_key_id:
            run.already_current += 1
            continue
        try:
            sealed = secret_box.reencrypt(token, run.target_key_id).encode("ascii")
        except secret_box.CipherError as e:
            _record_failure(db, run, loc, str(row.id), row.tenant_id, key_id, e.reason)
            continue
        # A new object: the old one is deleted only after the row points to the new one and the
        # batch is committed, so a crash at any point leaves a readable file.
        fresh = new_key(row.tenant_id, loc.purpose or "file", "enc")
        storage.put(fresh, sealed, "application/octet-stream")
        changed = db.execute(
            text(
                "UPDATE stored_files SET storage_key = :new, size_bytes = :size, sha256 = :sha "
                "WHERE id = :id AND storage_key = :old"
            ),
            {
                "new": fresh,
                "size": len(sealed),
                "sha": hashlib.sha256(sealed).hexdigest(),
                "id": row.id,
                "old": row.storage_key,
            },
        ).rowcount  # type: ignore[attr-defined]
        if changed == 1:
            run.reencrypted += 1
            cleanup.append(row.storage_key)
        else:
            run.conflicts += 1
            storage.delete(fresh)
    return str(rows[-1].id) if len(rows) == size else None


def process_batch(db: Session, *, batch_size: int = BATCH_SIZE) -> bool:
    """Process one batch of the open run. Returns True if there is more to do."""
    run = db.scalar(
        select(EncryptionRotationRun).where(EncryptionRotationRun.status == "running").with_for_update(skip_locked=True)
    )
    if run is None:
        return False
    if run.target_key_id != secret_box.active_key_id():
        _fail_run(db, run, "The active key changed while the rotation was running. Start a new rotation.")
        return False
    if run.target_key_id not in secret_box.configured_key_ids():
        _fail_run(db, run, "The target key is no longer configured.")
        return False
    problems = sync_registry(db)
    if problems:
        _fail_run(db, run, problems[0])
        return False

    names = [loc.name for loc in LOCATIONS]
    current = run.current_location if run.current_location in BY_NAME else names[0]
    loc = BY_NAME[current]
    after = (run.cursor or {}).get(current)
    cleanup: list[str] = []
    if loc.kind == "column":
        nxt = _batch_column(db, run, loc, after, batch_size)
    elif loc.kind == "rent":
        nxt = _batch_rent(db, run, loc, after, batch_size)
    else:
        nxt = _batch_file(db, run, loc, after, batch_size, cleanup)

    cursor = dict(run.cursor or {})
    if nxt is not None:
        cursor[current] = nxt
    else:
        cursor[current] = "done"
        index = names.index(current)
        if index + 1 < len(names):
            run.current_location = names[index + 1]
        else:
            run.current_location = None
            run.status = "completed_with_failures" if run.failed else "completed"
            run.finished_at = _now()
            _audit(
                db,
                "encryption.rotation_completed",
                "encryption_rotation",
                run.id,
                None,
                target_key_id=run.target_key_id,
                reencrypted=run.reencrypted,
                already_current=run.already_current,
                conflicts=run.conflicts,
                failed=run.failed,
            )
    run.cursor = cursor
    run.heartbeat_at = _now()
    db.commit()
    storage = get_storage()
    for key in cleanup:
        try:
            storage.delete(key)
        except Exception:  # noqa: BLE001 - an orphaned object is harmless; the row points to the new one
            log.warning("old encrypted object could not be deleted", extra={"run_id": str(run.id)})
    return run.status == "running"


def process_pending(db: Session, *, time_budget: float = 10.0, batch_size: int = BATCH_SIZE) -> int:
    """Worker entry point: batches of the open run for up to ``time_budget`` seconds."""
    deadline = time.monotonic() + time_budget
    batches = 0
    while time.monotonic() < deadline:
        if _open_run(db) is None:
            break
        try:
            more = process_batch(db, batch_size=batch_size)
        except Exception:
            db.rollback()
            raise
        batches += 1
        if not more:
            break
    return batches


# --- retirement and overview ----------------------------------------------------------------------


def retire(db: Session, ctx: PlatformContext, key_id: str, reason: str) -> EncryptionKey:
    """Mark a key retired: only when nothing depends on it. The key material is never touched
    here; afterwards the operator removes it from the configuration."""
    _require(ctx)
    reason = _reason(reason)
    _ensure_registry(db)
    row = db.get(EncryptionKey, key_id)
    if row is None:
        raise NotFoundError("Key not found")
    if row.status == "retired":
        raise ConflictError("This key is already retired", code="key_retired")
    if key_id == secret_box.active_key_id():
        raise ConflictError("The active key cannot be retired", code="key_active")
    if _open_run(db) is not None:
        raise ConflictError("Wait for the running rotation to finish", code="rotation_running")
    in_use = {name: c[key_id] for name, c in usage(db).items() if c.get(key_id)}
    if in_use:
        raise ConflictError(
            f"{sum(in_use.values())} stored value(s) still use this key. Run a rotation first.",
            code="key_in_use",
            details=[{"field": name, "message": str(n)} for name, n in in_use.items()],
        )
    row.status, row.retired_at, row.retired_by = "retired", _now(), ctx.user_id
    _audit(db, "encryption.key_retired", "encryption_key", key_id, ctx, reason=reason)
    db.commit()
    return row


def run_out(run: EncryptionRotationRun) -> dict[str, Any]:
    return {
        "id": run.id,
        "kind": run.kind,
        "target_key_id": run.target_key_id,
        "status": run.status,
        "rollback_of": run.rollback_of,
        "reason": run.reason,
        "current_location": run.current_location,
        "locations_done": sum(1 for v in (run.cursor or {}).values() if v == "done"),
        "locations_total": len(LOCATIONS),
        "scanned": run.scanned,
        "reencrypted": run.reencrypted,
        "already_current": run.already_current,
        "conflicts": run.conflicts,
        "failed": run.failed,
        "error": run.error,
        "created_at": run.created_at,
        "heartbeat_at": run.heartbeat_at,
        "finished_at": run.finished_at,
    }


def overview(db: Session, ctx: PlatformContext) -> dict[str, Any]:
    _require(ctx)
    problems = sync_registry(db)
    db.commit()
    counts = usage(db)
    configured = set(secret_box.configured_key_ids())
    per_key: dict[str, int] = defaultdict(int)
    for c in counts.values():
        for k, n in c.items():
            per_key[k] += n
    keys = db.scalars(select(EncryptionKey).order_by(EncryptionKey.first_seen_at, EncryptionKey.key_id)).all()
    runs = db.scalars(select(EncryptionRotationRun).order_by(EncryptionRotationRun.created_at.desc()).limit(10)).all()
    return {
        "active_key_id": secret_box.active_key_id(),
        "provider": "env",
        "problems": problems,
        "keys": [
            {
                "key_id": k.key_id,
                "fingerprint": k.fingerprint[:12],
                "algorithm": k.algorithm,
                "status": k.status,
                "configured": k.key_id in configured,
                "values": per_key.get(k.key_id, 0),
                "first_seen_at": k.first_seen_at,
                "activated_at": k.activated_at,
                "retired_at": k.retired_at,
            }
            for k in keys
        ],
        "unrecognised_values": per_key.get(UNRECOGNISED, 0),
        "missing_files": per_key.get(MISSING, 0),
        "locations": [{"location": name, "by_key": c} for name, c in counts.items()],
        "runs": [run_out(r) for r in runs],
    }


def run_detail(db: Session, ctx: PlatformContext, run_id: uuid.UUID) -> dict[str, Any]:
    _require(ctx)
    run = db.get(EncryptionRotationRun, run_id)
    if run is None:
        raise NotFoundError("Rotation not found")
    # Failures carry the company of each row (RLS, migration 0047): the platform security
    # administrator sees them all, as row ids and reasons only (never values).
    with rls.elevated(db, "encryption: rotation failures of a run"):
        failures = db.scalars(
            select(EncryptionRotationFailure)
            .where(EncryptionRotationFailure.run_id == run_id)
            .order_by(EncryptionRotationFailure.id)
            .limit(200)
        ).all()
    return {
        **run_out(run),
        "failures": [
            {
                "location": f.location,
                "row_ref": f.row_ref,
                "tenant_id": f.tenant_id,
                "key_id": f.key_id,
                "reason": f.reason,
                "created_at": f.created_at,
            }
            for f in failures
        ],
    }


__all__ = [
    "LOCATIONS",
    "Location",
    "cancel",
    "overview",
    "process_batch",
    "process_pending",
    "retire",
    "rollback",
    "run_detail",
    "start",
    "sync_registry",
    "usage",
    "verify",
]
