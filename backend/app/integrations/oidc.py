"""HTTP calls to OpenID Connect identity providers (discovery, token exchange, JWKS).

TLS verification is always on and redirects are not followed. The issuer is typed by a company
administrator, so every call goes through ``safe_http`` (Phase 9): https only, public addresses
only, pinned to the checked address, no proxies. Tests replace the network with
``set_transport(httpx.MockTransport(...))``; the URL checks still apply.
"""

from typing import Any

import httpx

from app.core.config import get_settings
from app.integrations import safe_http

_transport: httpx.BaseTransport | None = None


class OidcError(Exception):
    """A provider call failed; ``code`` is safe to show and to audit."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def set_transport(transport: httpx.BaseTransport | None) -> None:
    global _transport
    _transport = transport


def _client() -> httpx.Client:
    timeout = get_settings().sso_http_timeout_seconds
    if _transport is not None:
        return httpx.Client(
            timeout=timeout, follow_redirects=False, trust_env=False, transport=safe_http._MockChecked(_transport)
        )
    return safe_http.client(timeout=timeout)


def get_json(url: str) -> dict[str, Any]:
    try:
        with _client() as c:
            r = c.get(url, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        raise OidcError("provider_unreachable") from None
    if r.status_code != 200:
        raise OidcError("provider_error")
    try:
        data = r.json()
    except ValueError:
        raise OidcError("provider_error") from None
    if not isinstance(data, dict):
        raise OidcError("provider_error")
    return data


def post_form(url: str, data: dict[str, str]) -> dict[str, Any]:
    try:
        with _client() as c:
            r = c.post(url, data=data, headers={"Accept": "application/json"})
    except httpx.HTTPError:
        raise OidcError("provider_unreachable") from None
    if r.status_code != 200:
        raise OidcError("token_exchange_failed")
    try:
        body = r.json()
    except ValueError:
        raise OidcError("token_exchange_failed") from None
    if not isinstance(body, dict):
        raise OidcError("token_exchange_failed")
    return body
