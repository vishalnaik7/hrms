"""Organisation structure: departments (hierarchical), locations, designations, teams, and
the effective-dated history of employees' organisational assignments.

Nothing here is deleted by the application. Departments, locations and teams are
deactivated; team memberships and assignments are ended with a date, so history stays
queryable.
"""

import uuid
from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey

_STATUS = "status IN ('active', 'inactive')"


class Location(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    """A workplace (office, site, remote hub). Formerly called a branch."""

    __tablename__ = "locations"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        CheckConstraint(_STATUS, name="status"),
        CheckConstraint("NOT is_primary OR status = 'active'", name="primary_active"),
        # At most one primary location per company.
        Index("uq_locations_primary", "tenant_id", unique=True, postgresql_where=text("is_primary")),
        Index("ix_locations_tenant_status", "tenant_id", "status"),
    )

    name: Mapped[str] = mapped_column(String(120))
    code: Mapped[str] = mapped_column(String(20))
    address: Mapped[str | None] = mapped_column(String(300))
    city: Mapped[str | None] = mapped_column(String(120))
    region: Mapped[str | None] = mapped_column(String(120))
    postal_code: Mapped[str | None] = mapped_column(String(20))
    country: Mapped[str | None] = mapped_column(String(80))
    # IANA time zone; NULL means the company's time zone.
    timezone: Mapped[str | None] = mapped_column(String(64))
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")


class Department(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "departments"
    __table_args__ = (
        UniqueConstraint("tenant_id", "code"),
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint(_STATUS, name="status"),
        CheckConstraint("parent_department_id IS NULL OR parent_department_id <> id", name="not_own_parent"),
        Index("ix_departments_tenant_parent", "tenant_id", "parent_department_id"),
        Index("ix_departments_tenant_status", "tenant_id", "status"),
    )

    name: Mapped[str] = mapped_column(String(120))
    code: Mapped[str] = mapped_column(String(20))
    description: Mapped[str | None] = mapped_column(Text)
    # Same tenant and no cycles: checked by the service (a CTE walks the ancestors).
    parent_department_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("departments.id", ondelete="RESTRICT")
    )
    # The department head is an employee of the same company.
    head_employee_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("employees.id", ondelete="SET NULL", use_alter=True)
    )
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")
    # Phase 17: the cost centre the department's costs are booked to.
    cost_center_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid, ForeignKey("cost_centers.id", ondelete="SET NULL"), index=True
    )


class Designation(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "designations"
    __table_args__ = (UniqueConstraint("tenant_id", "title"),)

    title: Mapped[str] = mapped_column(String(120))
    level: Mapped[int] = mapped_column(Integer, default=1)


class Team(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "teams"
    __table_args__ = (
        UniqueConstraint("tenant_id", "name"),
        CheckConstraint(_STATUS, name="status"),
        Index("ix_teams_tenant_department", "tenant_id", "department_id"),
        Index("ix_teams_tenant_status", "tenant_id", "status"),
    )

    name: Mapped[str] = mapped_column(String(120))
    description: Mapped[str | None] = mapped_column(Text)
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="SET NULL"))
    lead_employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")


class TeamMembership(UUIDPrimaryKey, TenantScoped, Base):
    """An employee's membership of a team; ended (not deleted) when they leave it."""

    __tablename__ = "team_memberships"
    __table_args__ = (
        # One open membership per employee and team; past ones are kept.
        Index(
            "uq_team_memberships_open",
            "team_id",
            "employee_id",
            unique=True,
            postgresql_where=text("ended_at IS NULL"),
        ),
        Index("ix_team_memberships_employee", "tenant_id", "employee_id"),
        CheckConstraint("ended_at IS NULL OR ended_at >= joined_at", name="dates"),
    )

    team_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("teams.id", ondelete="CASCADE"), index=True)
    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class EmployeeOrgAssignment(UUIDPrimaryKey, TenantScoped, Base):
    """History of an employee's department, location and manager.

    The current values live on ``employees`` for fast filtering; every change closes the
    open row (``effective_to``) and opens a new one in the same transaction, so "who
    reported to whom, when" is always answerable.
    """

    __tablename__ = "employee_org_assignments"
    __table_args__ = (
        Index(
            "uq_employee_org_assignments_open",
            "employee_id",
            unique=True,
            postgresql_where=text("effective_to IS NULL"),
        ),
        Index("ix_employee_org_assignments_employee", "tenant_id", "employee_id", "effective_from"),
        CheckConstraint("effective_to IS NULL OR effective_to >= effective_from", name="dates"),
    )

    employee_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="CASCADE"))
    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="SET NULL"))
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("locations.id", ondelete="SET NULL"))
    manager_employee_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))
    effective_from: Mapped[date] = mapped_column(Date)
    effective_to: Mapped[date | None] = mapped_column(Date)
    changed_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class TenantSequence(Base):
    """Per-tenant counters (e.g. generated employee codes), incremented atomically."""

    __tablename__ = "tenant_sequences"

    tenant_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("tenants.id", ondelete="CASCADE"), primary_key=True)
    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
