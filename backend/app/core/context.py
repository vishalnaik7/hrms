import uuid
from dataclasses import dataclass
from datetime import datetime

from app.core.permissions import Perm


@dataclass(frozen=True)
class _Principal:
    user_id: uuid.UUID
    email: str
    role: str
    permissions: frozenset[str]
    ip_address: str | None
    request_id: str | None

    def has(self, *perms: Perm) -> bool:
        return all(p in self.permissions for p in perms)

    def has_any(self, *perms: Perm) -> bool:
        return any(p in self.permissions for p in perms)


@dataclass(frozen=True)
class AuthContext(_Principal):
    """A user acting inside one tenant, resolved once per request from the database.

    ``tenant_id`` is the tenant the request host resolved to, which must also be the
    tenant of the caller's active membership; it never comes from request data.
    """

    tenant_id: uuid.UUID
    membership_id: uuid.UUID
    employee_id: uuid.UUID | None


@dataclass(frozen=True)
class PlatformContext(_Principal):
    """A user acting in the platform-owner console. Carries no tenant.

    ``mfa_at`` is when the second factor was last verified in this session (Phase 20: every
    platform session has one); ``session_id`` is the session's refresh-token family.
    """

    membership_id: uuid.UUID
    mfa_at: datetime | None = None
    session_id: uuid.UUID | None = None
