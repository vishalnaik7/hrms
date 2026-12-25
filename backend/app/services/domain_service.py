"""Custom domains (Phase 9): a company points its own hostname at the platform.

1. The company administrator claims ``hr.example.com``. The claim is pending and does not route.
2. They publish ``TXT _chcrm-challenge.hr.example.com = "chcrm-domain-verification=<token>"`` and a
   CNAME (or A record) to the platform, then press *Verify*. We look the TXT record up ourselves; a
   match marks the domain verified and only then does the host resolver route it to the company.
3. Verified domains are re-checked daily; after three failed checks in a row the domain stops
   routing (status ``failed``) and, if it was the primary address, the platform subdomain becomes
   primary again. Pending claims expire after seven days so nobody can squat a domain.

Hostnames under the platform's own base domains, the platform console hosts, IP addresses and
internal names are refused. A hostname belongs to at most one company (unique index). TLS
certificates are provisioned by the edge proxy, which asks ``tls_allowed`` before issuing one.
"""

import secrets
import uuid
from datetime import UTC, datetime, timedelta

import dns.exception
import dns.resolver
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, RateLimitedError, ValidationFailedError
from app.models import TenantDomain
from app.services import audit_service
from app.tenancy.hostnames import HostKind, classify_host, normalize_hostname

CHALLENGE_LABEL = "_chcrm-challenge"
TXT_PREFIX = "chcrm-domain-verification="
MAX_CUSTOM_DOMAINS = 5
PENDING_DAYS = 7
RECHECK_HOURS = 24
FAILURES_BEFORE_DISABLE = 3
MANUAL_CHECK_SECONDS = 30
DNS_TIMEOUT_SECONDS = 5.0
BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa", ".invalid", ".test", ".example", ".onion")


def _now() -> datetime:
    return datetime.now(UTC)


def challenge_name(hostname: str) -> str:
    return f"{CHALLENGE_LABEL}.{hostname}"


def lookup_txt(name: str) -> list[str]:
    """TXT strings at ``name``. Raises LookupError("dns_error") when DNS could not answer; an empty
    list means the name exists without TXT records or does not exist."""
    resolver = dns.resolver.Resolver()
    resolver.lifetime = DNS_TIMEOUT_SECONDS
    try:
        answer = resolver.resolve(name, "TXT")
    except (dns.resolver.NXDOMAIN, dns.resolver.NoAnswer):
        return []
    except (dns.exception.DNSException, OSError):
        raise LookupError("dns_error") from None
    return [b"".join(r.strings).decode("utf-8", "replace") for r in answer]


def _check_hostname(raw: str) -> str:
    s = get_settings()
    host = normalize_hostname(raw)
    invalid = ValidationFailedError(
        "Enter a domain name such as hr.example.com",
        details=[{"field": "hostname", "message": "Use a domain you control, such as hr.example.com"}],
    )
    if host is None or "." not in host or host.replace(".", "").isdigit():
        raise invalid
    match = classify_host(
        host,
        base_domains=tuple(s.tenant_base_domains),
        platform_hosts=tuple(s.platform_hosts),
        allow_custom_domains=True,
    )
    if match is None or match.kind != HostKind.CUSTOM_DOMAIN:
        raise ValidationFailedError(
            "This address belongs to the platform",
            details=[{"field": "hostname", "message": "Use your own domain, not a platform address"}],
        )
    if host == "localhost" or host.endswith(BLOCKED_SUFFIXES) or host.startswith(f"{CHALLENGE_LABEL}."):
        raise invalid
    return host


def _out(d: TenantDomain) -> dict:
    s = get_settings()
    custom = d.kind == "custom"
    return {
        "id": d.id,
        "hostname": d.hostname,
        "kind": d.kind,
        "status": d.status,
        "is_primary": d.is_primary,
        "routing": d.is_verified,
        "txt_name": challenge_name(d.hostname) if custom else None,
        "txt_value": f"{TXT_PREFIX}{d.verification_token}" if custom and d.verification_token else None,
        "cname_target": (s.custom_domain_cname_target or None) if custom else None,
        "last_checked_at": d.last_checked_at,
        "last_check_result": d.last_check_result,
        "verified_at": d.verified_at,
        "expires_at": d.created_at + timedelta(days=PENDING_DAYS) if custom and d.status == "pending" else None,
        "created_at": d.created_at,
    }


def _available() -> None:
    if not get_settings().allow_custom_domains:
        raise ConflictError("Custom domains are not enabled on this installation", code="custom_domains_unavailable")


def list_domains(db: Session, ctx: AuthContext) -> dict:
    rows = db.scalars(
        select(TenantDomain)
        .where(TenantDomain.tenant_id == ctx.tenant_id)
        .order_by(TenantDomain.kind.desc(), TenantDomain.created_at)
    ).all()
    return {"available": get_settings().allow_custom_domains, "items": [_out(d) for d in rows]}


def _get(db: Session, ctx: AuthContext, domain_id: uuid.UUID, *, lock: bool = False) -> TenantDomain:
    stmt = select(TenantDomain).where(TenantDomain.id == domain_id, TenantDomain.tenant_id == ctx.tenant_id)
    d = db.scalar(stmt.with_for_update() if lock else stmt)
    if d is None:
        raise NotFoundError("Domain not found")
    return d


def add_domain(db: Session, ctx: AuthContext, raw_hostname: str) -> dict:
    _available()
    host = _check_hostname(raw_hostname)
    count = db.scalar(
        select(func.count()).where(TenantDomain.tenant_id == ctx.tenant_id, TenantDomain.kind == "custom")
    )
    if (count or 0) >= MAX_CUSTOM_DOMAINS:
        raise ConflictError(f"A company can have at most {MAX_CUSTOM_DOMAINS} custom domains", code="domain_limit")
    d = TenantDomain(
        tenant_id=ctx.tenant_id,
        hostname=host,
        kind="custom",
        status="pending",
        is_verified=False,
        is_primary=False,
        verification_token=secrets.token_hex(16),
    )
    try:
        with db.begin_nested():
            db.add(d)
            db.flush()
    except IntegrityError:
        # Same message whether another company verified it or merely claimed it: nothing leaks.
        raise ConflictError("This domain is already in use or waiting for verification", code="domain_in_use") from None
    audit_service.record(
        db,
        ctx=ctx,
        action="domain.claimed",
        resource_type="tenant_domain",
        resource_id=d.id,
        metadata={"hostname": host},
    )
    db.commit()
    db.refresh(d)
    return _out(d)


def _check(d: TenantDomain, now: datetime) -> str:
    """Look up the TXT record; returns "ok", "txt_not_found", "txt_mismatch" or "dns_error"."""
    try:
        values = lookup_txt(challenge_name(d.hostname))
    except LookupError:
        return "dns_error"
    finally:
        d.last_checked_at = now
    if not values:
        return "txt_not_found"
    expected = f"{TXT_PREFIX}{d.verification_token}"
    return "ok" if any(secrets.compare_digest(v.strip(), expected) for v in values) else "txt_mismatch"


def verify(db: Session, ctx: AuthContext, domain_id: uuid.UUID) -> dict:
    _available()
    d = _get(db, ctx, domain_id, lock=True)
    if d.kind != "custom":
        raise ConflictError("Platform addresses are always verified", code="not_custom")
    now = _now()
    if d.last_checked_at and (now - d.last_checked_at).total_seconds() < MANUAL_CHECK_SECONDS:
        raise RateLimitedError("Wait a few seconds before checking again", retry_after=MANUAL_CHECK_SECONDS)
    result = _check(d, now)
    d.last_check_result = result
    if result == "ok":
        first = d.status != "verified"
        d.status, d.is_verified, d.check_failures = "verified", True, 0
        if first:
            d.verified_at = now
            audit_service.record(
                db,
                ctx=ctx,
                action="domain.verified",
                resource_type="tenant_domain",
                resource_id=d.id,
                metadata={"hostname": d.hostname},
            )
    db.commit()
    return _out(d)


def make_primary(db: Session, ctx: AuthContext, domain_id: uuid.UUID) -> dict:
    d = _get(db, ctx, domain_id, lock=True)
    if not d.is_verified:
        raise ConflictError("Only a verified domain can be the primary address", code="not_verified")
    current = db.scalar(
        select(TenantDomain).where(TenantDomain.tenant_id == ctx.tenant_id, TenantDomain.is_primary.is_(True))
    )
    if current is not None and current.id != d.id:
        current.is_primary = False
        db.flush()
    d.is_primary = True
    audit_service.record(
        db,
        ctx=ctx,
        action="domain.primary_changed",
        resource_type="tenant_domain",
        resource_id=d.id,
        metadata={"hostname": d.hostname},
    )
    db.commit()
    return list_domains(db, ctx)


def _restore_subdomain_primary(db: Session, tenant_id: uuid.UUID) -> None:
    sub = db.scalar(
        select(TenantDomain)
        .where(
            TenantDomain.tenant_id == tenant_id, TenantDomain.kind == "subdomain", TenantDomain.is_verified.is_(True)
        )
        .order_by(TenantDomain.created_at)
    )
    if sub is not None:
        sub.is_primary = True


def remove(db: Session, ctx: AuthContext, domain_id: uuid.UUID) -> dict:
    d = _get(db, ctx, domain_id, lock=True)
    if d.kind != "custom":
        raise ConflictError("The platform address cannot be removed", code="not_custom")
    was_primary = d.is_primary
    db.delete(d)
    db.flush()
    if was_primary:
        _restore_subdomain_primary(db, ctx.tenant_id)
    audit_service.record(
        db,
        ctx=ctx,
        action="domain.removed",
        resource_type="tenant_domain",
        resource_id=domain_id,
        metadata={"hostname": d.hostname},
    )
    db.commit()
    return list_domains(db, ctx)


def run_checks(db: Session, *, now: datetime | None = None) -> dict[str, int]:
    """Worker (system scope): expire old pending claims and re-check verified custom domains."""
    now = now or _now()
    report = {"expired": 0, "rechecked": 0, "disabled": 0}
    stale = db.scalars(
        select(TenantDomain).where(
            TenantDomain.kind == "custom",
            TenantDomain.status == "pending",
            TenantDomain.created_at < now - timedelta(days=PENDING_DAYS),
        )
    ).all()
    for d in stale:
        audit_service.record(
            db,
            action="domain.claim_expired",
            resource_type="tenant_domain",
            resource_id=d.id,
            tenant_id=d.tenant_id,
            metadata={"hostname": d.hostname},
        )
        db.delete(d)
        report["expired"] += 1
    db.commit()
    due = db.scalars(
        select(TenantDomain)
        .where(
            TenantDomain.kind == "custom",
            TenantDomain.status == "verified",
            (TenantDomain.last_checked_at.is_(None))
            | (TenantDomain.last_checked_at < now - timedelta(hours=RECHECK_HOURS)),
        )
        .limit(500)
        .with_for_update(skip_locked=True)
    ).all()
    for d in due:
        result = _check(d, now)
        d.last_check_result = result
        report["rechecked"] += 1
        if result == "ok":
            d.check_failures = 0
            continue
        d.check_failures += 1
        if d.check_failures >= FAILURES_BEFORE_DISABLE:
            d.status, d.is_verified = "failed", False
            if d.is_primary:
                d.is_primary = False
                db.flush()
                _restore_subdomain_primary(db, d.tenant_id)
            audit_service.record(
                db,
                action="domain.verification_lost",
                resource_type="tenant_domain",
                resource_id=d.id,
                tenant_id=d.tenant_id,
                metadata={"hostname": d.hostname, "result": result},
            )
            report["disabled"] += 1
    db.commit()
    return report


def tls_allowed(db: Session, raw_hostname: str) -> bool:
    """For the edge proxy's on-demand TLS: issue a certificate only for verified hosts."""
    host = normalize_hostname(raw_hostname)
    if host is None:
        return False
    return (
        db.scalar(select(TenantDomain.id).where(TenantDomain.hostname == host, TenantDomain.is_verified.is_(True)))
        is not None
    )
