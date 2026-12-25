"""Subscription lifecycle: trials, checkout, upgrades, downgrades, cancellation, jobs, platform actions."""

from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from sqlalchemy import func, select, update

from app.billing import jobs
from app.core.config import get_settings
from app.core.permissions import RoleCode
from app.models import (
    AuditLog,
    Invoice,
    Subscription,
    SubscriptionEvent,
    SubscriptionItem,
    UsageCounter,
)
from tests.conftest import APEX_HOST, auth_headers

SUB = "/api/v1/company/subscription"


@pytest.fixture
def trial_co(factory):
    fx = factory.org("trialco", plan="foundation", trial=True)
    factory.user(fx, RoleCode.COMPANY_ADMIN)
    return fx


def admin(fx):
    return auth_headers(fx.users[RoleCode.COMPANY_ADMIN])


def ref_from(url: str) -> str:
    return parse_qs(urlparse(url).query)["ref"][0]


def pay(client, fx, url: str, outcome: str = "succeeded"):
    r = client.post(f"{SUB}/simulated-checkout/{ref_from(url)}", json={"outcome": outcome}, headers=admin(fx))
    assert r.status_code == 200, r.text
    return r.json()


def sub_row(db, fx) -> Subscription:
    db.expire_all()
    return db.scalar(select(Subscription).where(Subscription.tenant_id == fx.org.id))


def subscribe(client, fx, plan="foundation"):
    r = client.post(f"{SUB}/checkout", json={"plan_code": plan}, headers=admin(fx))
    assert r.status_code == 200, r.text
    pay(client, fx, r.json()["checkout_url"])


def test_registration_starts_a_trial_on_the_default_plan(client, db):
    body = {
        "company": {
            "name": "Trial Co",
            "subdomain": "trialreg",
            "business_email": "a@trialreg.example.com",
            "country": "IN",
            "timezone": "Asia/Kolkata",
        },
        "admin": {
            "full_name": "Tia Admin",
            "email": "tia@trialreg.example.com",
            "password": "Str0ngPassw0rd",
            "confirm_password": "Str0ngPassw0rd",
        },
    }
    tenant_id = client.post("/api/v1/auth/register-company", json=body, headers=APEX_HOST).json()["tenant_id"]
    sub = db.scalar(select(Subscription).where(Subscription.tenant_id == tenant_id))
    assert sub.status == "trialing" and sub.billing_mode == "provider"
    assert sub.plan_version.plan.code == get_settings().default_trial_plan_code
    assert 13 <= (sub.trial_ends_at - datetime.now(UTC)).days <= 14
    assert db.scalar(select(UsageCounter.quantity).where(UsageCounter.tenant_id == sub.tenant_id)) == 0


def test_company_admin_sees_subscription_and_usage(client, trial_co):
    body = client.get(SUB, headers=admin(trial_co)).json()
    assert body["status"] == "trialing" and body["access"] == "full"
    assert body["plan"]["code"] == "foundation" and body["simulated_billing"] is True
    assert "end of the current billing period" in body["cancellation_policy"]
    usage = {u["key"]: u for u in client.get(f"{SUB}/usage", headers=admin(trial_co)).json()}
    assert usage["employees"]["limit"] == 100 and usage["employees"]["used"] == 1
    assert usage["admins"]["used"] == 1 and usage["storage_mb"]["enforced"] is False


def test_switching_plan_during_trial_is_free_and_immediate(client, db, trial_co):
    preview = client.get(f"{SUB}/preview", params={"plan_code": "strength"}, headers=admin(trial_co)).json()
    assert preview["action"] == "immediate" and preview["total_minor"] == 0
    r = client.post(f"{SUB}/change-plan", json={"plan_code": "strength"}, headers=admin(trial_co)).json()
    assert r["action"] == "applied" and r["subscription"]["plan"]["code"] == "strength"
    assert r["subscription"]["status"] == "trialing"
    assert db.scalar(select(func.count()).select_from(Invoice).where(Invoice.tenant_id == trial_co.org.id)) == 0


def test_checkout_converts_trial_after_verified_payment(client, db, trial_co):
    r = client.post(f"{SUB}/checkout", json={"plan_code": "foundation"}, headers=admin(trial_co))
    body = r.json()
    assert body["action"] == "checkout" and "Simulated" in body["message"]
    assert "/billing/simulated-checkout?ref=pay_" in body["checkout_url"]
    # Nothing changes until the provider confirms payment.
    assert sub_row(db, trial_co).status == "trialing"
    invoice = db.get(Invoice, body["invoice_id"])
    assert invoice.status == "open" and invoice.total_minor == 499900 and invoice.is_simulated
    assert invoice.number.startswith(f"INV-{datetime.now(UTC).year}-")

    pay(client, trial_co, body["checkout_url"])
    sub = sub_row(db, trial_co)
    assert sub.status == "active" and sub.billing_mode == "provider" and sub.trial_ends_at is None
    assert sub.current_period_end - sub.current_period_start >= timedelta(days=28)
    db.refresh(invoice)
    assert invoice.status == "paid" and invoice.amount_paid_minor == 499900
    types = list(db.scalars(select(SubscriptionEvent.event_type).where(SubscriptionEvent.subscription_id == sub.id)))
    assert {"checkout_started", "activate", "payment_succeeded"} <= set(types)
    invoices = client.get(f"{SUB}/invoices", headers=admin(trial_co)).json()
    assert invoices["items"][0]["payment_status"] == "succeeded" and invoices["items"][0]["is_simulated"]


def test_failed_checkout_changes_nothing(client, db, trial_co):
    r = client.post(f"{SUB}/checkout", json={"plan_code": "growth"}, headers=admin(trial_co)).json()
    pay(client, trial_co, r["checkout_url"], "failed")
    sub = sub_row(db, trial_co)
    assert sub.status == "trialing" and sub.plan_version.plan.code == "foundation"
    assert db.get(Invoice, r["invoice_id"]).status == "void"


def test_upgrade_credits_unused_time_and_applies_after_payment(client, db, trial_co):
    subscribe(client, trial_co, "foundation")
    sub = sub_row(db, trial_co)
    # Halfway through the period.
    db.execute(
        update(Subscription)
        .where(Subscription.id == sub.id)
        .values(
            current_period_start=datetime.now(UTC) - timedelta(days=15),
            current_period_end=datetime.now(UTC) + timedelta(days=15),
        )
    )
    preview = client.get(f"{SUB}/preview", params={"plan_code": "growth"}, headers=admin(trial_co)).json()
    assert preview["direction"] == "upgrade" and preview["action"] == "checkout"
    charge, credit = preview["lines"][0]["amount_minor"], preview["lines"][1]["amount_minor"]
    assert charge == 1999900 and -250000 <= credit <= -249900  # half of 4,999.00
    assert preview["total_minor"] == charge + credit

    r = client.post(f"{SUB}/change-plan", json={"plan_code": "growth"}, headers=admin(trial_co)).json()
    assert r["action"] == "checkout"
    assert sub_row(db, trial_co).plan_version.plan.code == "foundation"
    pay(client, trial_co, r["checkout_url"])
    sub = sub_row(db, trial_co)
    assert sub.plan_version.plan.code == "growth" and sub.status == "active"
    items = db.scalars(select(SubscriptionItem).where(SubscriptionItem.subscription_id == sub.id)).all()
    # Foundation (trial, then paid on the same item) and Growth; only Growth is live.
    assert sum(1 for i in items if i.ended_at is None) == 1 and len(items) == 2


def test_downgrade_is_scheduled_then_applied_at_renewal(client, db, trial_co):
    subscribe(client, trial_co, "strength")
    r = client.post(f"{SUB}/change-plan", json={"plan_code": "foundation"}, headers=admin(trial_co)).json()
    assert r["action"] == "scheduled" and r["subscription"]["pending_plan"]["code"] == "foundation"
    assert r["subscription"]["plan"]["code"] == "strength"

    sub = sub_row(db, trial_co)
    report = jobs.run_due(db, now=sub.current_period_end + timedelta(minutes=1))
    assert report.downgrades_applied == 1 and report.renewal_invoices == 1
    sub = sub_row(db, trial_co)
    assert sub.plan_version.plan.code == "foundation" and sub.pending_plan_version_id is None
    renewal = db.scalar(select(Invoice).where(Invoice.tenant_id == trial_co.org.id, Invoice.purpose == "renewal"))
    assert renewal.total_minor == 499900 and renewal.status == "paid"  # simulated renewal succeeded
    assert sub.status == "active"


def test_downgrade_below_current_usage_needs_acknowledgement(client, db, trial_co):
    subscribe(client, trial_co, "strength")
    db.execute(update(UsageCounter).where(UsageCounter.tenant_id == trial_co.org.id).values(quantity=150))
    r = client.post(f"{SUB}/change-plan", json={"plan_code": "foundation"}, headers=admin(trial_co))
    assert r.status_code == 409 and r.json()["error"]["code"] == "over_limit"
    assert r.json()["error"]["details"] == [{"key": "employees", "used": 150, "limit": 100}]
    ok = client.post(
        f"{SUB}/change-plan", json={"plan_code": "foundation", "acknowledge_over_limit": True}, headers=admin(trial_co)
    )
    assert ok.status_code == 200 and ok.json()["action"] == "scheduled"


def test_cancel_at_period_end_and_resume(client, db, trial_co):
    subscribe(client, trial_co)
    r = client.post(f"{SUB}/cancel", json={"at_period_end": True}, headers=admin(trial_co)).json()
    assert r["subscription"]["status"] == "cancel_at_period_end" and r["subscription"]["access"] == "full"
    assert client.post(f"{SUB}/resume", headers=admin(trial_co)).json()["subscription"]["status"] == "active"
    client.post(f"{SUB}/cancel", json={"at_period_end": True}, headers=admin(trial_co))
    sub = sub_row(db, trial_co)
    report = jobs.run_due(db, now=sub.current_period_end + timedelta(seconds=1))
    assert report.cancelled == 1 and sub_row(db, trial_co).status == "cancelled"
    assert (
        db.scalar(
            select(func.count())
            .select_from(Invoice)
            .where(Invoice.purpose == "renewal", Invoice.tenant_id == trial_co.org.id)
        )
        == 0
    )


def test_cancelled_company_keeps_read_only_access(client, trial_co):
    client.post(f"{SUB}/cancel", json={"at_period_end": False}, headers=admin(trial_co))
    h = admin(trial_co)
    assert client.get("/api/v1/employees", headers=h).status_code == 200
    r = client.post(
        "/api/v1/employees",
        headers=h,
        json={
            "employee_code": "RO1",
            "first_name": "Read",
            "last_name": "Only",
            "work_email": "ro@example.com",
            "date_of_joining": "2026-01-01",
        },
    )
    assert r.status_code == 403 and r.json()["error"]["details"]["reason"] == "SUBSCRIPTION_INACTIVE"
    # The subscription page is always reachable so the admin can pay.
    assert client.get(SUB, headers=h).json()["status"] == "cancelled"


def test_lapsed_subscription_restarts_through_checkout(client, db, trial_co):
    client.post(f"{SUB}/cancel", json={"at_period_end": False}, headers=admin(trial_co))
    preview = client.get(f"{SUB}/preview", params={"plan_code": "foundation"}, headers=admin(trial_co)).json()
    assert preview["direction"] == "new" and preview["action"] == "checkout"
    subscribe(client, trial_co, "foundation")
    assert sub_row(db, trial_co).status == "active"


def test_idempotency_keys_prevent_duplicate_changes(client, db, trial_co):
    subscribe(client, trial_co, "strength")
    h = {**admin(trial_co), "Idempotency-Key": "downgrade-1"}
    first = client.post(f"{SUB}/change-plan", json={"plan_code": "foundation"}, headers=h)
    second = client.post(f"{SUB}/change-plan", json={"plan_code": "foundation"}, headers=h)
    assert first.status_code == second.status_code == 200
    sub = sub_row(db, trial_co)
    assert (
        db.scalar(
            select(func.count())
            .select_from(SubscriptionEvent)
            .where(SubscriptionEvent.subscription_id == sub.id, SubscriptionEvent.event_type == "plan_change_scheduled")
        )
        == 1
    )

    hk = {**admin(trial_co), "Idempotency-Key": "upgrade-1"}
    a = client.post(f"{SUB}/change-plan", json={"plan_code": "growth"}, headers=hk).json()
    b = client.post(f"{SUB}/change-plan", json={"plan_code": "growth"}, headers=hk).json()
    assert a["invoice_id"] == b["invoice_id"]
    assert (
        db.scalar(
            select(func.count())
            .select_from(Invoice)
            .where(Invoice.tenant_id == trial_co.org.id, Invoice.purpose == "checkout")
        )
        == 2
    )  # strength + growth


def test_manually_billed_companies_cannot_self_serve(client, acme):
    h = auth_headers(acme.users[RoleCode.COMPANY_ADMIN])
    r = client.post(f"{SUB}/change-plan", json={"plan_code": "growth"}, headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "managed_subscription"
    assert client.post(f"{SUB}/cancel", json={}, headers=h).status_code == 409


def test_addons_are_not_self_service(client, trial_co):
    r = client.post(f"{SUB}/change-plan", json={"plan_code": "recruitment-pro"}, headers=admin(trial_co))
    assert r.status_code == 409 and r.json()["error"]["code"] == "addon_not_self_service"


def test_private_and_archived_plans_cannot_be_bought(client, trial_co):
    r = client.post(f"{SUB}/checkout", json={"plan_code": "enterprise"}, headers=admin(trial_co))
    assert r.status_code == 404


class TestJobs:
    def test_trial_expires_unpaid(self, client, db, trial_co):
        sub = sub_row(db, trial_co)
        report = jobs.run_due(db, now=sub.trial_ends_at + timedelta(seconds=1))
        assert report.trials_expired == 1
        assert sub_row(db, trial_co).status == "expired"
        assert client.get("/api/v1/employees", headers=admin(trial_co)).status_code == 200  # read-only

    def test_failed_renewal_then_grace_then_expiry(self, client, db, trial_co, monkeypatch):
        subscribe(client, trial_co)
        monkeypatch.setattr(get_settings(), "mock_renewal_outcome", "failed")
        sub = sub_row(db, trial_co)
        t = sub.current_period_end + timedelta(minutes=1)
        jobs.run_due(db, now=t)
        sub = sub_row(db, trial_co)
        assert sub.status == "past_due" and sub.past_due_since is not None
        assert client.get(SUB, headers=admin(trial_co)).json()["access"] == "full"

        # Re-running the job in the same period does not issue a second renewal invoice.
        jobs.run_due(db, now=t + timedelta(minutes=5))
        assert (
            db.scalar(
                select(func.count())
                .select_from(Invoice)
                .where(Invoice.tenant_id == trial_co.org.id, Invoice.purpose == "renewal")
            )
            == 1
        )

        t2 = sub.past_due_since + timedelta(days=get_settings().past_due_days, seconds=1)
        assert jobs.run_due(db, now=t2).entered_grace == 1
        sub = sub_row(db, trial_co)
        assert sub.status == "grace_period" and client.get(SUB, headers=admin(trial_co)).json()["access"] == "read_only"

        assert jobs.run_due(db, now=sub.grace_ends_at + timedelta(seconds=1)).expired == 1
        assert sub_row(db, trial_co).status == "expired"

    def test_payment_during_past_due_restores_active(self, client, db, trial_co, monkeypatch):
        subscribe(client, trial_co)
        monkeypatch.setattr(get_settings(), "mock_renewal_outcome", "failed")
        jobs.run_due(db, now=sub_row(db, trial_co).current_period_end + timedelta(minutes=1))
        assert sub_row(db, trial_co).status == "past_due"
        subscribe(client, trial_co, "foundation")
        assert sub_row(db, trial_co).status == "active"

    def test_job_is_safe_to_rerun(self, db, trial_co):
        sub = sub_row(db, trial_co)
        later = sub.trial_ends_at + timedelta(seconds=1)
        jobs.run_due(db, now=later)
        again = jobs.run_due(db, now=later)
        assert again.trials_expired == 0 and not again.errors


class TestPlatformActions:
    def url(self, db, fx, action=""):
        return f"/api/v1/platform/subscriptions/{sub_row(db, fx).id}{action}"

    def test_list_detail_and_overview(self, client, db, owner, trial_co, acme):
        h = auth_headers(owner)
        rows = client.get("/api/v1/platform/subscriptions", params={"q": trial_co.org.slug}, headers=h).json()
        assert rows["total"] == 1 and rows["items"][0]["status"] == "trialing"
        detail = client.get(self.url(db, trial_co), headers=h).json()
        assert detail["tenant_slug"] == trial_co.org.slug and detail["events"][0]["event_type"] == "start_trial"
        overview = client.get("/api/v1/platform/billing/overview", headers=h).json()
        assert overview["by_status"]["trialing"] >= 1 and overview["simulated_billing"] is True

    def test_revenue_excludes_trials_and_simulated_payments(self, client, owner, trial_co):
        subscribe(client, trial_co)
        overview = client.get("/api/v1/platform/billing/overview", headers=auth_headers(owner)).json()
        assert overview["mrr_estimate"] == [] and overview["collected_30d"] == []
        assert {"currency": "INR", "amount_minor": 499900} in overview["simulated_collected_30d"]

    def test_manual_plan_change_requires_reason_and_is_audited(self, client, db, owner, trial_co):
        h = auth_headers(owner)
        growth = client.get("/api/v1/platform/plans", headers=h).json()
        version_id = next(p for p in growth if p["code"] == "growth")["current_version"]["id"]
        assert (
            client.post(
                self.url(db, trial_co, "/change-plan"), json={"plan_version_id": version_id}, headers=h
            ).status_code
            == 422
        )
        r = client.post(
            self.url(db, trial_co, "/change-plan"),
            json={"plan_version_id": version_id, "reason": "Sales agreement #42", "billing_mode": "manual"},
            headers=h,
        )
        assert r.status_code == 200 and r.json()["plan"]["code"] == "growth" and r.json()["billing_mode"] == "manual"
        log = db.scalar(select(AuditLog).where(AuditLog.action == "subscription.plan_changed"))
        assert log.tenant_id is None and log.actor_user_id == owner.id and log.meta["reason"] == "Sales agreement #42"

    def test_suspension_blocks_features_but_not_billing_pages(self, client, db, owner, trial_co):
        h = auth_headers(owner)
        r = client.post(self.url(db, trial_co, "/suspend"), json={"reason": "Fraud review"}, headers=h)
        assert r.json()["status"] == "suspended" and r.json()["access"] == "none"
        ah = admin(trial_co)
        denied = client.get("/api/v1/employees", headers=ah)
        assert denied.status_code == 403 and denied.json()["error"]["details"]["reason"] == "SUBSCRIPTION_INACTIVE"
        assert client.get(SUB, headers=ah).status_code == 200
        assert client.post(f"{SUB}/checkout", json={"plan_code": "foundation"}, headers=ah).status_code == 409
        back = client.post(self.url(db, trial_co, "/unsuspend"), json={"reason": "Review cleared"}, headers=h).json()
        assert back["status"] == "trialing"
        assert client.get("/api/v1/employees", headers=ah).status_code == 200

    def test_reactivate_cancelled_and_invalid_transitions(self, client, db, owner, trial_co):
        h = auth_headers(owner)
        assert (
            client.post(
                self.url(db, trial_co, "/reactivate"), json={"reason": "Not cancelled yet"}, headers=h
            ).status_code
            == 409
        )
        client.post(self.url(db, trial_co, "/cancel"), json={"reason": "Customer asked"}, headers=h)
        r = client.post(self.url(db, trial_co, "/reactivate"), json={"reason": "Customer returned"}, headers=h).json()
        assert r["status"] == "active" and r["billing_mode"] == "manual"

    def test_extend_trial_policy(self, client, db, owner, trial_co):
        h = auth_headers(owner)
        before = sub_row(db, trial_co).trial_ends_at
        r = client.post(
            self.url(db, trial_co, "/extend-trial"), json={"days": 7, "reason": "Evaluation"}, headers=h
        ).json()
        assert datetime.fromisoformat(r["trial_ends_at"]) == before + timedelta(days=7)
        too_long = client.post(
            self.url(db, trial_co, "/extend-trial"), json={"days": 90, "reason": "Too long"}, headers=h
        )
        assert too_long.status_code == 422

    def test_notes_and_idempotent_platform_actions(self, client, db, owner, trial_co):
        h = auth_headers(owner)
        detail = client.post(self.url(db, trial_co, "/notes"), json={"note": "Called the customer"}, headers=h).json()
        assert detail["events"][0]["event_type"] == "note" and detail["events"][0]["reason"] == "Called the customer"
        hk = {**h, "Idempotency-Key": "suspend-1"}
        client.post(self.url(db, trial_co, "/suspend"), json={"reason": "Review"}, headers=hk)
        again = client.post(self.url(db, trial_co, "/suspend"), json={"reason": "Review"}, headers=hk)
        assert again.status_code == 200  # replay returns the result instead of an invalid-transition error
