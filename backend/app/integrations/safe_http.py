"""Outbound HTTP to URLs that customers configure (Phase 9): identity providers, workflow webhooks.

A company administrator can type any URL, so a plain HTTP client would let them reach the
platform's own network (cloud metadata, databases, the admin interfaces of MinIO or Redis). This
client:

- accepts only ``https`` (``http`` only when ``OUTBOUND_ALLOW_PRIVATE_NETWORKS`` is on, which is
  for development and refused in production), no credentials in the URL, ports 443/8443 (any port in
  development);
- resolves the host itself and refuses private, loopback, link-local, multicast, reserved and other
  non-public addresses (IPv4 and IPv6, including IPv4-mapped forms);
- connects to the address it checked — the TLS handshake still verifies the certificate for the
  hostname — so a DNS answer that changes between the check and the connection (rebinding) cannot
  redirect the request;
- never follows redirects and ignores proxy environment variables.

``check_url`` validates without connecting (for forms); ``client()`` returns an ``httpx.Client``.
"""

import ipaddress
import socket
from typing import Any
from urllib.parse import urlsplit

import httpcore
import httpx

from app.core.config import get_settings

ALLOWED_PORTS = (443, 8443)


class UnsafeDestination(ValueError):
    """The URL is not allowed; ``reason`` is safe to show to the administrator."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _private_allowed() -> bool:
    return get_settings().outbound_allow_private_networks


def _public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped:
            return _public(ip.ipv4_mapped)
        if ip.sixtofour or ip.teredo:
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def check_url(url: str) -> tuple[str, int]:
    """Validate a URL's form (scheme, credentials, port, literal IPs). Returns (host, port)."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise UnsafeDestination("The address is not a valid URL.") from None
    dev = _private_allowed()
    if parts.scheme != "https" and not (dev and parts.scheme == "http"):
        raise UnsafeDestination("Use an https:// address.")
    if parts.username or parts.password:
        raise UnsafeDestination("Do not put a user name or password in the address.")
    host = (parts.hostname or "").rstrip(".").lower()
    if not host:
        raise UnsafeDestination("The address has no host name.")
    port = port or (443 if parts.scheme == "https" else 80)
    if not dev and port not in ALLOWED_PORTS:
        raise UnsafeDestination("Only ports 443 and 8443 are allowed.")
    try:
        literal = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        literal = None
    if literal is not None and not dev and not _public(literal):
        raise UnsafeDestination("This address points to a private or reserved network.")
    if not dev and (host == "localhost" or host.endswith((".localhost", ".local", ".internal"))):
        raise UnsafeDestination("This address points to a private or reserved network.")
    return host, port


def resolve_public(host: str, port: int) -> list[str]:
    """Resolve ``host`` and return its addresses, refusing if any of them is not public."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError):
        raise UnsafeDestination("The host name could not be resolved.") from None
    addresses = list(dict.fromkeys(str(info[4][0]) for info in infos))
    if not addresses:
        raise UnsafeDestination("The host name could not be resolved.")
    if not _private_allowed():
        for a in addresses:
            if not _public(ipaddress.ip_address(a.split("%", 1)[0])):
                raise UnsafeDestination("This address points to a private or reserved network.")
    return addresses


class _PinnedBackend(httpcore.SyncBackend):
    """Connects only to addresses that passed ``resolve_public``; TLS still uses the host name."""

    def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Any = None,
    ) -> httpcore.NetworkStream:
        last: Exception | None = None
        try:
            addresses = resolve_public(host, port)
        except UnsafeDestination as exc:
            raise httpcore.ConnectError(exc.reason) from exc
        for address in addresses:
            try:
                return super().connect_tcp(address, port, timeout, local_address, socket_options)
            except httpcore.ConnectError as exc:
                last = exc
        raise httpcore.ConnectError(str(last) if last else "connection failed")


class _CheckedTransport(httpx.HTTPTransport):
    def __init__(self) -> None:
        super().__init__(retries=0)
        # httpx has no public hook for the network backend; replace the pool it built with an
        # identical one that uses the pinned backend.
        self._pool = httpcore.ConnectionPool(
            ssl_context=httpx.create_ssl_context(),
            network_backend=_PinnedBackend(),
            max_connections=10,
            max_keepalive_connections=5,
        )

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            check_url(str(request.url))
        except UnsafeDestination as exc:
            raise httpx.ConnectError(exc.reason, request=request) from exc
        return super().handle_request(request)


_test_transport: httpx.BaseTransport | None = None


def set_test_transport(transport: httpx.BaseTransport | None) -> None:
    """Tests only: route requests to a mock (URL form checks still apply)."""
    global _test_transport
    _test_transport = transport


class _MockChecked(httpx.BaseTransport):
    def __init__(self, inner: httpx.BaseTransport):
        self.inner = inner

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            check_url(str(request.url))
        except UnsafeDestination as exc:
            raise httpx.ConnectError(exc.reason, request=request) from exc
        return self.inner.handle_request(request)


def client(timeout: float = 10.0, **kwargs: Any) -> httpx.Client:
    transport = _MockChecked(_test_transport) if _test_transport else _CheckedTransport()
    return httpx.Client(timeout=timeout, follow_redirects=False, trust_env=False, transport=transport, **kwargs)
