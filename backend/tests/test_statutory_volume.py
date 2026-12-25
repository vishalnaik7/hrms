"""Statutory payroll volume (Phase 2): a calculated-mode run for 2,000 employees with PF, ESI,
Maharashtra PT and TDS, processed by the worker in its normal 200-employee batches. Prints the
elapsed time (run with -s). A sanity check of throughput on the test database, not a capacity claim."""

import os
import time
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import func, insert, select

from app.billing import usage
from app.core.config import get_settings
from app.core.permissions import RoleCode as R
from app.models import (
    Employee,
    PayrollRun,
    PayrollRunItem,
    SalaryComponentLine,
    SalaryConfiguration,
    StatutoryContribution,
)
from app.models.employee import Gender
from app.services import payroll_service
from tests.test_statutory_payroll import P, h, import_and_approve, tax_rule

# Phase 16: PAYROLL_VOLUME_EMPLOYEES=10000 (or 50000) for a larger measured run; CI keeps 2,000.
EMPLOYEES = int(os.environ.get("PAYROLL_VOLUME_EMPLOYEES", "2000"))


def test_two_thousand_employee_statutory_run(client, db, acme, monkeypatch):
    cfg = h(acme, R.PAYROLL_ADMIN)
    assert (
        client.put(
            f"{P}/settings",
            json={"currency": "INR", "statutory_mode": "calculated", "default_work_state": "MH"},
            headers=cfg,
        ).status_code
        == 200
    )
    basic = client.post(
        f"{P}/components",
        json={
            "name": "Basic",
            "code": "BASIC",
            "kind": "earning",
            "is_basic": True,
            "statutory_bases": ["pf", "esi", "pt", "lwf", "basic_da"],
        },
        headers=cfg,
    ).json()
    hra = client.post(
        f"{P}/components",
        json={
            "name": "HRA",
            "code": "HRA",
            "kind": "earning",
            "calculation": "percent_of_basic",
            "default_percent": "40",
            "statutory_bases": ["esi", "pt", "hra"],
        },
        headers=cfg,
    ).json()
    for key in ("pf-2014-09-01", "pf-2026-09-17", "esi-2019-07-01", "pt-mh-2023-04-01"):
        import_and_approve(client, acme, key)
    tax_rule(client, acme)
    # Only the bulk employees are in the run.
    for emp in acme.employees.values():
        emp.archived_at = emp.created_at
    for user in acme.users.values():
        db.get(Employee, user.membership.employee_id).archived_at = date(2024, 1, 1)
    db.flush()
    t = acme.org.id
    emp_rows, cfg_rows, line_rows = [], [], []
    for i in range(EMPLOYEES):
        eid, cid = uuid.uuid4(), uuid.uuid4()
        emp_rows.append(
            dict(
                id=eid,
                tenant_id=t,
                employee_code=f"V{i:05d}",
                first_name="Vol",
                last_name=f"Person{i}",
                work_email=f"vol{i}.{acme.org.slug}@example.com",
                date_of_joining=date(2024, 1, 15),
                employment_type="full_time",
                status="active",
                department_id=acme.departments["ENG"].id,
                designation_id=acme.designation.id,
                location_id=acme.location.id,
                annual_ctc=Decimal("600000"),
                gender=Gender.MALE if i % 2 else Gender.FEMALE,
            )
        )
        cfg_rows.append(dict(id=cid, tenant_id=t, employee_id=eid, effective_from=date(2026, 1, 1), currency="INR"))
        amount = Decimal(10000 + (i % 10) * 6000)  # 10,000 … 64,000 basic: some under the ESI and PF ceilings
        line_rows.append(
            dict(
                id=uuid.uuid4(),
                tenant_id=t,
                salary_configuration_id=cid,
                component_id=uuid.UUID(basic["id"]),
                amount=amount,
            )
        )
        line_rows.append(
            dict(
                id=uuid.uuid4(),
                tenant_id=t,
                salary_configuration_id=cid,
                component_id=uuid.UUID(hra["id"]),
                percent=Decimal(40),
            )
        )
    db.execute(insert(Employee), emp_rows)
    db.execute(insert(SalaryConfiguration), cfg_rows)
    db.execute(insert(SalaryComponentLine), line_rows)
    usage.reconcile(db, t)
    db.commit()

    period = client.post(f"{P}/periods", json={"year": 2026, "month": 4}, headers=cfg).json()
    monkeypatch.setattr(get_settings(), "payroll_sync_limit", 0)  # the worker path, in batches
    run = client.post(f"{P}/runs", json={"period_id": period["id"]}, headers=cfg).json()
    assert client.post(f"{P}/runs/{run['id']}/calculate", json={}, headers=cfg).json()["status"] == "processing"
    started = time.perf_counter()
    payroll_service.process_pending_runs(db)
    elapsed = time.perf_counter() - started
    db.expire_all()
    done = db.get(PayrollRun, uuid.UUID(run["id"]))
    print(f"\n{EMPLOYEES} employees, calculated statutory mode: {elapsed:.1f}s ({EMPLOYEES / elapsed:.0f}/s)")
    assert done.processed_count == EMPLOYEES and done.error_count == 0, done.failure_reason
    kinds = dict(
        db.execute(
            select(StatutoryContribution.kind, func.count())
            .where(StatutoryContribution.run_id == done.id)
            .group_by(StatutoryContribution.kind)
        ).all()
    )
    assert kinds["tds"] == EMPLOYEES and kinds["pf"] > 0 and kinds["esi"] > 0 and kinds["pt"] > 0
    # Employer contributions never reduce net pay.
    bad = db.scalar(
        select(func.count()).where(
            PayrollRunItem.run_id == done.id, PayrollRunItem.gross - PayrollRunItem.deductions != PayrollRunItem.net
        )
    )
    assert bad == 0
