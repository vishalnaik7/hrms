"""SSRF-safe outbound HTTP (Phase 9): customer-configured URLs (identity providers, workflow
webhooks) cannot reach private, loopback, link-local or metadata addresses — by literal IP, by DNS,
by DNS rebinding, or by redirect — and proxies from the environment are ignored."""

import socket
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import httpx
import pytest

from app.core.config import get_settings
from app.integrations import oidc, safe_http
from app.models import AuditLog
from tests.conftest import auth_headers
from tests.test_sso_otp import ISSUER, FakeIdP, R, configure


@pytest.mark.parametrize(
    "url",
    [
        "http://hooks.example.com/x",  # not https
        "https://169.254.169.254/latest/meta-data/",  # cloud metadata
        "https://127.0.0.1/",
        "https://[::1]/",
        "https://[::ffff:10.0.0.1]/",  # IPv4-mapped private
        "https://10.1.2.3/",
        "https://192.168.0.10/",
        "https://100.64.0.1/",  # carrier-grade NAT
        "https://0.0.0.0/",
        "https://localhost/",
        "https://minio.internal/",
        "https://hooks.example.com:6379/",  # Redis port
        "https://user:pw@hooks.example.com/",
        "ftp://hooks.example.com/",
        "https://",
    ],
)
def test_unsafe_urls_rejected(url):
    with pytest.raises(safe_http.UnsafeDestination):
        safe_http.check_url(url)


def test_public_https_url_accepted():
    assert safe_http.check_url("https://hooks.example.com/path?q=1") == ("hooks.example.com", 443)
    assert safe_http.check_url("https://hooks.example.com:8443/") == ("hooks.example.com", 8443)


def fake_dns(monkeypatch, mapping):
    def getaddrinfo(host, port, *args, **kwargs):
        if host not in mapping:
            raise socket.gaierror("unknown")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in mapping[host]]

    monkeypatch.setattr(safe_http.socket, "getaddrinfo", getaddrinfo)


def test_dns_answers_are_checked(monkeypatch):
    fake_dns(monkeypatch, {"good.example": ["93.184.215.14"], "evil.example": ["93.184.215.14", "10.0.0.7"]})
    assert safe_http.resolve_public("good.example", 443) == ["93.184.215.14"]
    with pytest.raises(safe_http.UnsafeDestination):
        safe_http.resolve_public("evil.example", 443)  # any private answer refuses the host
    with pytest.raises(safe_http.UnsafeDestination):
        safe_http.resolve_public("missing.example", 443)


@pytest.fixture
def local_server():
    hits = []

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append(self.path)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"internal secret")

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], hits
    server.shutdown()


def test_name_resolving_to_loopback_never_connects(monkeypatch, local_server):
    """A public-looking name whose DNS answer is 127.0.0.1 (or that rebinds to it) is refused at
    connection time, against a real listening socket."""
    port, hits = local_server
    fake_dns(monkeypatch, {"rebind.example": ["127.0.0.1"]})
    monkeypatch.setattr(safe_http, "ALLOWED_PORTS", (443, 8443, port))
    with safe_http.client(timeout=3) as c, pytest.raises(httpx.ConnectError):
        c.get(f"https://rebind.example:{port}/")
    assert hits == []


def test_development_flag_allows_local_http(monkeypatch, local_server):
    port, hits = local_server
    monkeypatch.setattr(get_settings(), "outbound_allow_private_networks", True)
    with safe_http.client(timeout=3) as c:
        assert c.get(f"http://127.0.0.1:{port}/ok").status_code == 200
    assert hits == ["/ok"]


def test_production_refuses_development_flag():
    from app.core.config import Settings

    with pytest.raises(ValueError, match="OUTBOUND_ALLOW_PRIVATE_NETWORKS"):
        Settings(
            environment="production",
            outbound_allow_private_networks=True,
            jwt_secret="x" * 64,
            secrets_encryption_key="y" * 64,
            cookie_secure=True,
            public_url_scheme="https",
            tenant_base_domains=["hr.example.com"],
            email_backend="smtp",
            billing_provider="razorpay",
            razorpay_key_id="rzp_test_x",
            razorpay_key_secret="s",
            razorpay_webhook_secret="w",
            esignature_providers=[],
            document_scanner="clamav",
        )


def test_redirects_and_proxies_are_ignored(monkeypatch):
    monkeypatch.setenv("HTTPS_PROXY", "http://10.0.0.1:3128")
    seen = []

    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(302, headers={"Location": "https://169.254.169.254/latest/meta-data/"})

    safe_http.set_test_transport(httpx.MockTransport(handler))
    try:
        with safe_http.client() as c:
            r = c.get("https://hooks.example.com/x")
        assert r.status_code == 302 and seen == ["https://hooks.example.com/x"]  # not followed
        assert c._trust_env is False
    finally:
        safe_http.set_test_transport(None)


# --- OpenID Connect uses the same protection ---------------------------------------------


def test_issuer_must_be_public_https(client, acme):
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    for issuer in ("https://169.254.169.254", "http://localhost:8080/realms/x", "https://10.0.0.5/idp"):
        body = {"display_name": "x", "issuer": issuer, "client_id": "c", "client_secret": "secret-123456"}
        r = client.put("/api/v1/company/security/sso", json=body, headers=admin)
        assert r.status_code == 422, issuer


@pytest.mark.parametrize(
    "bad", ["http://idp.example.test/jwks", "https://169.254.169.254/jwks", "https://10.0.0.1/token"]
)
def test_discovery_cannot_point_at_internal_endpoints(client, db, acme, bad):
    fake = FakeIdP()
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if str(request.url) == f"{ISSUER}/.well-known/openid-configuration":
            return httpx.Response(
                200,
                json={
                    "issuer": ISSUER,
                    "authorization_endpoint": f"{ISSUER}/authorize",
                    "token_endpoint": bad if "token" in bad else f"{ISSUER}/token",
                    "jwks_uri": bad if "jwks" in bad else f"{ISSUER}/jwks",
                },
            )
        return fake.handler(request)

    oidc.set_transport(httpx.MockTransport(handler))
    try:
        configure(client, acme)
        r = client.post("/api/v1/company/security/sso/test", headers=auth_headers(acme.users[R.COMPANY_ADMIN]))
        assert r.status_code >= 400
        assert bad not in calls  # the internal address was never requested
        assert db.query(AuditLog).filter(AuditLog.action.like("sso.%")).count() >= 1
    finally:
        oidc.set_transport(None)
