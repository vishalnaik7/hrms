"""SAML 2.0 service-provider adapter (Phase 9), using OneLogin's maintained ``python3-saml``
(XML signatures through ``xmlsec``).

We are the service provider for one company at a time: entity ID = the company's metadata URL,
assertions arrive at the company's ACS URL (HTTP-POST binding), requests go out with the
HTTP-Redirect binding. Settings are strict:

- the assertion must be signed with the certificate the administrator pasted (an unsigned
  response, or one signed only around the outside, is rejected); SHA-1 signatures are rejected;
- audience, recipient/destination, NotBefore/NotOnOrAfter and ``InResponseTo`` are checked by the
  library; we always pass the request ID we issued, so unsolicited (IdP-initiated) responses fail;
- a NameID is required; it becomes the subject of the linked identity.

The IdP certificate is public data, not a secret. We do not sign requests or decrypt assertions
(no service-provider private key is stored).
"""

import base64
import binascii
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

from cryptography import x509
from cryptography.hazmat.primitives import hashes
from onelogin.saml2.auth import OneLogin_Saml2_Auth
from onelogin.saml2.settings import OneLogin_Saml2_Settings

from app.core.config import get_settings

ACS_PATH = "/api/v1/auth/sso/saml/acs"
METADATA_PATH = "/api/v1/auth/sso/saml/metadata"
NAMEID_UNSPECIFIED = "urn:oasis:names:tc:SAML:1.1:nameid-format:unspecified"


class SamlError(Exception):
    """``code`` is safe to show and to audit; library details are not exposed."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class SamlIdp:
    entity_id: str
    sso_url: str
    certificate: str


@dataclass(frozen=True)
class SamlResult:
    name_id: str
    attributes: dict[str, list[str]]
    assertion_id: str | None


def sp_urls(hostname: str) -> tuple[str, str]:
    s = get_settings()
    return s.public_url(hostname, METADATA_PATH), s.public_url(hostname, ACS_PATH)


def normalize_certificate(pem: str) -> str:
    """Accept a PEM block or bare base64; return bare base64 (what python3-saml expects)."""
    body = "".join(line.strip() for line in pem.strip().splitlines() if "-----" not in line)
    return "".join(body.split())


@dataclass(frozen=True)
class CertificateInfo:
    pem: str
    sha256: str
    not_after: datetime


def parse_certificate(text: str) -> CertificateInfo:
    """Parse the pasted IdP certificate (PEM or bare base64). Raises SamlError if it is not an
    X.509 certificate."""
    body = normalize_certificate(text)
    try:
        der = base64.b64decode(body, validate=True)
        cert = x509.load_der_x509_certificate(der)
    except (binascii.Error, ValueError):
        raise SamlError("invalid_certificate") from None
    lines = [body[i : i + 64] for i in range(0, len(body), 64)]
    pem = "-----BEGIN CERTIFICATE-----\n" + "\n".join(lines) + "\n-----END CERTIFICATE-----\n"
    digest = cert.fingerprint(hashes.SHA256()).hex().upper()
    return CertificateInfo(pem, ":".join(digest[i : i + 2] for i in range(0, len(digest), 2)), cert.not_valid_after_utc)


def _settings(hostname: str, idp: SamlIdp | None) -> dict[str, Any]:
    entity_id, acs = sp_urls(hostname)
    data: dict[str, Any] = {
        "strict": True,
        "debug": False,
        "sp": {
            "entityId": entity_id,
            "assertionConsumerService": {"url": acs, "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-POST"},
            "NameIDFormat": NAMEID_UNSPECIFIED,
            "x509cert": "",
            "privateKey": "",
        },
        "security": {
            "authnRequestsSigned": False,
            "wantAssertionsSigned": True,
            "wantMessagesSigned": False,
            "wantNameId": True,
            "wantAssertionsEncrypted": False,
            "requestedAuthnContext": False,
            "rejectDeprecatedAlgorithm": True,
            "rejectUnsolicitedResponsesWithInResponseTo": True,
            "allowRepeatAttributeName": False,
            "signatureAlgorithm": "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256",
            "digestAlgorithm": "http://www.w3.org/2001/04/xmlenc#sha256",
        },
    }
    if idp is not None:
        data["idp"] = {
            "entityId": idp.entity_id,
            "singleSignOnService": {
                "url": idp.sso_url,
                "binding": "urn:oasis:names:tc:SAML:2.0:bindings:HTTP-Redirect",
            },
            "x509cert": normalize_certificate(idp.certificate),
        }
    return data


def _request_data(hostname: str, path: str, post: dict[str, str] | None = None) -> dict[str, Any]:
    # The URL the IdP posts to, as configured publicly (not as seen behind a proxy): it must match
    # the ACS URL in our metadata for the Destination/Recipient checks.
    s = get_settings()
    return {
        "https": "on" if s.public_url_scheme == "https" else "off",
        "http_host": f"{hostname}{s.public_url_port}",
        "script_name": path,
        "get_data": {},
        "post_data": post or {},
    }


def metadata(hostname: str) -> str:
    settings = OneLogin_Saml2_Settings(_settings(hostname, None), sp_validation_only=True)
    xml = settings.get_sp_metadata()
    errors = settings.validate_metadata(xml)
    if errors:
        raise SamlError("metadata_invalid")
    return xml.decode() if isinstance(xml, bytes) else xml


def login_url(hostname: str, idp: SamlIdp, relay_state: str) -> tuple[str, str]:
    """Return (redirect URL to the IdP, AuthnRequest ID to expect in InResponseTo)."""
    auth = OneLogin_Saml2_Auth(_request_data(hostname, ACS_PATH), _settings(hostname, idp))
    url = auth.login(return_to=relay_state)
    return url, auth.get_last_request_id()


def process_response(hostname: str, idp: SamlIdp, saml_response: str, request_id: str) -> SamlResult:
    auth = OneLogin_Saml2_Auth(
        _request_data(hostname, ACS_PATH, {"SAMLResponse": saml_response}), _settings(hostname, idp)
    )
    try:
        auth.process_response(request_id=request_id)
    except Exception:  # noqa: BLE001 - malformed input: the library raises various types
        raise SamlError("invalid_response") from None
    if auth.get_errors() or not auth.is_authenticated():
        reason = (auth.get_last_error_reason() or "").lower()
        if "signature" in reason or "not signed" in reason:
            raise SamlError("invalid_signature")
        if "inresponseto" in reason or "unsolicited" in reason:
            raise SamlError("unexpected_response")
        if "audience" in reason:
            raise SamlError("wrong_audience")
        if "expired" in reason or "notonorafter" in reason or "notbefore" in reason or "too early" in reason:
            raise SamlError("token_expired")
        raise SamlError("invalid_response")
    name_id = auth.get_nameid()
    if not name_id:
        raise SamlError("no_subject")
    return SamlResult(name_id=str(name_id), attributes=auth.get_attributes(), assertion_id=auth.get_last_assertion_id())


def check_sso_url(url: str) -> bool:
    parts = urlsplit(url)
    return parts.scheme == "https" and bool(parts.hostname) and not parts.username and not parts.password
