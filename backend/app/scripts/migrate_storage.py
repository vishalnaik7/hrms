"""Copy files from local disk to the configured object storage (Phase 9).

    python -m app.scripts.migrate_storage                 # copy + verify everything not yet verified
    python -m app.scripts.migrate_storage --limit 500     # in batches
    python -m app.scripts.migrate_storage --delete-verified-sources --older-than-days 7

For each ``stored_files`` row (in key order): read the local file, check it against the recorded
SHA-256 (a mismatch is recorded as ``failed`` and never uploaded), upload it, read the object back
and compare SHA-256 again, then mark the file ``verified``. Every outcome is recorded in
``storage_migrations``; re-running retries ``pending``/``failed`` rows and skips verified ones, so
the tool is safe to interrupt and repeat. Database references do not change: keys are identical
in both stores, and the API reads not-yet-migrated files from local disk meanwhile
(``STORAGE_LOCAL_FALLBACK``).

Local originals are kept. ``--delete-verified-sources`` removes them only for files verified at
least ``--older-than-days`` ago (default 7, the rollback window), and only after checking the
object once more. Rollback before deletion: switch STORAGE_BACKEND back to ``local``.
"""

import argparse
import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.db import rls
from app.integrations.storage import LocalStorage, Storage, build_s3
from app.models import StorageMigration, StoredFile


@dataclass
class Report:
    verified: int = 0
    already_verified: int = 0
    failed: int = 0
    missing_source: int = 0
    sources_deleted: int = 0


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _mark(db: Session, f: StoredFile, status: str, error: str | None = None) -> None:
    now = datetime.now(UTC)
    values = {
        "stored_file_id": f.id,
        "tenant_id": f.tenant_id,
        "status": status,
        "attempts": 1,
        "last_error": error,
        "verified_at": now if status == "verified" else None,
    }
    db.execute(
        pg_insert(StorageMigration)
        .values(**values)
        .on_conflict_do_update(
            index_elements=["stored_file_id"],
            set_={
                "status": status,
                "attempts": StorageMigration.attempts + 1,
                "last_error": error,
                "verified_at": values["verified_at"],
                "updated_at": now,
            },
        )
    )


def migrate(db: Session, source: Storage, target: Storage, *, limit: int | None = None) -> Report:
    report = Report()
    done = set(
        db.scalars(
            select(StorageMigration.stored_file_id).where(StorageMigration.status.in_(("verified", "source_deleted")))
        )
    )
    stmt = select(StoredFile).order_by(StoredFile.storage_key)
    processed = 0
    for f in db.scalars(stmt).all():
        if f.id in done:
            report.already_verified += 1
            continue
        if limit is not None and processed >= limit:
            break
        processed += 1
        data = source.get(f.storage_key)
        if data is None:
            # Maybe already in the target (written there directly): verify and record it.
            existing = target.get(f.storage_key)
            if existing is not None and _sha256(existing) == f.sha256:
                _mark(db, f, "verified")
                report.verified += 1
            else:
                _mark(db, f, "failed", "source file missing")
                report.missing_source += 1
            db.commit()
            continue
        if _sha256(data) != f.sha256:
            _mark(db, f, "failed", "local file does not match the recorded checksum; not uploaded")
            report.failed += 1
            db.commit()
            continue
        try:
            target.put(f.storage_key, data, f.content_type)
            copied = target.get(f.storage_key)
        except Exception as exc:  # noqa: BLE001 - recorded and retried on the next run
            _mark(db, f, "failed", f"upload failed ({type(exc).__name__})")
            report.failed += 1
            db.commit()
            continue
        if copied is None or _sha256(copied) != f.sha256:
            _mark(db, f, "failed", "uploaded object did not verify")
            report.failed += 1
        else:
            _mark(db, f, "verified")
            report.verified += 1
        db.commit()
    return report


def delete_verified_sources(db: Session, source: LocalStorage, target: Storage, *, older_than_days: int) -> int:
    cutoff = datetime.now(UTC) - timedelta(days=older_than_days)
    rows = db.execute(
        select(StorageMigration, StoredFile)
        .join(StoredFile, StoredFile.id == StorageMigration.stored_file_id)
        .where(StorageMigration.status == "verified", StorageMigration.verified_at <= cutoff)
    ).all()
    deleted = 0
    for m, f in rows:
        copied = target.get(f.storage_key)
        if copied is None or _sha256(copied) != f.sha256:
            m.status, m.last_error = "failed", "object no longer verifies; source kept"
            db.commit()
            continue
        source.delete(f.storage_key)
        m.status, m.source_deleted_at = "source_deleted", datetime.now(UTC)
        db.commit()
        deleted += 1
    return deleted


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--delete-verified-sources", action="store_true")
    parser.add_argument("--older-than-days", type=int, default=7)
    args = parser.parse_args()
    settings = get_settings()
    source = LocalStorage(settings.storage_local_root)
    target = build_s3()
    with rls.system_session("storage migration") as db:
        report = migrate(db, source, target, limit=args.limit)
        if args.delete_verified_sources:
            report.sources_deleted = delete_verified_sources(db, source, target, older_than_days=args.older_than_days)
    print(json.dumps(asdict(report)))


if __name__ == "__main__":
    main()
