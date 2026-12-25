"""SAML 2.0 single sign-on (Phase 9). A fake IdP signs real assertions with xmlsec (through
python3-saml's signing helper), so signature, audience, time, InResponseTo and replay checks run
against the real library. No real IdP was available; this proves our service-provider side only."""

import base64
import uuid
import zlib
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from onelogin.saml2.utils import OneLogin_Saml2_Utils
from sqlalchemy import select

from app.core.config import get_settings
from app.core.permissions import RoleCode as R
from app.integrations import saml as saml_adapter
from app.models import AuditLog, SsoLoginState, UserIdentity
from app.services.sso_service import _hash
from tests.conftest import auth_headers

IDP_ENTITY = "http://www.okta.example/exk123"  # IdP entity IDs need not be https URLs
IDP_SSO = "https://idp.example.test/sso/saml"


def make_cert(days=365):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Test IdP")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=2))
        .not_valid_after(now + timedelta(days=days))
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    return key_pem, cert.public_bytes(serialization.Encoding.PEM).decode()


class FakeSamlIdp:
    def __init__(self):
        self.key, self.cert = make_cert()

    def response(
        self,
        *,
        in_response_to,
        acs,
        audience,
        name_id="idp-user-42",
        email="esha@acme.test",
        sign=True,
        key=None,
        cert=None,
        not_on_or_after=None,
        tamper=None,
    ):
        now = datetime.now(UTC)
        fmt = "%Y-%m-%dT%H:%M:%SZ"
        until = (not_on_or_after or now + timedelta(minutes=5)).strftime(fmt)
        issued = now.strftime(fmt)
        aid, rid = f"_a{uuid.uuid4().hex}", f"_r{uuid.uuid4().hex}"
        assertion = (
            f'<saml:Assertion xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" ID="{aid}" Version="2.0" IssueInstant="{issued}">'
            f"<saml:Issuer>{IDP_ENTITY}</saml:Issuer>"
            "<saml:Subject>"
            f'<saml:NameID Format="urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified">{name_id}</saml:NameID>'
            '<saml:SubjectConfirmation Method="urn:oasis:names:tc:SAML:2.0:cm:bearer">'
            f'<saml:SubjectConfirmationData InResponseTo="{in_response_to}" NotOnOrAfter="{until}" Recipient="{acs}"/>'
            "</saml:SubjectConfirmation></saml:Subject>"
            f'<saml:Conditions NotBefore="{(now - timedelta(minutes=1)).strftime(fmt)}" NotOnOrAfter="{until}">'
            f"<saml:AudienceRestriction><saml:Audience>{audience}</saml:Audience></saml:AudienceRestriction>"
            "</saml:Conditions>"
            f'<saml:AuthnStatement AuthnInstant="{issued}" SessionIndex="{aid}">'
            "<saml:AuthnContext><saml:AuthnContextClassRef>urn:oasis:names:tc:SAML:2.0:ac:classes:Password"
            "</saml:AuthnContextClassRef></saml:AuthnContext></saml:AuthnStatement>"
            '<saml:AttributeStatement><saml:Attribute Name="email">'
            f"<saml:AttributeValue>{email}</saml:AttributeValue></saml:Attribute></saml:AttributeStatement>"
            "</saml:Assertion>"
        )
        if sign:
            assertion = OneLogin_Saml2_Utils.add_sign(assertion, key or self.key, cert or self.cert)
            assertion = assertion.decode() if isinstance(assertion, bytes) else assertion
            assertion = assertion.replace('<?xml version="1.0"?>', "").strip()
        if tamper:
            assertion = tamper(assertion)
        xml = (
            '<samlp:Response xmlns:samlp="urn:oasis:names:tc:SAML:2.0:protocol" '
            'xmlns:saml="urn:oasis:names:tc:SAML:2.0:assertion" '
            f'ID="{rid}" Version="2.0" IssueInstant="{issued}" Destination="{acs}" InResponseTo="{in_response_to}">'
            f"<saml:Issuer>{IDP_ENTITY}</saml:Issuer>"
            '<samlp:Status><samlp:StatusCode Value="urn:oasis:names:tc:SAML:2.0:status:Success"/></samlp:Status>'
            f"{assertion}</samlp:Response>"
        )
        return base64.b64encode(xml.encode()).decode()


@pytest.fixture
def idp():
    return FakeSamlIdp()


def hostname(fx):
    return fx.host["Host"]


def configure(client, acme, idp, **extra):
    body = {
        "protocol": "saml",
        "display_name": "Acme Okta (SAML)",
        "issuer": IDP_ENTITY,
        "saml_sso_url": IDP_SSO,
        "saml_certificate": idp.cert,
        **extra,
    }
    return client.put("/api/v1/company/security/sso", json=body, headers=auth_headers(acme.users[R.COMPANY_ADMIN]))


def begin(client, db, start_response):
    """Play the browser: follow the redirect to the IdP, read RelayState and our AuthnRequest."""
    assert start_response.status_code == 200, start_response.text
    url = urlparse(start_response.json()["authorization_url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == IDP_SSO
    q = {k: v[0] for k, v in parse_qs(url.query).items()}
    request_xml = zlib.decompress(base64.b64decode(q["SAMLRequest"]), -15).decode()
    state = db.scalar(select(SsoLoginState).where(SsoLoginState.state_hash == _hash(q["RelayState"])))
    assert state.nonce in request_xml  # the AuthnRequest ID we expect back
    return q["RelayState"], state.nonce


def post_acs(client, fx, relay, saml_response):
    return client.post(
        "/api/v1/auth/sso/saml/acs",
        data={"SAMLResponse": saml_response, "RelayState": relay},
        headers=fx.host,
        follow_redirects=False,
    )


def sp(fx):
    return saml_adapter.sp_urls(hostname(fx))


def activate(client, db, acme, idp):
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    relay, rid = begin(client, db, client.post("/api/v1/company/security/sso/test", headers=admin))
    entity, acs = sp(acme)
    r = post_acs(client, acme, relay, idp.response(in_response_to=rid, acs=acs, audience=entity))
    assert r.headers["location"] == "/settings/security?sso_test=ok", r.headers["location"]
    assert (
        client.put("/api/v1/company/security/sso/status", json={"status": "active"}, headers=admin).status_code == 200
    )


def link(client, db, acme, idp, role=R.EMPLOYEE, name_id="idp-user-42"):
    relay, rid = begin(client, db, client.post("/api/v1/me/sign-in/sso/link", headers=auth_headers(acme.users[role])))
    entity, acs = sp(acme)
    r = post_acs(client, acme, relay, idp.response(in_response_to=rid, acs=acs, audience=entity, name_id=name_id))
    assert r.headers["location"] == "/account?sso=linked", r.headers["location"]


def test_metadata_and_configuration(client, db, acme, idp):
    r = client.get("/api/v1/auth/sso/saml/metadata", headers=acme.host)
    entity, acs = sp(acme)
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/samlmetadata+xml")
    assert f'entityID="{entity}"' in r.text and acs in r.text
    assert "PRIVATE" not in r.text.upper() or "KEY" not in r.text.upper()
    # Validation: https sign-in URL, a real and current certificate.
    assert configure(client, acme, idp, saml_sso_url="http://idp.example.test/sso").status_code == 422
    assert configure(client, acme, idp, saml_certificate="not a certificate").status_code == 422
    _, expired = make_cert(days=-1)
    assert configure(client, acme, idp, saml_certificate=expired).status_code == 422
    r = configure(client, acme, idp)
    assert r.status_code == 200, r.text
    out = r.json()
    assert out["protocol"] == "saml" and out["status"] == "draft" and out["saml_sp_entity_id"] == entity
    assert len(out["saml_certificate_sha256"].split(":")) == 32 and out["client_secret_hint"] is None
    # Cannot be turned on before a successful test.
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    assert (
        client.put("/api/v1/company/security/sso/status", json={"status": "active"}, headers=admin).status_code == 409
    )


def test_full_flow_test_link_login_and_single_use(client, db, acme, idp):
    assert configure(client, acme, idp).status_code == 200
    activate(client, db, acme, idp)
    link(client, db, acme, idp)
    relay, rid = begin(client, db, client.post("/api/v1/auth/sso/oidc/start", headers=acme.host))
    entity, acs = sp(acme)
    response = idp.response(in_response_to=rid, acs=acs, audience=entity)
    r = post_acs(client, acme, relay, response)
    assert r.status_code == 200 and "set-cookie" not in r.headers  # no cookie on the cross-site POST
    assert r.headers["cache-control"] == "no-store" and "default-src 'none'" in r.headers["content-security-policy"]
    handoff = r.text.split("handoff=")[1].split('"')[0]
    done = client.get(
        "/api/v1/auth/sso/saml/finish", params={"handoff": handoff}, headers=acme.host, follow_redirects=False
    )
    assert done.headers["location"] == "/sso/complete"
    assert "refresh" in done.headers.get("set-cookie", "").lower()
    # The handoff code and the response are single use.
    again = client.get(
        "/api/v1/auth/sso/saml/finish", params={"handoff": handoff}, headers=acme.host, follow_redirects=False
    )
    assert again.headers["location"] == "/login?sso_error=invalid_state"
    assert post_acs(client, acme, relay, response).headers["location"] == "/login?sso_error=invalid_state"
    login = db.scalar(select(AuditLog).where(AuditLog.action == "auth.login").order_by(AuditLog.id.desc()))
    assert login.meta["method"] == "sso_saml"


def test_handoff_bound_to_company_and_expiry(client, db, acme, globex, idp):
    assert configure(client, acme, idp).status_code == 200
    activate(client, db, acme, idp)
    link(client, db, acme, idp)
    relay, rid = begin(client, db, client.post("/api/v1/auth/sso/oidc/start", headers=acme.host))
    entity, acs = sp(acme)
    handoff = post_acs(client, acme, relay, idp.response(in_response_to=rid, acs=acs, audience=entity)).text
    handoff = handoff.split("handoff=")[1].split('"')[0]
    other = client.get(
        "/api/v1/auth/sso/saml/finish", params={"handoff": handoff}, headers=globex.host, follow_redirects=False
    )
    assert other.headers["location"] == "/login?sso_error=invalid_state"
    state = db.scalar(select(SsoLoginState).where(SsoLoginState.handoff_hash == _hash(handoff)))
    state.handoff_expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    late = client.get(
        "/api/v1/auth/sso/saml/finish", params={"handoff": handoff}, headers=acme.host, follow_redirects=False
    )
    assert late.headers["location"] == "/login?sso_error=invalid_state"


def _swap_name_id(xml):
    return xml.replace("idp-user-42", "idp-admin-1")


@pytest.mark.parametrize(
    ("change", "reason"),
    [
        ({"sign": False}, "invalid_signature"),
        ({"tamper": _swap_name_id}, "invalid_signature"),
        ("other_key", "invalid_signature"),
        ({"audience": "https://other-sp.example/metadata"}, "wrong_audience"),
        ({"not_on_or_after": datetime.now(UTC) - timedelta(minutes=10)}, "token_expired"),
        ({"in_response_to": "_someone_elses_request"}, "unexpected_response"),
    ],
)
def test_response_validation(client, db, acme, idp, change, reason):
    assert configure(client, acme, idp).status_code == 200
    admin = auth_headers(acme.users[R.COMPANY_ADMIN])
    relay, rid = begin(client, db, client.post("/api/v1/company/security/sso/test", headers=admin))
    entity, acs = sp(acme)
    kwargs = {"in_response_to": rid, "acs": acs, "audience": entity}
    if change == "other_key":
        key, cert = make_cert()
        kwargs.update(key=key, cert=cert)
    else:
        kwargs.update(change)
    r = post_acs(client, acme, relay, idp.response(**kwargs))
    location = r.headers["location"]
    assert location.startswith("/settings/security?sso_test=") and location != "/settings/security?sso_test=ok"
    assert location.endswith(reason), location
    failed = db.scalar(select(AuditLog).where(AuditLog.action == "sso.failed").order_by(AuditLog.id.desc()))
    assert failed.meta["protocol"] == "saml"


def test_unlinked_people_are_not_signed_in_by_email(client, db, acme, idp):
    assert configure(client, acme, idp).status_code == 200
    activate(client, db, acme, idp)
    relay, rid = begin(client, db, client.post("/api/v1/auth/sso/oidc/start", headers=acme.host))
    entity, acs = sp(acme)
    employee = acme.users[R.EMPLOYEE]
    r = post_acs(client, acme, relay, idp.response(in_response_to=rid, acs=acs, audience=entity, email=employee.email))
    assert r.headers["location"] == "/login?sso_error=not_linked"
    assert db.scalar(select(UserIdentity).where(UserIdentity.user_id == employee.id)) is None


def test_unsolicited_response_rejected(client, acme, idp):
    """IdP-initiated sign-in (no RelayState from us) is refused."""
    entity, acs = sp(acme)
    r = post_acs(client, acme, "", idp.response(in_response_to="", acs=acs, audience=entity))
    assert r.headers["location"] == "/login?sso_error=invalid_state"


def test_switching_protocol_requires_new_test(client, db, acme, idp):
    assert configure(client, acme, idp).status_code == 200
    activate(client, db, acme, idp)
    key, cert = make_cert()
    r = configure(client, acme, idp, saml_certificate=cert)
    assert r.json()["status"] == "draft"  # a new certificate must be tested again
    assert get_settings().public_url_scheme in ("http", "https")
