"""Real concurrency for Phase 11 (committed data, parallel requests on threads): parallel workflow
approvals settle the step exactly once, duplicate integration names are refused without errors,
concurrent first AI-settings saves get distinct versions, and parallel dashboard reads agree."""

import threading
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db import rls
from app.main import app
from app.models import (
    AiConfigVersion,
    Feature,
    IntegrationConnection,
    TenantEntitlementOverride,
    WorkflowApproval,
    WorkflowExecution,
)
from app.services import workflow_service
from tests.conftest import auth_headers


def parallel(n, call):
    barrier = threading.Barrier(n)
    results: list = [None] * n

    def worker(i):
        barrier.wait()
        results[i] = call(i)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return results


@pytest.fixture
def company(limited_tenant):
    tid = limited_tenant.membership.tenant_id
    with rls.system_session("test") as db:
        for key in ("workflows.workflow_automation", "ai.policy_assistant"):
            feature = db.scalar(select(Feature).where(Feature.key == key))
            db.add(TenantEntitlementOverride(tenant_id=tid, feature_id=feature.id, enabled=True, reason="test"))
        db.commit()
    return limited_tenant


def test_parallel_integration_creates_with_one_name(company):
    headers = auth_headers(company)
    client = TestClient(app)
    body = {"provider": "inbound", "name": "Same name"}
    codes = sorted(
        parallel(6, lambda i: client.post("/api/v1/integrations/connections", json=body, headers=headers).status_code)
    )
    assert codes == [201] + [409] * 5
    with rls.system_session("test") as db:
        n = db.scalar(
            select(func.count())
            .select_from(IntegrationConnection)
            .where(IntegrationConnection.tenant_id == company.membership.tenant_id)
        )
        assert n == 1


def test_parallel_first_ai_settings_saves_get_distinct_versions(company):
    headers = auth_headers(company)
    client = TestClient(app)
    codes = parallel(
        5,
        lambda i: (
            client.patch(
                "/api/v1/assistant/governance", json={"monthly_token_quota": 10_000 + i}, headers=headers
            ).status_code
        ),
    )
    assert codes == [200] * 5
    with rls.system_session("test") as db:
        versions = sorted(
            db.scalars(select(AiConfigVersion.version).where(AiConfigVersion.tenant_id == company.membership.tenant_id))
        )
    assert versions == [1, 2, 3, 4, 5]


def test_parallel_dashboard_reads_agree(company):
    headers = auth_headers(company)
    client = TestClient(app)
    results = parallel(8, lambda i: client.get("/api/v1/enterprise-dashboard", headers=headers))
    assert {r.status_code for r in results} == {200}
    headcounts = {
        next(
            m["value"]
            for s in r.json()["sections"]
            if s["key"] == "workforce"
            for m in s["metrics"]
            if m["key"] == "headcount"
        )
        for r in results
    }
    assert headcounts == {1}


def test_parallel_decisions_on_parallel_approvals_settle_once(company, monkeypatch):
    headers = auth_headers(company)
    client = TestClient(app)
    tid = company.membership.tenant_id
    with rls.system_session("test") as db:
        from app.models import TenantMembership  # noqa: PLC0415

        role_id = db.scalar(select(TenantMembership.role_id).where(TenantMembership.user_id == company.id))
    steps = [
        {
            "type": "approval",
            "approver": {"kind": "user", "user_id": str(company.id)},
            "additional_approvers": [{"kind": "role", "role_id": role_id}],
            "mode": "all",
            "title": "Weekly sign-off",
        },
        {"type": "audit", "note": "Signed off"},
    ]
    w = client.post(
        "/api/v1/workflows",
        json={"name": "Weekly sign-off", "trigger": "schedule.weekly", "definition": {"steps": steps}},
        headers=headers,
    ).json()
    assert client.post(f"/api/v1/workflows/{w['id']}/publish", headers=headers).status_code == 200
    monkeypatch.setattr(workflow_service, "company_today", lambda db, t: date(2026, 11, 2))
    with rls.system_session("test") as db:
        assert workflow_service._raise_schedules(db) == 1
        workflow_service.dispatch_events(db)
        workflow_service.run_executions(db)
        ids = [str(a) for a in db.scalars(select(WorkflowApproval.id).where(WorkflowApproval.tenant_id == tid))]
    assert len(ids) == 2
    codes = parallel(
        2,
        lambda i: (
            client.post(
                f"/api/v1/workflow-approvals/{ids[i]}/decision", json={"approve": True}, headers=headers
            ).status_code
        ),
    )
    assert codes == [200, 200]
    with rls.system_session("test") as db:
        ex = db.scalar(select(WorkflowExecution).where(WorkflowExecution.tenant_id == tid))
        # Both approved: the run moved on exactly once (to the audit step), not stuck waiting.
        assert ex.status == "queued" and ex.current_step == 1
        workflow_service.run_executions(db)
        db.refresh(ex)
        assert ex.status == "succeeded"
