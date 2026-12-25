"""Security regression (Phase 9): every API route refuses anonymous callers on a company address,
except the reviewed public routes below. A new endpoint that forgets authentication fails here."""

import uuid

from fastapi.routing import APIRoute

from app.main import app
from tests.conftest import PLATFORM_HOST

# Reviewed: what each public route may do without a session.
PUBLIC = {
    ("GET", "/api/v1/health/live"),
    ("GET", "/api/v1/health/ready"),
    ("GET", "/api/v1/health/metrics"),  # METRICS_TOKEN bearer (Phase 16); 404 when unset, aggregates only
    ("GET", "/api/v1/plans"),  # public price list
    ("GET", "/api/v1/auth/host"),  # what this host is (company name, sign-in methods)
    ("GET", "/api/v1/auth/login-methods"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/refresh"),  # needs the http-only refresh cookie
    ("POST", "/api/v1/auth/logout"),
    ("POST", "/api/v1/auth/register-company"),
    ("POST", "/api/v1/auth/verify-email"),
    ("POST", "/api/v1/auth/resend-verification"),
    ("POST", "/api/v1/auth/forgot-password"),
    ("POST", "/api/v1/auth/reset-password"),
    ("POST", "/api/v1/auth/invitation/lookup"),
    ("POST", "/api/v1/auth/invitation/accept"),
    ("POST", "/api/v1/auth/otp/request"),
    ("POST", "/api/v1/auth/otp/verify"),
    ("POST", "/api/v1/auth/sso/oidc/start"),
    ("GET", "/api/v1/auth/sso/oidc/callback"),
    ("GET", "/api/v1/auth/sso/saml/metadata"),
    ("POST", "/api/v1/auth/sso/saml/acs"),  # signed SAML response + single-use state
    ("GET", "/api/v1/auth/sso/saml/finish"),  # single-use 60 s handoff code
    ("GET", "/api/v1/company/logo"),  # sign-in page logo (scanned files only)
    ("POST", "/api/v1/webhooks/billing/{provider}"),  # provider signature
    ("POST", "/api/v1/integrations/esignature/webhooks/{provider}"),  # provider signature
    ("POST", "/api/v1/webhooks/sms/twilio"),  # Twilio signature
    ("POST", "/api/v1/integrations/inbound/{cid}"),  # connection signature (Phase 11)
    ("GET", "/api/v1/integrations/calendar/{cid}.ics"),  # feed token in the link (Phase 15)
    ("GET", "/api/v1/tls/ask"),  # edge proxy: is this host verified
    ("GET", "/api/v1/documents/download/{token}"),  # signed, expiring download token is the credential
    # Phase 19: the public career site (company host; published jobs and the anti-spam form only).
    ("GET", "/api/v1/careers/site"),
    ("GET", "/api/v1/careers/jobs"),
    ("GET", "/api/v1/careers/jobs/{job_id}"),
    ("GET", "/api/v1/careers/jobs/{job_id}/form"),
    ("POST", "/api/v1/careers/jobs/{job_id}/apply"),  # signed form token + rate limit
    ("POST", "/api/v1/careers/status"),  # candidate's own reference + e-mail
    # Phase 19: job-board feeds (the channel's random feed token is the credential).
    ("GET", "/api/v1/job-feeds/{token}.xml"),
    ("GET", "/api/v1/job-feeds/{token}.json"),
    # Phase 19: the second sign-in step (the single-use challenge token from a correct password is the credential).
    ("POST", "/api/v1/auth/mfa/verify"),
    ("POST", "/api/v1/auth/mfa/setup"),
    ("POST", "/api/v1/auth/mfa/setup/confirm"),
}
PREFIXES_PUBLIC = ("/api/v1/preboarding-portal",)  # candidate portal: its own single-use link token


def _fill(path: str) -> str:
    out = path
    for name in ("provider", "action", "key", "report_key", "token"):
        out = out.replace("{" + name + "}", "x")
    while "{" in out:
        start = out.index("{")
        out = out[:start] + str(uuid.uuid4()) + out[out.index("}", start) + 1 :]
    return out


def api_routes() -> set[tuple[str, str]]:
    """(method, /api/v1 path) for every API route, including nested routers (as in test_rls)."""

    def walk(routes, prefix=""):
        for r in routes:
            if isinstance(r, APIRoute):
                yield prefix + r.path, r
            for attr in ("router", "routes", "original_router"):
                sub = getattr(r, attr, None)
                inner = getattr(sub, "routes", sub if isinstance(sub, list) else None) if sub is not None else None
                if inner and sub is not r:
                    yield from walk(inner, prefix + getattr(r, "prefix", ""))
                    break

    out = set()
    for path, route in walk(app.routes):
        full = (path if path.startswith("/api") else "/api/v1" + path).replace("/api/v1/api/v1", "/api/v1")
        if full.startswith("/api/v1/"):
            out |= {(m, full) for m in route.methods - {"HEAD", "OPTIONS"}}
    return out


def test_public_list_is_current():
    assert api_routes() >= PUBLIC


def test_anonymous_callers_are_refused(client, acme):
    routes = api_routes()
    assert len(routes) > 300  # the walk really found the API
    leaks = []
    for method, path in sorted(routes):
        if (method, path) in PUBLIC or path.startswith(PREFIXES_PUBLIC):
            continue
        # Console routes live on the platform host only (on a company host they do not exist).
        host = PLATFORM_HOST if path.startswith("/api/v1/platform") else acme.host
        r = client.request(method, _fill(path), headers=host, json={})
        if r.status_code not in (401, 403):
            leaks.append(f"{method} {path} -> {r.status_code}")
    assert leaks == [], "\n".join(leaks)
