"""Real concurrency (committed data, parallel requests): duplicate clock-ins and duplicate
payroll runs for one period are prevented by locks and constraints, not by timing."""

import threading

from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import rls
from app.main import app
from app.models import AttendancePunch, PayrollRun
from tests.conftest import auth_headers


def parallel(n, call):
    barrier = threading.Barrier(n)
    results: list[int] = [0] * n

    def worker(i):
        barrier.wait()
        results[i] = call().status_code

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return sorted(results)


def test_parallel_clock_ins_record_one_punch(limited_tenant):
    headers = auth_headers(limited_tenant)
    client = TestClient(app)
    results = parallel(6, lambda: client.post("/api/v1/attendance/clock-in", headers=headers))
    assert results == [200] + [409] * 5
    with rls.system_session("test") as db:
        count = db.scalar(
            select(func.count())
            .select_from(AttendancePunch)
            .where(AttendancePunch.tenant_id == limited_tenant.membership.tenant_id)
        )
        assert count == 1


def test_parallel_payroll_runs_for_one_period(limited_tenant):
    headers = auth_headers(limited_tenant)
    client = TestClient(app)
    period = client.post("/api/v1/payroll/periods", json={"year": 2026, "month": 2}, headers=headers)
    assert period.status_code == 201, period.text
    pid = period.json()["id"]
    results = parallel(6, lambda: client.post("/api/v1/payroll/runs", json={"period_id": pid}, headers=headers))
    assert results == [201] + [409] * 5
    with rls.system_session("test") as db:
        assert db.scalar(select(func.count()).select_from(PayrollRun).where(PayrollRun.period_id == pid)) == 1
