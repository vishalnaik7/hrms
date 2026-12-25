"""Seed demo data for local development and load testing.

    python -m app.scripts.seed                    # Acme (10,000 employees) + Globex (25)
    python -m app.scripts.seed --employees 500    # smaller Acme
    python -m app.scripts.seed --rbac-only        # only re-sync roles/permissions

Idempotent per company: a tenant that already exists is left untouched. Acme gets the
unlisted Enterprise plan (manual billing, no limits); Globex starts a Foundation trial. Outside
production it also provisions a demo Platform Owner (owner@platform.example.com).
Demo logins share the password in SEED_PASSWORD (default ``Welcome@2026``); they are
created with verified e-mail addresses.
"""

import argparse
import os
import random
import time
import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import insert, select, text
from sqlalchemy.orm import Session

from app.billing import usage
from app.billing.plans_service import purchasable_version, sync_features
from app.billing.subscription_service import create_subscription
from app.core.config import get_settings
from app.core.permissions import RoleCode
from app.core.security import hash_password
from app.db import rls
from app.db.rbac_sync import sync_rbac
from app.models import (
    CompanyProfile,
    Department,
    Designation,
    Employee,
    Location,
    Team,
    TeamMembership,
    Tenant,
    TenantDomain,
    TenantMembership,
    User,
)
from app.scripts.create_platform_owner import create_platform_owner
from app.services.role_service import system_role_id

FIRST_NAMES = [
    "Aarav",
    "Aditi",
    "Aisha",
    "Akash",
    "Ananya",
    "Arjun",
    "Avni",
    "Dev",
    "Diya",
    "Farah",
    "Gaurav",
    "Ishaan",
    "Isha",
    "Jai",
    "Kabir",
    "Kavya",
    "Krishna",
    "Lakshmi",
    "Meera",
    "Mohit",
    "Naina",
    "Neha",
    "Nikhil",
    "Omar",
    "Pooja",
    "Priya",
    "Rahul",
    "Riya",
    "Rohan",
    "Saanvi",
    "Sahil",
    "Sana",
    "Shreya",
    "Siddharth",
    "Sneha",
    "Tanvi",
    "Varun",
    "Vihaan",
    "Zara",
    "Aman",
    "Bhavna",
    "Chetan",
    "Deepa",
    "Esha",
    "Harsh",
    "Imran",
    "Jaya",
    "Karan",
    "Leela",
    "Manav",
    "Nisha",
    "Pranav",
    "Rashmi",
    "Sameer",
    "Tara",
    "Uday",
    "Vidya",
    "Yash",
    "Zoya",
    "Alex",
    "Maria",
    "John",
    "Sara",
    "David",
    "Emma",
]
LAST_NAMES = [
    "Sharma",
    "Verma",
    "Iyer",
    "Nair",
    "Reddy",
    "Rao",
    "Patel",
    "Shah",
    "Mehta",
    "Joshi",
    "Kulkarni",
    "Deshpande",
    "Banerjee",
    "Chatterjee",
    "Das",
    "Ghosh",
    "Mukherjee",
    "Singh",
    "Gill",
    "Kaur",
    "Khan",
    "Qureshi",
    "Ansari",
    "Fernandes",
    "D'Souza",
    "Pereira",
    "Menon",
    "Pillai",
    "Kumar",
    "Gupta",
    "Agarwal",
    "Bansal",
    "Malhotra",
    "Kapoor",
    "Chopra",
    "Bhatia",
    "Sethi",
    "Saxena",
    "Tiwari",
    "Mishra",
    "Pandey",
    "Dubey",
    "Yadav",
    "Chauhan",
    "Thakur",
    "Rathore",
    "Naidu",
    "Hegde",
    "Shetty",
    "Kamath",
    "Bose",
    "Sen",
    "Dutta",
    "Roy",
    "Paul",
    "Thomas",
    "George",
    "Mathew",
    "Varghese",
]

DEPARTMENTS = [
    ("Engineering", "ENG", 0.32),
    ("Sales", "SAL", 0.16),
    ("Customer Support", "SUP", 0.14),
    ("Operations", "OPS", 0.12),
    ("Marketing", "MKT", 0.08),
    ("Product", "PRD", 0.07),
    ("Finance", "FIN", 0.06),
    ("Human Resources", "HR", 0.05),
]
LOCATIONS = [
    ("Mumbai HQ", "MUM", "Mumbai"),
    ("Bengaluru", "BLR", "Bengaluru"),
    ("Pune", "PUN", "Pune"),
    ("Delhi NCR", "DEL", "Gurugram"),
    ("Hyderabad", "HYD", "Hyderabad"),
]
DESIGNATIONS = [
    ("Associate", 1, 450_000),
    ("Senior Associate", 2, 800_000),
    ("Team Lead", 3, 1_400_000),
    ("Manager", 4, 2_200_000),
    ("Director", 5, 4_500_000),
    ("Chief Executive Officer", 6, 9_000_000),
]
TEAM_SIZE = 12
# (department code, staff index) -> demo login role for that staff member.
DEMO_STAFF_ROLES = {
    ("ENG", 0): RoleCode.EMPLOYEE,
    ("HR", 0): RoleCode.HR_EXECUTIVE,
    ("FIN", 0): RoleCode.PAYROLL_ADMIN,
    ("FIN", 1): RoleCode.FINANCE,
}


class OrgBuilder:
    def __init__(self, db: Session, *, name: str, slug: str, code_prefix: str, domain: str, seed: int):
        self.db = db
        self.rng = random.Random(seed)
        self.code_prefix = code_prefix
        self.domain = domain
        self.counter = 0
        self.today = date.today()
        self.org = Tenant(id=uuid.uuid4(), name=name, slug=slug, country="IN", timezone="Asia/Kolkata")
        db.add(self.org)
        db.flush()
        db.add(
            TenantDomain(
                tenant_id=self.org.id,
                hostname=f"{slug}.{get_settings().primary_base_domain}",
                is_primary=True,
                is_verified=True,
            )
        )
        db.add(
            CompanyProfile(
                tenant_id=self.org.id,
                display_name=name,
                legal_name=f"{name} Private Limited",
                business_email=f"hello@{domain}",
            )
        )
        self.departments = {code: self._add(Department(name=n, code=code)) for n, code, _ in DEPARTMENTS}
        self.locations = [
            self._add(Location(name=n, code=c, city=city, country="India", is_primary=i == 0))
            for i, (n, c, city) in enumerate(LOCATIONS)
        ]
        self.designations = {
            title: (self._add(Designation(title=title, level=level)), ctc) for title, level, ctc in DESIGNATIONS
        }
        db.flush()

    def _add(self, obj):
        obj.id = uuid.uuid4()
        obj.tenant_id = self.org.id
        self.db.add(obj)
        return obj

    def employee(
        self,
        *,
        designation: str,
        department: str | None,
        manager_id: uuid.UUID | None,
        email_local: str | None = None,
        name: tuple[str, str] | None = None,
    ) -> dict:
        rng = self.rng
        self.counter += 1
        first, last = name or (rng.choice(FIRST_NAMES), rng.choice(LAST_NAMES))
        local = email_local or f"{first}.{last}.{self.counter}".lower().replace("'", "")
        desig, base_ctc = self.designations[designation]
        joined = self.today - timedelta(days=rng.randint(0, 365 * 8))
        tenure_days = (self.today - joined).days
        if tenure_days < 180:
            status = "probation"
        elif rng.random() < 0.03:
            status = "on_notice"
        else:
            status = "active"
        employment_type = rng.choices(["full_time", "contract", "part_time", "intern"], [86, 8, 3, 3])[0]
        return {
            "id": uuid.uuid4(),
            "tenant_id": self.org.id,
            "employee_code": f"{self.code_prefix}{self.counter:05d}",
            "first_name": first,
            "last_name": last,
            "work_email": f"{local}@{self.domain}",
            "phone": f"+91 9{rng.randint(100000000, 999999999)}",
            "date_of_birth": joined - timedelta(days=rng.randint(22 * 365, 50 * 365)),
            "gender": rng.choices(["female", "male", "non_binary", "undisclosed"], [46, 50, 1, 3])[0],
            "date_of_joining": joined,
            "employment_type": employment_type,
            "status": status,
            "department_id": self.departments[department].id if department else None,
            "designation_id": desig.id,
            "location_id": rng.choice(self.locations).id,
            "manager_id": manager_id,
            "annual_ctc": Decimal(int(base_ctc * rng.uniform(0.85, 1.3) / 1000) * 1000),
            "currency": "INR",
        }

    def build(self, total: int, demo_users: dict[RoleCode, str]) -> dict[RoleCode, dict]:
        """Create a CEO -> director -> manager -> staff hierarchy. Returns the employees behind demo logins."""
        levels: list[list[dict]] = [[], [], [], []]
        ceo = self.employee(
            designation="Chief Executive Officer",
            department=None,
            manager_id=None,
            email_local=demo_users.get(RoleCode.COMPANY_ADMIN),
        )
        levels[0].append(ceo)
        demo: dict[RoleCode, dict] = {RoleCode.COMPANY_ADMIN: ceo}

        remaining = max(total - 1, 0)
        for _name, code, weight in DEPARTMENTS:
            dept_total = max(3, round(remaining * weight))
            is_hr = code == "HR"
            director = self.employee(
                designation="Director",
                department=code,
                manager_id=ceo["id"],
                email_local=demo_users.get(RoleCode.HR_ADMIN) if is_hr else None,
            )
            levels[1].append(director)
            if is_hr and RoleCode.HR_ADMIN in demo_users:
                demo[RoleCode.HR_ADMIN] = director
            staff_count = dept_total - 1
            manager_count = max(1, staff_count // (TEAM_SIZE + 1))
            managers = []
            for m in range(manager_count):
                local = demo_users.get(RoleCode.MANAGER) if code == "ENG" and m == 0 else None
                mgr = self.employee(
                    designation="Manager", department=code, manager_id=director["id"], email_local=local
                )
                managers.append(mgr)
                if local:
                    demo[RoleCode.MANAGER] = mgr
            levels[2].extend(managers)
            for i in range(staff_count - manager_count):
                mgr = managers[i % manager_count]
                designation = self.rng.choices(["Associate", "Senior Associate", "Team Lead"], [55, 33, 12])[0]
                role = DEMO_STAFF_ROLES.get((code, i))
                if role == RoleCode.EMPLOYEE:
                    # Keep the demo employee reporting to the demo manager.
                    mgr = managers[0]
                emp = self.employee(
                    designation=designation,
                    department=code,
                    manager_id=mgr["id"],
                    email_local=demo_users.get(role) if role else None,
                )
                if role and role in demo_users:
                    emp["status"] = "active"
                    demo[role] = emp
                levels[3].append(emp)

        for level in levels:
            for start in range(0, len(level), 1000):
                self.db.execute(insert(Employee), level[start : start + 1000])
        # Each employee's current department/location/manager opens their assignment history.
        self.db.execute(
            text(
                "INSERT INTO employee_org_assignments "
                "(id, tenant_id, employee_id, department_id, location_id, manager_employee_id, effective_from) "
                "SELECT gen_random_uuid(), tenant_id, id, department_id, location_id, manager_id, date_of_joining "
                "FROM employees WHERE tenant_id = :t"
            ),
            {"t": self.org.id},
        )
        self._teams(levels[2], levels[3])
        return demo

    def _teams(self, managers: list[dict], staff: list[dict]) -> None:
        """One demo team per department, led by its first manager, with that manager's reports."""
        names = {d.id: d.name for d in self.departments.values()}
        seen: set[uuid.UUID] = set()
        for mgr in managers:
            dept = mgr["department_id"]
            if dept is None or dept in seen:
                continue
            seen.add(dept)
            team = self._add(Team(name=f"{names[dept]} Core", department_id=dept, lead_employee_id=mgr["id"]))
            self.db.flush()
            members = [mgr] + [e for e in staff if e["manager_id"] == mgr["id"]]
            self.db.execute(
                insert(TeamMembership),
                [
                    {"id": uuid.uuid4(), "tenant_id": self.org.id, "team_id": team.id, "employee_id": e["id"]}
                    for e in members
                ],
            )


def create_logins(db: Session, tenant_id: uuid.UUID, demo: dict[RoleCode, dict], password: str) -> list[str]:
    password_hash = hash_password(password)
    now = datetime.now(UTC)
    emails = []
    for role, emp in demo.items():
        user = User(
            id=uuid.uuid4(),
            email=emp["work_email"],
            normalized_email=emp["work_email"].lower(),
            password_hash=password_hash,
            full_name=f"{emp['first_name']} {emp['last_name']}",
            email_verified_at=now,
        )
        db.add(user)
        db.flush()
        db.add(
            TenantMembership(
                tenant_id=tenant_id,
                user_id=user.id,
                role_id=system_role_id(db, role),
                employee_id=emp["id"],
                activated_at=now,
            )
        )
        emails.append(f"{role.value:<20} {emp['work_email']}")
    return emails


def seed_org(
    db: Session,
    *,
    name: str,
    slug: str,
    prefix: str,
    domain: str,
    employees: int,
    demo_users: dict[RoleCode, str],
    password: str,
    seed: int,
    plan_code: str = "enterprise",
    trial: bool = False,
) -> None:
    if db.scalar(select(Tenant.id).where(Tenant.slug == slug)):
        print(f"- {name}: already exists, skipped")
        return
    started = time.perf_counter()
    builder = OrgBuilder(db, name=name, slug=slug, code_prefix=prefix, domain=domain, seed=seed)
    demo = builder.build(employees, demo_users)
    logins = create_logins(db, builder.org.id, demo, password)
    db.flush()
    version = purchasable_version(db, plan_code, public_only=False)
    create_subscription(
        db,
        builder.org.id,
        version,
        trial=trial,
        billing_mode="provider" if trial else "manual",
        now=datetime.now(UTC),
        source="system",
        reason="Demo data",
    )
    usage.reconcile(db, builder.org.id)
    db.commit()
    print(f"- {name}: {builder.counter} employees in {time.perf_counter() - started:.1f}s")
    for line in logins:
        print(f"    {line}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--employees", type=int, default=10_000, help="employees for the main demo company")
    parser.add_argument("--rbac-only", action="store_true", help="only sync roles and permissions")
    parser.add_argument(
        "--loadtest-company",
        type=int,
        default=0,
        metavar="N",
        help="only add a separate 'loadtest' company with N employees (for load tests; existing data untouched)",
    )
    args = parser.parse_args()
    password = os.environ.get("SEED_PASSWORD", "Welcome@2026")

    with rls.system_session("seed") as db:
        sync_rbac(db.connection())
        sync_features(db)
        db.commit()
        print("- roles, permissions and feature registry synced")
        if args.rbac_only:
            return
        if args.loadtest_company:
            seed_org(
                db,
                name="Load Test Company",
                slug="loadtest",
                prefix="LDT",
                domain="loadtest.example.com",
                employees=args.loadtest_company,
                password=password,
                seed=2026,
                plan_code="enterprise",
                demo_users={RoleCode.COMPANY_ADMIN: "admin", RoleCode.EMPLOYEE: "employee"},
            )
            return
        seed_org(
            db,
            name="Acme Corporation",
            slug="acme",
            prefix="ACM",
            domain="acme.example.com",
            employees=args.employees,
            password=password,
            seed=42,
            plan_code="enterprise",
            demo_users={
                RoleCode.COMPANY_ADMIN: "admin",
                RoleCode.HR_ADMIN: "hradmin",
                RoleCode.HR_EXECUTIVE: "hrexec",
                RoleCode.MANAGER: "manager",
                RoleCode.PAYROLL_ADMIN: "payroll",
                RoleCode.FINANCE: "finance",
                RoleCode.EMPLOYEE: "employee",
            },
        )
        seed_org(
            db,
            name="Globex Industries",
            slug="globex",
            prefix="GLX",
            domain="globex.example.com",
            employees=25,
            password=password,
            seed=7,
            plan_code="foundation",
            trial=True,
            demo_users={RoleCode.COMPANY_ADMIN: "admin"},
        )
        if not get_settings().production_like:
            user, created = create_platform_owner(
                db, email="owner@platform.example.com", full_name="Platform Owner", password=password
            )
            print(f"- platform owner {user.email}: {'created' if created else 'already exists'}")
        print(f"Demo password: {password}")


if __name__ == "__main__":
    main()
