import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, Timestamps, UUIDPrimaryKey

role_permissions = Table(
    "role_permissions",
    Base.metadata,
    Column("role_id", Integer, ForeignKey("roles.id", ondelete="CASCADE"), primary_key=True),
    Column("permission_id", Integer, ForeignKey("permissions.id", ondelete="CASCADE"), primary_key=True),
)


class RoleScope(StrEnum):
    TENANT = "tenant"
    PLATFORM = "platform"


class UserStatus(StrEnum):
    ACTIVE = "active"
    DISABLED = "disabled"


class MembershipStatus(StrEnum):
    # Invitation sent, not yet accepted: cannot sign in to this company.
    INVITED = "invited"
    ACTIVE = "active"
    DEACTIVATED = "deactivated"


class Permission(Base):
    __tablename__ = "permissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(80), unique=True)
    description: Mapped[str] = mapped_column(String(255))
    # Grouping for the role editor ("employees", "org", "users", ...).
    module: Mapped[str] = mapped_column(String(40), default="", server_default="")


class Role(Base):
    """A system role (``tenant_id`` NULL, defined in code) or a company's custom role."""

    __tablename__ = "roles"
    __table_args__ = (
        CheckConstraint("scope IN ('tenant', 'platform')", name="scope"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        # Custom roles always belong to a company and are always tenant-scoped.
        CheckConstraint("is_system OR (tenant_id IS NOT NULL AND scope = 'tenant')", name="custom_in_tenant"),
        # Target of the memberships' composite foreign keys, which pin each membership
        # table to one scope: a tenant membership can never hold a platform role.
        UniqueConstraint("id", "scope"),
        UniqueConstraint("tenant_id", "code"),
        Index("uq_roles_system_code", "code", unique=True, postgresql_where=text("tenant_id IS NULL")),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    code: Mapped[str] = mapped_column(String(60))
    name: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(300), default="", server_default="")
    scope: Mapped[str] = mapped_column(String(20), default=RoleScope.TENANT, server_default="tenant")
    is_system: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    permissions: Mapped[list[Permission]] = relationship(secondary=role_permissions, lazy="selectin")

    @property
    def permission_codes(self) -> frozenset[str]:
        return frozenset(p.code for p in self.permissions)


class User(UUIDPrimaryKey, Timestamps, Base):
    """A person's login. Company access comes from memberships, never from the user row."""

    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("status IN ('active', 'disabled')", name="status"),
        # A verified mobile number identifies one account (mobile OTP sign-in).
        Index(
            "uq_users_verified_phone", "phone_e164", unique=True, postgresql_where=text("phone_verified_at IS NOT NULL")
        ),
    )

    email: Mapped[str] = mapped_column(String(255))
    # lower(trim(email)); unique across the platform, so login needs no company selector.
    normalized_email: Mapped[str] = mapped_column(String(255), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20), default=UserStatus.ACTIVE, server_default="active")
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set after repeated failed sign-ins; sign-in is refused until it passes or an admin unlocks.
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Consecutive failed sign-ins with a wrong password; reset on success or unlock.
    failed_login_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Mobile number in E.164 form; usable for OTP only once verified by a code (Phase 7).
    phone_e164: Mapped[str | None] = mapped_column(String(20))
    phone_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Phase 19: TOTP second factor. Secrets are Fernet-encrypted (never stored in plain text);
    # the pending secret waits for the first valid code; the last accepted time step blocks replay.
    mfa_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    mfa_pending_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    mfa_pending_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mfa_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mfa_last_step: Mapped[int | None] = mapped_column(BigInteger)

    @property
    def has_password(self) -> bool:
        """False for accounts created by an invitation that has not been accepted yet."""
        return not self.password_hash.startswith("!")

    @property
    def is_active(self) -> bool:
        return self.status == UserStatus.ACTIVE


class TenantMembership(UUIDPrimaryKey, Timestamps, Base):
    """A user's access to one company: their role, status and linked employee record.

    Exactly one role per membership; the role is the single source of truth for the
    user's permissions in that company.
    """

    __tablename__ = "tenant_memberships"
    __table_args__ = (
        UniqueConstraint("tenant_id", "user_id"),
        UniqueConstraint("tenant_id", "employee_id"),
        CheckConstraint("role_scope = 'tenant'", name="role_scope"),
        CheckConstraint("status IN ('invited', 'active', 'deactivated')", name="status"),
        ForeignKeyConstraint(["role_id", "role_scope"], ["roles.id", "roles.scope"], name="fk_tenant_memberships_role"),
        Index("ix_tenant_memberships_tenant_status", "tenant_id", "status"),
        Index("ix_tenant_memberships_tenant_role", "tenant_id", "role_id"),
    )

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # A system role or a custom role of this same tenant (checked by the services).
    role_id: Mapped[int] = mapped_column(Integer)
    role_scope: Mapped[str] = mapped_column(String(20), default=RoleScope.TENANT, server_default="tenant")
    # The employee record this login belongs to in this company, if any.
    employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default=MembershipStatus.ACTIVE, server_default="active")
    deactivated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # First time the membership became active. NULL = never accepted (an invitation that
    # expired or was revoked), which may simply be invited again.
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    user: Mapped[User] = relationship(lazy="raise")
    role_ref: Mapped[Role] = relationship(
        primaryjoin="TenantMembership.role_id == Role.id", foreign_keys=[role_id], viewonly=True, lazy="joined"
    )

    @property
    def role(self) -> str:
        """The role code (system code such as ``hr_admin``, or a custom role's code)."""
        return self.role_ref.code

    @property
    def is_active(self) -> bool:
        return self.status == MembershipStatus.ACTIVE


class PlatformMembership(UUIDPrimaryKey, Timestamps, Base):
    """Platform-level access (the Platform Owner console). Grants no tenant data access."""

    __tablename__ = "platform_memberships"
    __table_args__ = (
        CheckConstraint("role_scope = 'platform'", name="role_scope"),
        CheckConstraint("status IN ('active', 'inactive')", name="status"),
        ForeignKeyConstraint(
            ["role_id", "role_scope"], ["roles.id", "roles.scope"], name="fk_platform_memberships_role"
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), unique=True)
    role_id: Mapped[int] = mapped_column(Integer)
    role_scope: Mapped[str] = mapped_column(String(20), default=RoleScope.PLATFORM, server_default="platform")
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")
    # Phase 20: platform-console two-step verification, independent of company MFA on ``users``.
    # Mandatory for every platform member. Secrets are stored only encrypted; the pending secret
    # waits for the first valid code; the last accepted time step blocks replay.
    mfa_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    mfa_pending_secret_encrypted: Mapped[str | None] = mapped_column(Text)
    mfa_pending_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mfa_enabled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    mfa_last_step: Mapped[int | None] = mapped_column(BigInteger)

    role_ref: Mapped[Role] = relationship(
        primaryjoin="PlatformMembership.role_id == Role.id", foreign_keys=[role_id], viewonly=True, lazy="joined"
    )

    @property
    def role(self) -> str:
        return self.role_ref.code

    @property
    def is_active(self) -> bool:
        return self.status == "active"


class RefreshToken(UUIDPrimaryKey, Base):
    __tablename__ = "refresh_tokens"

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # The tenant this session was started in; NULL for platform-console sessions. A session
    # is only valid on hosts that resolve to the same tenant (or the platform console).
    tenant_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    # Every token issued from one login shares a family; reuse of a rotated token
    # revokes the whole family.
    family_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    # Phase 20: when the second factor was last verified in this session (platform console). It is
    # carried through refresh; a platform session without it is refused.
    mfa_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class _OneTimeToken(UUIDPrimaryKey):
    """Single-use, expiring token. Only the SHA-256 of the e-mailed value is stored."""

    user_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class PasswordResetToken(_OneTimeToken, Base):
    __tablename__ = "password_reset_tokens"


class EmailVerificationToken(_OneTimeToken, Base):
    __tablename__ = "email_verification_tokens"
