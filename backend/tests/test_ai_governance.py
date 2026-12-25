"""AI governance (Phase 11, increment 5): feature switches enforced on the backend, monthly token
quota, versioned configuration with prompt fingerprints (no prompt text), monitoring from request
metadata (failure rate, latency percentiles, tokens), cost only from administrator-entered prices,
permissions and tenant isolation. No secret ever appears in a response."""

# ruff: noqa: F811
from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import AiConfigVersion, AiRequest, AuditLog
from app.services import assistant_service
from tests.conftest import auth_headers
from tests.test_assistant import LEAVE, URL, add, ai_on, ask, h, provider  # noqa: F401

GOV = f"{URL}/governance"


def test_permissions_and_no_secrets(client, ai_on, provider):
    assert client.get(GOV, headers=h(ai_on, R.EMPLOYEE)).status_code == 403
    assert client.patch(GOV, json={"monthly_token_quota": 5000}, headers=h(ai_on, R.EMPLOYEE)).status_code == 403
    body = client.get(GOV, headers=h(ai_on, R.HR_ADMIN))
    assert body.status_code == 200
    assert "test-key" not in body.text and "You answer employees" not in body.text  # no key, no prompt text
    g = body.json()
    assert g["provider"]["configured"] is True
    assert set(g["prompt_versions"]) == {"policy-v1", "assistant-v1", "drafts-v1"}  # drafts: Phase 14
    assert all(len(v) == 12 for v in g["prompt_versions"].values())
    assert g["estimated_cost"] is None  # no prices entered: no cost is invented


def test_metrics_cost_and_versioned_changes(client, db, ai_on, provider):
    add(client, ai_on, "Leave policy", LEAVE)
    assert (
        ask(client, ai_on, "How many days of annual leave do full-time employees get?").json()["status"] == "answered"
    )
    db.add(AiRequest(tenant_id=ai_on.org.id, kind="policy_question", status="error_timeout", sources=1, latency_ms=900))
    db.commit()
    r = client.patch(
        GOV,
        json={"input_price_per_mtok": "3.0000", "output_price_per_mtok": "15.0000", "price_currency": "USD"},
        headers=h(ai_on, R.HR_ADMIN),
    )
    assert r.status_code == 200, r.text
    g = r.json()
    assert (g["requests"], g["failed"], g["failure_rate"]) == (2, 1, 50.0), g["by_outcome"]
    assert g["tokens"] == {"input": 120, "output": 30}
    # (120 * 3 + 30 * 15) / 1e6 = 0.00081 -> 0.00 at cent precision; the basis is stated.
    assert g["estimated_cost"] == {"amount": "0.00", "currency": "USD", "basis": "admin_prices"}
    assert g["latency_ms"]["p95"] is not None
    assert g["settings"]["config_version"] == 1
    # Prices need a currency; an unchanged request records no new version.
    bad = client.patch(GOV, json={"price_currency": None}, headers=h(ai_on, R.HR_ADMIN))
    assert bad.status_code == 422
    same = client.patch(GOV, json={"price_currency": "USD"}, headers=h(ai_on, R.HR_ADMIN)).json()
    assert same["settings"]["config_version"] == 1
    hist = client.get(f"{GOV}/history", headers=h(ai_on, R.HR_ADMIN)).json()
    assert [x["version"] for x in hist] == [1] and hist[0]["prompt_versions"]["policy-v1"]
    assert db.scalar(
        select(AuditLog).where(AuditLog.action == "ai.settings_changed", AuditLog.tenant_id == ai_on.org.id)
    )


def test_policy_answers_switch_stops_generation_but_keeps_passages(client, db, ai_on, provider):
    add(client, ai_on, "Leave policy", LEAVE)
    client.patch(GOV, json={"policy_answers_enabled": False}, headers=h(ai_on, R.HR_ADMIN))
    r = ask(client, ai_on, "How many days of annual leave do full-time employees get?").json()
    assert r["status"] == "setup_required" and r["answer"] is None and r["sources"]
    assert provider.calls == []  # nothing was sent to the provider
    assert client.patch(GOV, json={"policy_answers_enabled": None}, headers=h(ai_on, R.HR_ADMIN)).status_code == 422


def test_actions_switch_hides_tools_and_blocks_chat(client, db, ai_on, provider):
    from tests.test_recruitment import grant  # noqa: PLC0415

    grant(db, ai_on, "ai.hr_assistant")
    assert client.get(f"{URL}/tools", headers=h(ai_on, R.EMPLOYEE)).json()
    client.patch(GOV, json={"assistant_actions_enabled": False}, headers=h(ai_on, R.HR_ADMIN))
    assert client.get(f"{URL}/tools", headers=h(ai_on, R.EMPLOYEE)).json() == []
    r = client.post(f"{URL}/chat", json={"message": "How much leave do I have?"}, headers=h(ai_on, R.EMPLOYEE))
    assert r.status_code == 403 and r.json()["error"]["code"] == "ai_feature_disabled"
    assert client.get(f"{URL}/status", headers=h(ai_on, R.EMPLOYEE)).json()["actions_enabled"] is False


def test_monthly_token_quota_is_enforced(client, db, ai_on, provider):
    add(client, ai_on, "Leave policy", LEAVE)
    client.patch(GOV, json={"monthly_token_quota": 1000}, headers=h(ai_on, R.HR_ADMIN))
    db.add(
        AiRequest(tenant_id=ai_on.org.id, kind="policy_question", status="answered", input_tokens=990, output_tokens=20)
    )
    db.commit()
    r = ask(client, ai_on, "How many days of annual leave do full-time employees get?")
    assert r.status_code == 429 and "token quota" in r.json()["error"]["message"]
    q = client.get(GOV, headers=h(ai_on, R.HR_ADMIN)).json()["quota"]
    assert q == {"monthly_token_quota": 1000, "used_this_month": 1010, "remaining": 0}


def test_configuration_is_per_company(client, db, ai_on, provider, globex):
    from tests.test_recruitment import grant  # noqa: PLC0415

    client.patch(GOV, json={"policy_answers_enabled": False}, headers=h(ai_on, R.HR_ADMIN))
    grant(db, globex, "ai.policy_assistant")
    assert assistant_service.feature_enabled(db, globex.org.id, "policy_answers") is True
    g = client.get(GOV, headers=auth_headers(globex.users[R.COMPANY_ADMIN])).json()
    assert g["settings"]["policy_answers_enabled"] is True and g["requests"] == 0
    assert db.scalar(select(AiConfigVersion).where(AiConfigVersion.tenant_id == globex.org.id)) is None
