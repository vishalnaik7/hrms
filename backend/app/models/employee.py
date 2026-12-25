import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import (
    Computed,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, TenantScoped, Timestamps, UUIDPrimaryKey
from app.models.org_structure import Department, Designation, Location


class EmploymentType(StrEnum):
    FULL_TIME = "full_time"
    PART_TIME = "part_time"
    CONTRACT = "contract"
    INTERN = "intern"


class EmployeeStatus(StrEnum):
    PROBATION = "probation"
    ACTIVE = "active"
    ON_NOTICE = "on_notice"
    EXITED = "exited"


class Gender(StrEnum):
    FEMALE = "female"
    MALE = "male"
    NON_BINARY = "non_binary"
    UNDISCLOSED = "undisclosed"


def _enum(enum_cls: type[StrEnum], name: str) -> Enum:
    return Enum(
        enum_cls,
        name=name,
        native_enum=False,
        create_constraint=True,
        length=20,
        values_callable=lambda e: [m.value for m in e],
    )


class Employee(UUIDPrimaryKey, TenantScoped, Timestamps, Base):
    __tablename__ = "employees"
    __table_args__ = (
        UniqueConstraint("tenant_id", "employee_code"),
        UniqueConstraint("tenant_id", "work_email"),
        Index("ix_employees_tenant_status", "tenant_id", "status"),
        Index("ix_employees_tenant_department", "tenant_id", "department_id"),
        Index("ix_employees_tenant_manager", "tenant_id", "manager_id"),
        Index("ix_employees_tenant_location", "tenant_id", "location_id"),
        Index("ix_employees_tenant_designation", "tenant_id", "designation_id"),
        Index("ix_employees_tenant_name", "tenant_id", "last_name", "first_name"),
        Index("ix_employees_tenant_joining", "tenant_id", "date_of_joining"),
        # Counting non-archived employees per tenant (usage reconciliation, headcount).
        Index("ix_employees_tenant_live", "tenant_id", postgresql_where=text("archived_at IS NULL")),
        # Covers name-ordered joins under RLS (the policy reads tenant_id); see migration 0039.
        Index("ix_employees_id_tenant_names", "id", postgresql_include=["tenant_id", "last_name", "first_name"]),
        Index(
            "ix_employees_search_trgm",
            "search_text",
            postgresql_using="gin",
            postgresql_ops={"search_text": "gin_trgm_ops"},
        ),
    )

    employee_code: Mapped[str] = mapped_column(String(30))
    first_name: Mapped[str] = mapped_column(String(100))
    middle_name: Mapped[str | None] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    # Name shown in the product when set (e.g. a preferred name); defaults to first + last.
    display_name: Mapped[str | None] = mapped_column(String(200))
    work_email: Mapped[str] = mapped_column(String(255))
    work_phone: Mapped[str | None] = mapped_column(String(30))
    preferred_language: Mapped[str | None] = mapped_column(String(10))
    photo_file_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("stored_files.id", ondelete="SET NULL"))
    personal_email: Mapped[str | None] = mapped_column(String(255))
    phone: Mapped[str | None] = mapped_column(String(30))
    address: Mapped[str | None] = mapped_column(Text)
    date_of_birth: Mapped[date | None] = mapped_column(Date)
    gender: Mapped[Gender | None] = mapped_column(_enum(Gender, "gender"))
    date_of_joining: Mapped[date] = mapped_column(Date)
    employment_type: Mapped[EmploymentType] = mapped_column(_enum(EmploymentType, "employment_type"))
    status: Mapped[EmployeeStatus] = mapped_column(_enum(EmployeeStatus, "employee_status"))

    department_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("departments.id", ondelete="SET NULL"))
    designation_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("designations.id", ondelete="SET NULL"))
    location_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("locations.id", ondelete="SET NULL"))
    manager_id: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("employees.id", ondelete="SET NULL"))

    # Confidential: only returned to users holding employees:read:compensation, or to the employee.
    annual_ctc: Mapped[Decimal | None] = mapped_column(Numeric(14, 2))
    currency: Mapped[str] = mapped_column(String(3), default="INR", server_default="INR")

    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    updated_by: Mapped[uuid.UUID | None] = mapped_column(Uuid, ForeignKey("users.id", ondelete="SET NULL"))
    version: Mapped[int] = mapped_column(Integer, server_default="1")

    # Maintained by PostgreSQL; backs the trigram index used by directory search.
    search_text: Mapped[str] = mapped_column(
        Text,
        Computed("lower(first_name || ' ' || last_name || ' ' || work_email || ' ' || employee_code)", persisted=True),
    )

    department: Mapped[Department | None] = relationship(foreign_keys=[department_id], lazy="raise")
    designation: Mapped[Designation | None] = relationship(lazy="raise")
    location: Mapped[Location | None] = relationship(lazy="raise")
    manager: Mapped["Employee | None"] = relationship(remote_side="Employee.id", lazy="raise")

    __mapper_args__ = {"version_id_col": version}

    @property
    def full_name(self) -> str:
        return self.display_name or f"{self.first_name} {self.last_name}"
