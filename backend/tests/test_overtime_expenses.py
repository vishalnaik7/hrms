"""Overtime eligibility, claims, approval and immutable corrections; expense claims,
receipts, approvals and reimbursement (manual and through payroll)."""

from datetime import date, datetime, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import Employee, OvertimeRequest
from tests.conftest import auth_headers
from tests.test_attendance import IST, TUE, clock, ist  # noqa: F401  (fixture)
from tests.test_company_admin import png_bytes

OT = "/api/v1/overtime"
X = "/api/v1/expenses"


@pytest.fixture
def worked_late(client, acme, clock):  # noqa: F811
    """Esha worked 09:00–20:00 on Tuesday: 660 − 60 break − 480 = 120 eligible minutes."""
    h = auth_headers(acme.users[R.EMPLOYEE])
    clock(ist(TUE, 9))
    client.post("/api/v1/attendance/clock-in", headers=h)
    clock(ist(TUE, 20))
    client.post("/api/v1/attendance/clock-out", headers=h)
    clock(ist(TUE + timedelta(days=1), 10))
    return h


class TestOvertime:
    def test_eligibility_and_claim_limits(self, client, acme, worked_late):
        e = client.get(f"{OT}/eligibility", params={"work_date": "2026-03-10"}, headers=worked_late).json()
        assert e["eligible_minutes"] == 120 and e["reason"] is None
        too_much = client.post(
            OT, json={"work_date": "2026-03-10", "claimed_minutes": 150, "reason": "Release"}, headers=worked_late
        )
        assert too_much.status_code == 422 and too_much.json()["error"]["code"] == "over_eligible"
        none = client.post(
            OT, json={"work_date": "2026-03-09", "claimed_minutes": 30, "reason": "Release"}, headers=worked_late
        )
        assert none.status_code == 422 and none.json()["error"]["code"] == "not_eligible"
        ok = client.post(
            OT, json={"work_date": "2026-03-10", "claimed_minutes": 120, "reason": "Release"}, headers=worked_late
        )
        assert ok.status_code == 201
        dup = client.post(
            OT, json={"work_date": "2026-03-10", "claimed_minutes": 60, "reason": "Again"}, headers=worked_late
        )
        assert dup.status_code == 409

    def test_approval_and_superseding_correction(self, client, db, acme, worked_late):
        rid = client.post(
            OT, json={"work_date": "2026-03-10", "claimed_minutes": 120, "reason": "Release"}, headers=worked_late
        ).json()["id"]
        own = client.post(f"{OT}/{rid}/decision", json={"approve": True}, headers=worked_late)
        assert own.status_code == 403
        mgr = auth_headers(acme.users[R.MANAGER])
        r = client.post(f"{OT}/{rid}/decision", json={"approve": True, "approved_minutes": 90}, headers=mgr)
        assert r.status_code == 200 and r.json()["approved_minutes"] == 90
        assert client.post(f"{OT}/{rid}/decision", json={"approve": False}, headers=mgr).status_code == 409
        fixed = client.post(f"{OT}/{rid}/correct", json={"approved_minutes": 60, "reason": "Recount"}, headers=mgr)
        assert fixed.status_code == 200 and fixed.json()["supersedes_id"] == rid
        old = db.get(OvertimeRequest, rid)
        db.refresh(old)
        assert old.status == "superseded" and old.approved_minutes == 90  # never edited
        summary = client.get(f"{OT}/summary", params={"start": "2026-03-01", "end": "2026-03-31"}, headers=mgr).json()
        assert summary[0]["approved_minutes"] == 60

    def test_paid_overtime_cannot_be_corrected(self, client, db, acme, worked_late):
        rid = client.post(
            OT, json={"work_date": "2026-03-10", "claimed_minutes": 60, "reason": "Release"}, headers=worked_late
        ).json()["id"]
        mgr = auth_headers(acme.users[R.MANAGER])
        client.post(f"{OT}/{rid}/decision", json={"approve": True}, headers=mgr)
        from app.models import PayrollPeriod, PayrollRun

        period = PayrollPeriod(
            tenant_id=acme.org.id,
            name="March 2026",
            start_date=date(2026, 3, 1),
            end_date=date(2026, 3, 31),
            pay_date=date(2026, 3, 28),
        )
        db.add(period)
        db.flush()
        run = PayrollRun(
            tenant_id=acme.org.id, period_id=period.id, status="approved", currency="INR", calc_version="test"
        )
        db.add(run)
        db.flush()
        db.get(OvertimeRequest, rid).payroll_run_id = run.id
        db.flush()
        r = client.post(f"{OT}/{rid}/correct", json={"approved_minutes": 30, "reason": "Recount"}, headers=mgr)
        assert r.status_code == 409 and r.json()["error"]["code"] == "overtime_paid"


@pytest.fixture
def travel(client, acme):
    r = client.post(
        f"{X}/categories",
        json={"name": "Travel", "code": "TRV", "max_amount": "5000", "receipt_required_above": "500"},
        headers=auth_headers(acme.users[R.FINANCE]),
    )
    assert r.status_code == 201, r.text
    return r.json()


def draft_claim(client, user, category_id, amount="1200.50"):
    h = auth_headers(user)
    claim = client.post(f"{X}/claims", json={"title": "Client visit"}, headers=h).json()
    claim = client.post(
        f"{X}/claims/{claim['id']}/items",
        json={"category_id": category_id, "expense_date": "2026-03-05", "description": "Taxi", "amount": amount},
        headers=h,
    ).json()
    return claim


class TestExpenses:
    def test_submission_rules_and_receipts(self, client, acme, travel):
        user = acme.users[R.EMPLOYEE]
        h = auth_headers(user)
        claim = draft_claim(client, user, travel["id"])
        assert claim["number"].startswith("EXP-") and Decimal(claim["total_amount"]) == Decimal("1200.50")
        assert claim["problems"] == ["“Taxi” needs a receipt"]
        r = client.post(f"{X}/claims/{claim['id']}/submit", headers=h)
        assert r.status_code == 422 and r.json()["error"]["code"] == "claim_incomplete"
        item = claim["items"][0]["id"]
        bad = client.post(
            f"{X}/claims/{claim['id']}/items/{item}/receipt",
            files={"file": ("x.html", b"<script>alert(1)</script>", "text/html")},
            headers=h,
        )
        assert bad.status_code == 422 and bad.json()["error"]["code"] == "unsupported_file_type"
        ok = client.post(
            f"{X}/claims/{claim['id']}/items/{item}/receipt",
            files={"file": ("taxi.png", png_bytes(), "image/png")},
            headers=h,
        )
        assert ok.status_code == 200 and ok.json()["items"][0]["has_receipt"] is True
        over = client.post(
            f"{X}/claims/{claim['id']}/items",
            json={"category_id": travel["id"], "expense_date": "2026-03-06", "description": "Flight", "amount": "9000"},
            headers=h,
        ).json()
        assert any("exceeds" in p for p in over["problems"])
        client.delete(f"{X}/claims/{claim['id']}/items/{over['items'][-1]['id']}", headers=h)
        sub = client.post(f"{X}/claims/{claim['id']}/submit", headers=h)
        assert sub.status_code == 200 and sub.json()["status"] == "submitted"
        # Submitted claims cannot be edited.
        r = client.post(
            f"{X}/claims/{claim['id']}/items",
            json={"category_id": travel["id"], "expense_date": "2026-03-06", "description": "x", "amount": "1"},
            headers=h,
        )
        assert r.status_code == 409

    def test_receipt_access_is_restricted(self, client, acme, factory, travel):
        user = acme.users[R.EMPLOYEE]
        h = auth_headers(user)
        claim = draft_claim(client, user, travel["id"], amount="100")
        item = claim["items"][0]["id"]
        client.post(
            f"{X}/claims/{claim['id']}/items/{item}/receipt",
            files={"file": ("r.png", png_bytes(), "image/png")},
            headers=h,
        )
        client.post(f"{X}/claims/{claim['id']}/submit", headers=h)
        url = f"{X}/claims/{claim['id']}/items/{item}/receipt"
        assert client.get(url, headers=h).status_code == 200
        assert client.get(url, headers=auth_headers(acme.users[R.MANAGER])).status_code == 200
        outsider = factory.user(acme, R.EMPLOYEE, acme.employees["outsider"])
        assert client.get(url, headers=auth_headers(outsider)).status_code == 404

    def test_drafts_are_private(self, client, acme, travel):
        claim = draft_claim(client, acme.users[R.EMPLOYEE], travel["id"], amount="100")
        listed = client.get(f"{X}/claims", headers=auth_headers(acme.users[R.FINANCE])).json()
        assert claim["id"] not in {c["id"] for c in listed["items"]}

    def submitted(self, client, acme, travel):
        user = acme.users[R.EMPLOYEE]
        claim = draft_claim(client, user, travel["id"], amount="400")
        return client.post(f"{X}/claims/{claim['id']}/submit", headers=auth_headers(user)).json()

    def test_approval_does_not_mean_reimbursed(self, client, acme, travel):
        claim = self.submitted(client, acme, travel)
        own = client.post(
            f"{X}/claims/{claim['id']}/decision",
            json={"action": "approve"},
            headers=auth_headers(acme.users[R.EMPLOYEE]),
        )
        assert own.status_code == 403
        no_reason = client.post(
            f"{X}/claims/{claim['id']}/decision", json={"action": "reject"}, headers=auth_headers(acme.users[R.MANAGER])
        )
        assert no_reason.status_code == 422
        mgr = auth_headers(acme.users[R.MANAGER])
        assert (
            client.post(f"{X}/claims/{claim['id']}/decision", json={"action": "start_review"}, headers=mgr).json()[
                "status"
            ]
            == "under_review"
        )
        approved = client.post(f"{X}/claims/{claim['id']}/decision", json={"action": "approve"}, headers=mgr).json()
        assert approved["status"] == "approved" and approved["reimbursed_at"] is None
        fin = auth_headers(acme.users[R.FINANCE])
        r = client.post(
            f"{X}/claims/{claim['id']}/reimburse", json={"method": "manual", "status": "reimbursed"}, headers=fin
        )
        assert r.status_code == 422  # a payment reference is required
        r = client.post(
            f"{X}/claims/{claim['id']}/reimburse",
            json={"method": "manual", "status": "reimbursed", "reference": "NEFT-42"},
            headers=fin,
        )
        assert r.status_code == 200 and r.json()["status"] == "reimbursed"
        history = [h["action"] for h in client.get(f"{X}/claims/{claim['id']}/history", headers=fin).json()]
        assert history == ["submitted", "under_review", "approved", "reimbursed"]
        assert (
            client.post(
                f"{X}/claims/{claim['id']}/reimburse",
                json={"method": "manual", "status": "reimbursed", "reference": "again"},
                headers=auth_headers(acme.users[R.MANAGER]),
            ).status_code
            == 403
        )

    def test_reimbursement_through_payroll(self, client, db, acme, travel):
        claim = self.submitted(client, acme, travel)
        client.post(
            f"{X}/claims/{claim['id']}/decision",
            json={"action": "approve"},
            headers=auth_headers(acme.users[R.MANAGER]),
        )
        cfg = auth_headers(acme.users[R.PAYROLL_ADMIN])
        basic = client.post(
            "/api/v1/payroll/components",
            json={"name": "Basic", "code": "BASIC", "kind": "earning", "is_basic": True},
            headers=cfg,
        ).json()
        client.post(
            "/api/v1/payroll/salaries",
            json={
                "employee_id": str(acme.employees["me"].id),
                "effective_from": "2026-01-01",
                "lines": [{"component_id": basic["id"], "amount": "31000"}],
            },
            headers=cfg,
        )
        period = client.post("/api/v1/payroll/periods", json={"year": 2026, "month": 3}, headers=cfg).json()
        fin = auth_headers(acme.users[R.FINANCE])
        r = client.post(
            f"{X}/claims/{claim['id']}/reimburse", json={"method": "payroll", "period_id": period["id"]}, headers=fin
        )
        assert r.status_code == 200 and r.json()["reimburse_via_payroll"] is True
        assert r.json()["status"] == "approved"
        # Only Esha remains in scope so the run calculates cleanly.
        for key, emp in acme.employees.items():
            if key != "me":
                emp.archived_at = emp.created_at
        for role, u in acme.users.items():
            if role != R.EMPLOYEE:
                db.get(Employee, u.membership.employee_id).archived_at = datetime.now(IST)
        db.flush()
        run = client.post("/api/v1/payroll/runs", json={"period_id": period["id"]}, headers=cfg).json()
        run = client.post(f"/api/v1/payroll/runs/{run['id']}/calculate", json={}, headers=cfg).json()
        assert Decimal(run["total_net"]) == Decimal("31400.00")
        client.post(
            f"/api/v1/payroll/periods/{period['id']}/statutory",
            json={"external": True, "note": "Handled by our external accountants."},
            headers=cfg,
        )
        assert client.post(f"/api/v1/payroll/runs/{run['id']}/approve", json={}, headers=fin).status_code == 200
        state = client.get(f"{X}/claims/{claim['id']}", headers=fin).json()
        assert state["status"] == "reimbursement_processing"
        client.post(
            f"/api/v1/payroll/runs/{run['id']}/payments", json={"status": "paid", "reference": "BATCH-7"}, headers=cfg
        )
        state = client.get(f"{X}/claims/{claim['id']}", headers=fin).json()
        assert state["status"] == "reimbursed" and "BATCH-7" in state["reimbursement_reference"]

    def test_tenant_isolation(self, client, acme, globex, travel):
        claim = self.submitted(client, acme, travel)
        other = auth_headers(globex.users[R.COMPANY_ADMIN])
        assert client.get(f"{X}/claims/{claim['id']}", headers=other).status_code == 404
        assert (
            client.post(f"{X}/claims/{claim['id']}/decision", json={"action": "approve"}, headers=other).status_code
            == 404
        )


def test_overtime_rows_are_tenant_scoped(db, acme, globex):
    assert db.scalars(select(OvertimeRequest).where(OvertimeRequest.tenant_id == globex.org.id)).all() == []
