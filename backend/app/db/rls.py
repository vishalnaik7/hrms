"""PostgreSQL row-level security context (Phase 9).

Tenant isolation has two independent layers: every query filters by the server-derived tenant
(application layer, unchanged), and PostgreSQL policies (migration ``0011``) restrict the rows the
application role ``hrms_app`` can see or write. The policies read two transaction-local settings:

- ``app.tenant_id`` — the tenant the request host resolved to;
- ``app.scope`` — ``tenant`` (normal company requests), ``platform`` (the platform console: billing
  and tenant-catalogue tables only, never employee data) or ``system`` (background workers,
  company registration, provider webhooks, explicitly elevated maintenance steps).

A session carries its scope in ``session.info``; the settings are applied with ``set_config(...,
true)`` at the start of *every* transaction (and immediately when the scope changes inside one),
so they end with the transaction and can never leak to the next user of a pooled connection.
A session with no scope sees no tenant rows at all (fail closed).
"""

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager, suppress

from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

log = logging.getLogger(__name__)

TENANT = "tenant"
PLATFORM = "platform"
SYSTEM = "system"
_SCOPE = "rls_scope"
_TENANT = "rls_tenant"
_SQL = text("select set_config('app.scope', :scope, true), set_config('app.tenant_id', :tenant, true)")


def _params(session: Session) -> dict[str, str]:
    tenant = session.info.get(_TENANT)
    return {"scope": session.info.get(_SCOPE) or "", "tenant": str(tenant) if tenant else ""}


@event.listens_for(Session, "after_begin")
def _apply_on_begin(session: Session, transaction: object, connection: object) -> None:
    connection.execute(_SQL, _params(session))  # type: ignore[attr-defined]


def _set(session: Session, scope: str, tenant_id: uuid.UUID | None) -> None:
    session.info[_SCOPE] = scope
    session.info[_TENANT] = tenant_id
    if session.in_transaction():
        # If the transaction already failed (the caller will roll back), the next transaction
        # applies the scope from session.info when it begins.
        with suppress(DBAPIError):
            session.connection().execute(_SQL, _params(session))


def set_tenant(session: Session, tenant_id: uuid.UUID) -> None:
    """Normal company request: only this tenant's rows."""
    _set(session, TENANT, tenant_id)


def set_platform(session: Session) -> None:
    """Platform console: tenant catalogue and billing tables only."""
    _set(session, PLATFORM, None)


def set_system(session: Session, reason: str) -> None:
    """All tenants. Only for workers, registration, provider webhooks and maintenance."""
    log.debug("rls system scope", extra={"reason": reason})
    _set(session, SYSTEM, None)


def scope_of(session: Session) -> tuple[str | None, uuid.UUID | None]:
    return session.info.get(_SCOPE), session.info.get(_TENANT)


def restore(session: Session, scope: tuple[str | None, uuid.UUID | None]) -> None:
    """Put back a scope saved with ``scope_of``."""
    _set(session, scope[0] or "", scope[1])


@contextmanager
def tenant_scope(session: Session, tenant_id: uuid.UUID) -> Iterator[None]:
    """Temporarily narrow a (system) session to one tenant, e.g. while a worker processes one
    company's item, then restore the previous scope."""
    previous = scope_of(session)
    set_tenant(session, tenant_id)
    try:
        yield
    finally:
        restore(session, previous)


@contextmanager
def elevated(session: Session, reason: str) -> Iterator[None]:
    """Temporarily widen to system scope for a named, reviewed operation (e.g. counting a
    company's employees for a platform plan change), then restore the previous scope."""
    previous = scope_of(session)
    set_system(session, reason)
    try:
        yield
    finally:
        restore(session, previous)


@contextmanager
def system_session(reason: str) -> Iterator[Session]:
    """A new session in system scope (background workers and scripts)."""
    from app.db.session import SessionLocal  # noqa: PLC0415 - avoid an import cycle

    with SessionLocal() as session:
        set_system(session, reason)
        yield session
