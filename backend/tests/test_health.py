from tests.conftest import tenant_host


def test_liveness(client):
    assert client.get("/api/v1/health/live").json() == {"status": "ok", "version": "dev"}
    # Root-level probes for orchestrators; they answer on any Host (e.g. a pod IP).
    assert client.get("/health/live", headers={"Host": "10.0.0.7:8000"}).json() == {"status": "ok", "version": "dev"}


def test_readiness_reports_dependencies(client):
    for path in ("/api/v1/health/ready", "/health/ready"):
        r = client.get(path)
        assert r.status_code == 200
        assert r.json()["checks"] == {"database": "ok", "redis": "disabled", "storage": "ok", "scanner": "disabled"}


def test_storage_or_scanner_outage_degrades_but_stays_ready(client, monkeypatch):
    """Phase 9: an object-storage or ClamAV outage is reported but does not take the instance out of
    the load balancer (uploads fail closed on their own)."""
    from app.api.v1 import health

    monkeypatch.setattr(health, "_cache", {})
    monkeypatch.setattr(health, "_storage", lambda: (_ for _ in ()).throw(ConnectionError("minio down")))
    r = client.get("/api/v1/health/ready")
    assert r.status_code == 200
    assert r.json()["status"] == "degraded" and r.json()["checks"]["storage"] == "degraded"


def test_responses_carry_request_id_and_security_headers(client):
    r = client.get("/api/v1/health/live", headers={"X-Request-ID": "abc123"})
    assert r.headers["X-Request-ID"] == "abc123"
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert r.headers["Cache-Control"] == "no-store"


def test_errors_use_a_consistent_envelope(client, acme):
    unauthenticated = client.get("/api/v1/employees", headers=tenant_host(acme))
    assert unauthenticated.status_code == 401
    unknown_host = client.get("/api/v1/employees")  # "testserver" is not a registered host
    assert unknown_host.status_code == 404
    assert unknown_host.json()["error"]["code"] == "unknown_tenant"
    for r in (unauthenticated, unknown_host):
        assert set(r.json()["error"]) == {"code", "message", "details", "request_id"}


def test_oversized_request_body_is_rejected(client, acme):
    r = client.post(
        "/api/v1/auth/login",
        content=b"{" + b" " * 1_100_000 + b"}",
        headers={"Content-Type": "application/json", **tenant_host(acme)},
    )
    assert r.status_code == 413
    assert r.json()["error"]["code"] == "payload_too_large"
