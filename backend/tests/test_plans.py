"""Plan catalogue: creation, versioning, publication, archiving, visibility, validation."""

import pytest
from sqlalchemy import select

from app.core.permissions import RoleCode
from app.models import AuditLog, SubscriptionItem
from tests.conftest import APEX_HOST, auth_headers

PLANS = "/api/v1/platform/plans"


def new_plan(**over):
    body = {
        "code": "starter-x",
        "name": "Starter X",
        "description": "Test plan",
        "category": "hrms",
        "billing_interval": "monthly",
        "currency": "USD",
        "price_minor": 4900,
        "trial_days": 7,
        "employee_limit": 25,
        "admin_limit": 2,
        "user_limit": 30,
        "is_public": True,
        "features": [{"feature_key": "core.employee_directory"}, {"feature_key": "core.org_structure"}],
    }
    body.update(over)
    return body


def public_codes(client):
    return {p["code"] for p in client.get("/api/v1/plans", headers=APEX_HOST).json()}


def test_seeded_catalogue_is_public_except_enterprise(client):
    plans = client.get("/api/v1/plans", headers=APEX_HOST).json()
    codes = [p["code"] for p in plans]
    assert codes[:3] == ["foundation", "strength", "growth"]
    assert {"recruitment-pro", "recruitment-advanced", "pm-basic", "pm-pro", "pm-advanced"} <= set(codes)
    assert "enterprise" not in codes
    foundation = plans[0]
    assert foundation["price_minor"] == 499900 and foundation["currency"] == "INR"
    assert isinstance(foundation["price_minor"], int)
    assert "core.employee_directory" in {f["key"] for f in foundation["features"]}


def test_create_draft_is_not_public_until_published(client, owner, db):
    h = auth_headers(owner)
    r = client.post(PLANS, json=new_plan(), headers=h)
    assert r.status_code == 201, r.text
    plan = r.json()
    assert plan["status"] == "draft" and plan["current_version"] is None and plan["has_draft"]
    assert "starter-x" not in public_codes(client)

    published = client.post(f"{PLANS}/{plan['id']}/publish", headers=h).json()
    assert published["status"] == "active" and published["current_version"]["version"] == 1
    assert published["current_version"]["status"] == "published"
    assert "starter-x" in public_codes(client)
    log = db.scalar(select(AuditLog).where(AuditLog.action == "platform.plan_published"))
    assert log.tenant_id is None and log.meta["price"]["to"] == 4900


def test_editing_published_plan_creates_a_new_version_and_preserves_subscribers(client, owner, factory, db):
    h = auth_headers(owner)
    plan = client.post(PLANS, json=new_plan(), headers=h).json()
    plan = client.post(f"{PLANS}/{plan['id']}/publish", headers=h).json()
    v1 = plan["current_version"]["id"]
    customer = factory.org("custx", plan="starter-x", trial=True)

    edited = client.patch(f"{PLANS}/{plan['id']}", json={"price_minor": 5900, "name": "Starter X+"}, headers=h).json()
    assert edited["name"] == "Starter X+"  # catalogue fields apply at once
    assert edited["current_version"]["price_minor"] == 4900  # terms wait for publish
    assert edited["has_draft"]
    draft = next(v for v in edited["versions"] if v["status"] == "draft")
    assert draft["version"] == 2 and draft["price_minor"] == 5900
    assert {f["key"] for f in draft["features"]} == {"core.employee_directory", "core.org_structure"}

    after = client.post(f"{PLANS}/{plan['id']}/publish", headers=h).json()
    assert after["current_version"]["version"] == 2
    statuses = {v["version"]: v["status"] for v in after["versions"]}
    assert statuses == {1: "superseded", 2: "published"}
    # The existing customer keeps version 1 and its agreed price.
    item = db.scalar(
        select(SubscriptionItem).where(SubscriptionItem.ended_at.is_(None), SubscriptionItem.plan_version_id == v1)
    )
    assert item is not None and item.unit_price_minor == 4900
    sub = client.get(
        "/api/v1/company/subscription", headers=auth_headers(factory.user(customer, RoleCode.COMPANY_ADMIN))
    ).json()
    assert sub["plan"]["version"] == 1 and sub["plan"]["price_minor"] == 4900


def test_published_versions_are_immutable(client, owner):
    h = auth_headers(owner)
    plan = client.post(
        f"{PLANS}/{client.post(PLANS, json=new_plan(), headers=h).json()['id']}/publish", headers=h
    ).json()
    r = client.patch(
        f"/api/v1/platform/plan-versions/{plan['current_version']['id']}/features",
        json={"features": [{"feature_key": "ai.hr_assistant"}]},
        headers=h,
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "version_immutable"


def test_draft_feature_mapping(client, owner):
    h = auth_headers(owner)
    plan = client.post(PLANS, json=new_plan(), headers=h).json()
    draft_id = plan["versions"][0]["id"]
    r = client.patch(
        f"/api/v1/platform/plan-versions/{draft_id}/features",
        json={
            "features": [
                {"feature_key": "ai.hr_assistant", "limit_value": 500},
                {"feature_key": "core.employee_directory"},
            ]
        },
        headers=h,
    )
    assert r.status_code == 200
    features = {f["key"]: f["limit_value"] for f in r.json()["versions"][0]["features"]}
    assert features == {"ai.hr_assistant": 500, "core.employee_directory": None}
    bad = client.patch(
        f"/api/v1/platform/plan-versions/{draft_id}/features",
        json={"features": [{"feature_key": "made.up"}]},
        headers=h,
    )
    assert bad.status_code == 422


def test_archiving_keeps_subscribers_and_hides_plan(client, owner, factory, db):
    h = auth_headers(owner)
    plan = client.post(
        f"{PLANS}/{client.post(PLANS, json=new_plan(), headers=h).json()['id']}/publish", headers=h
    ).json()
    factory.org("keepme", plan="starter-x", trial=True)
    archived = client.post(f"{PLANS}/{plan['id']}/archive", headers=h).json()
    assert archived["status"] == "archived" and not archived["is_public"]
    assert archived["subscriber_count"] == 1
    assert "starter-x" not in public_codes(client)
    assert client.patch(f"{PLANS}/{plan['id']}", json={"name": "Nope"}, headers=h).status_code == 409
    assert client.post(f"{PLANS}/{plan['id']}/publish", headers=h).status_code == 409
    assert (
        db.scalar(select(AuditLog).where(AuditLog.action == "platform.plan_archived")).meta["existing_subscribers_kept"]
        == 1
    )


@pytest.mark.parametrize(
    "override,field",
    [
        ({"price_minor": -1}, "price_minor"),
        ({"price_minor": 1.5}, "price_minor"),
        ({"price_minor": 10**13}, "price_minor"),
        ({"currency": "inr"}, "currency"),
        ({"currency": "RUPEE"}, "currency"),
        ({"code": "Bad Code"}, "code"),
        ({"billing_interval": "weekly"}, "billing_interval"),
        ({"trial_days": 400}, "trial_days"),
        ({"employee_limit": -5}, "employee_limit"),
        ({"admin_limit": 0}, "admin_limit"),
        ({"admin_limit": 50, "user_limit": 10}, ""),
        ({"billing_interval": "one_time", "trial_days": 7}, ""),
        (
            {"features": [{"feature_key": "core.employee_directory"}, {"feature_key": "core.employee_directory"}]},
            "features",
        ),
    ],
)
def test_invalid_plans_are_rejected(client, owner, override, field):
    r = client.post(PLANS, json=new_plan(**override), headers=auth_headers(owner))
    assert r.status_code == 422
    assert field in {d["field"] for d in r.json()["error"]["details"]}


def test_duplicate_code_and_publish_without_features(client, owner):
    h = auth_headers(owner)
    assert client.post(PLANS, json=new_plan(code="foundation"), headers=h).status_code == 409
    r = client.post(PLANS, json=new_plan(code="empty-plan", features=[]), headers=h)
    assert r.status_code == 201, r.text
    empty = r.json()
    r = client.post(f"{PLANS}/{empty['id']}/publish", headers=h)
    assert r.status_code == 422


def test_unknown_feature_on_create(client, owner):
    r = client.post(PLANS, json=new_plan(features=[{"feature_key": "nope.nope"}]), headers=auth_headers(owner))
    assert r.status_code == 422


def test_feature_matrix_lists_registry_with_plans(client, owner):
    rows = {r["key"]: r for r in client.get("/api/v1/platform/features", headers=auth_headers(owner)).json()}
    assert rows["core.employee_directory"]["implemented"] is True
    assert rows["payroll.payroll_processing"]["implemented"] is True
    assert rows["payroll.tax_management"]["implemented"] is True  # Phase 2
    assert rows["projects.resource_planning"]["implemented"] is False
    assert "foundation" in rows["payroll.payroll_processing"]["included_in"]
    assert "foundation" in rows["attendance.time_tracking"]["included_in"]
    assert rows["recruitment.candidate_management"]["included_in"] == ["recruitment-pro", "recruitment-advanced"]


@pytest.mark.parametrize("role", [RoleCode.COMPANY_ADMIN, RoleCode.EMPLOYEE])
def test_company_users_cannot_manage_plans(client, acme, role):
    for host in (acme.host, {"Host": "admin.localhost"}):
        h = auth_headers(acme.users[role], host=host)
        assert client.post(PLANS, json=new_plan(), headers=h).status_code in (401, 404)
        assert client.get("/api/v1/platform/features", headers=h).status_code in (401, 404)
