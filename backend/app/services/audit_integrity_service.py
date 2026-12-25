"""Tamper evidence and retention for the audit trail (Phase 15).

Sealing (worker): for each scope (a company, or ``platform`` for rows without a company) the rows
written since the last seal and older than ``SEAL_DELAY`` are hashed in id order. The seal stores
the range, the row count, the hash of the rows and a chained digest over the previous seal's
digest. ``SEAL_DELAY`` keeps transactions that were still open out of a sealed range.

Verification re-reads every sealed range and recomputes both hashes. A row changed, removed or
added inside a sealed range, or a seal changed, breaks the chain. Ranges removed under the
retention setting are recognised from the purge records and skipped (their stored digests still
anchor the chain).

The application role cannot update or delete audit rows, seals or purge records (migration 0036).
Retention removes whole sealed ranges only, through the ``audit_purge`` database function, which
refuses anything newer than the retention period (and any period under 365 days).

This detects changes made with database-owner rights; it does not prevent them. Anchoring digests
outside the database (for example, exporting them to write-once storage) is an operator choice.
"""

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.db import rls
from app.models import AuditLog, AuditPurge, AuditSeal, CompanySetting, Tenant
from app.models.operations import PLATFORM_SCOPE
from app.services import audit_service

SEAL_DELAY = timedelta(hours=1)
SEAL_MAX_ROWS = 20_000
RETENTION_KEY = "audit_retention_days"
MIN_RETENTION_DAYS = 365
MAX_RETENTION_DAYS = 3650


def _now() -> datetime:
    return datetime.now(UTC)


def _scope_of(tenant_id: uuid.UUID | None) -> str:
    return str(tenant_id) if tenant_id else PLATFORM_SCOPE


def _scope_condition(tenant_id: uuid.UUID | None) -> Any:
    return AuditLog.tenant_id == tenant_id if tenant_id else AuditLog.tenant_id.is_(None)


def _row_line(r: Any) -> bytes:
    return json.dumps(
        [
            r.id,
            r.created_at.astimezone(UTC).isoformat(),
            str(r.tenant_id) if r.tenant_id else None,
            str(r.actor_user_id) if r.actor_user_id else None,
            r.action,
            r.resource_type,
            r.resource_id,
            r.meta,
            r.ip_address,
            r.request_id,
        ],
        sort_keys=True,
        separators=(",", ":"),
        default=str,
        ensure_ascii=False,
    ).encode()


def _rows_digest(db: Session, tenant_id: uuid.UUID | None, from_id: int, to_id: int) -> tuple[str, int]:
    h = hashlib.sha256()
    count = 0
    rows = db.execute(
        select(AuditLog)
        .where(_scope_condition(tenant_id), AuditLog.id > from_id, AuditLog.id <= to_id)
        .order_by(AuditLog.id)
        .execution_options(yield_per=2000)
    ).scalars()
    for r in rows:
        h.update(_row_line(r))
        h.update(b"\n")
        count += 1
    return h.hexdigest(), count


def _chain(prev: str | None, scope: str, seq: int, from_id: int, to_id: int, count: int, rows_digest: str) -> str:
    material = f"{prev or ''}|{scope}|{seq}|{from_id}|{to_id}|{count}|{rows_digest}"
    return hashlib.sha256(material.encode()).hexdigest()


def seal_scope(db: Session, tenant_id: uuid.UUID | None, *, now: datetime | None = None) -> int:
    """Seal the rows of one scope that are older than ``SEAL_DELAY``. Returns seals written."""
    scope = _scope_of(tenant_id)
    cutoff = (now or _now()) - SEAL_DELAY
    written = 0
    while True:
        last = db.scalar(select(AuditSeal).where(AuditSeal.scope == scope).order_by(AuditSeal.seq.desc()).limit(1))
        from_id = last.to_id if last else 0
        ids = db.scalars(
            select(AuditLog.id)
            .where(_scope_condition(tenant_id), AuditLog.id > from_id, AuditLog.created_at < cutoff)
            .order_by(AuditLog.id)
            .limit(SEAL_MAX_ROWS)
        ).all()
        if not ids:
            return written
        to_id = ids[-1]
        seq = (last.seq if last else 0) + 1
        rows_digest, count = _rows_digest(db, tenant_id, from_id, to_id)
        prev = last.digest if last else None
        inserted = db.scalar(
            pg_insert(AuditSeal)
            .values(
                tenant_id=tenant_id,
                scope=scope,
                seq=seq,
                from_id=from_id,
                to_id=to_id,
                row_count=count,
                rows_digest=rows_digest,
                prev_digest=prev,
                digest=_chain(prev, scope, seq, from_id, to_id, count, rows_digest),
            )
            .on_conflict_do_nothing(index_elements=["scope", "seq"])
            .returning(AuditSeal.id)
        )
        db.commit()
        if inserted is None:  # another worker sealed this range first
            return written
        written += 1
        if len(ids) < SEAL_MAX_ROWS:
            return written


def seal_all(db: Session) -> int:
    """Worker: seal every company and the platform scope (system scope)."""
    written = seal_scope(db, None)
    for tid in db.scalars(select(Tenant.id)).all():
        written += seal_scope(db, tid)
    return written


def verify(db: Session, tenant_id: uuid.UUID | None) -> dict[str, Any]:
    scope = _scope_of(tenant_id)
    purged_through = db.scalar(select(func.max(AuditPurge.through_seq)).where(AuditPurge.scope == scope)) or 0
    seals = db.scalars(select(AuditSeal).where(AuditSeal.scope == scope).order_by(AuditSeal.seq)).all()
    problems: list[dict[str, Any]] = []
    prev: AuditSeal | None = None
    checked = 0
    for s in seals:
        expected_seq = (prev.seq + 1) if prev else 1
        if s.seq != expected_seq:
            problems.append({"seq": s.seq, "problem": "missing_seal"})
        if (prev.digest if prev else None) != s.prev_digest or (prev and prev.to_id != s.from_id):
            problems.append({"seq": s.seq, "problem": "chain_broken"})
        if _chain(s.prev_digest, scope, s.seq, s.from_id, s.to_id, s.row_count, s.rows_digest) != s.digest:
            problems.append({"seq": s.seq, "problem": "seal_changed"})
        if s.seq > purged_through:
            rows_digest, count = _rows_digest(db, tenant_id, s.from_id, s.to_id)
            checked += 1
            if rows_digest != s.rows_digest or count != s.row_count:
                problems.append({"seq": s.seq, "problem": "rows_changed", "expected": s.row_count, "found": count})
        prev = s
    sealed_to = seals[-1].to_id if seals else 0
    unsealed = (
        db.scalar(
            select(func.count()).select_from(AuditLog).where(_scope_condition(tenant_id), AuditLog.id > sealed_to)
        )
        or 0
    )
    purged_rows = db.scalar(select(func.coalesce(func.sum(AuditPurge.row_count), 0)).where(AuditPurge.scope == scope))
    return {
        "verified_at": _now(),
        "intact": not problems,
        "seals": len(seals),
        "ranges_checked": checked,
        "ranges_purged": purged_through,
        "rows_purged": int(purged_rows or 0),
        "unsealed_rows": unsealed,
        "problems": problems[:50],
        "note": (
            "Rows newer than one hour are sealed on the next worker pass. "
            "Verification detects changes; it cannot undo them."
        ),
    }


def verify_company(db: Session, ctx: AuthContext) -> dict[str, Any]:
    if not ctx.has(Perm.AUDIT_MANAGE):
        raise PermissionDeniedError("You cannot verify the audit trail")
    result = verify(db, ctx.tenant_id)
    audit_service.record(
        db,
        ctx=ctx,
        action="audit.verified",
        resource_type="audit_log",
        metadata={"intact": result["intact"], "seals": result["seals"]},
    )
    db.commit()
    return result


# --- Retention ---------------------------------------------------------------------------------


def retention_days(db: Session, tenant_id: uuid.UUID) -> int | None:
    value = db.scalar(
        select(CompanySetting.value).where(CompanySetting.tenant_id == tenant_id, CompanySetting.key == RETENTION_KEY)
    )
    days = (value or {}).get("v")
    return int(days) if isinstance(days, int) and days >= MIN_RETENTION_DAYS else None


def settings(db: Session, ctx: AuthContext) -> dict[str, Any]:
    if not (ctx.has(Perm.AUDIT_MANAGE) or ctx.has(Perm.AUDIT_READ)):
        raise PermissionDeniedError("You cannot view audit settings")
    last_purge = db.scalar(
        select(AuditPurge).where(AuditPurge.tenant_id == ctx.tenant_id).order_by(AuditPurge.id.desc()).limit(1)
    )
    return {
        "retention_days": retention_days(db, ctx.tenant_id),
        "minimum_days": MIN_RETENTION_DAYS,
        "maximum_days": MAX_RETENTION_DAYS,
        "last_purge": (
            {"at": last_purge.created_at, "rows": last_purge.row_count, "retention_days": last_purge.retention_days}
            if last_purge
            else None
        ),
        "categories": audit_service.category_names(),
    }


def set_retention(db: Session, ctx: AuthContext, days: int | None) -> dict[str, Any]:
    if not ctx.has(Perm.AUDIT_MANAGE):
        raise PermissionDeniedError("You cannot change audit retention")
    if days is not None and not MIN_RETENTION_DAYS <= days <= MAX_RETENTION_DAYS:
        raise ValidationFailedError(
            f"Retention must be between {MIN_RETENTION_DAYS} and {MAX_RETENTION_DAYS} days, or empty to keep "
            "everything",
            details=[{"field": "retention_days"}],
        )
    before = retention_days(db, ctx.tenant_id)
    stmt = pg_insert(CompanySetting).values(
        tenant_id=ctx.tenant_id, key=RETENTION_KEY, value={"v": days}, updated_by=ctx.user_id
    )
    db.execute(
        stmt.on_conflict_do_update(
            index_elements=["tenant_id", "key"],
            set_={"value": stmt.excluded.value, "updated_by": ctx.user_id, "updated_at": func.now()},
        )
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="audit.retention_changed",
        resource_type="audit_log",
        metadata={"from": before, "to": days},
    )
    db.commit()
    return settings(db, ctx)


def apply_retention(db: Session, *, now: datetime | None = None) -> int:
    """Worker: purge whole sealed ranges older than each company's retention period."""
    removed = 0
    now = now or _now()
    rows = db.execute(
        select(CompanySetting.tenant_id, CompanySetting.value).where(CompanySetting.key == RETENTION_KEY)
    ).all()
    for tenant_id, value in rows:
        days = (value or {}).get("v")
        if not isinstance(days, int) or days < MIN_RETENTION_DAYS:
            continue
        scope = _scope_of(tenant_id)
        cutoff = now - timedelta(days=days)
        purged = db.scalar(select(func.max(AuditPurge.through_seq)).where(AuditPurge.scope == scope)) or 0
        target: int | None = None
        for seal in db.scalars(
            select(AuditSeal).where(AuditSeal.scope == scope, AuditSeal.seq > purged).order_by(AuditSeal.seq)
        ):
            newest = db.scalar(
                select(func.max(AuditLog.created_at)).where(
                    _scope_condition(tenant_id), AuditLog.id > seal.from_id, AuditLog.id <= seal.to_id
                )
            )
            if newest is not None and newest >= cutoff:
                break
            target = seal.seq
        if target is None:
            continue
        with rls.tenant_scope(db, tenant_id):
            removed += int(
                db.scalar(
                    text("SELECT audit_purge(:scope, :seq, :days)"), {"scope": scope, "seq": target, "days": days}
                )
                or 0
            )
            audit_service.record(
                db,
                action="audit.retention_applied",
                resource_type="audit_log",
                tenant_id=tenant_id,
                metadata={"through_seal": target, "retention_days": days},
            )
        db.commit()
    return removed
