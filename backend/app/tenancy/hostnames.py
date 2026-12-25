"""Subdomain and hostname validation for tenant resolution.

Pure functions with no database access, so they can be used by request validation
(company registration) and by tenant-resolution middleware alike. A hostname is
classified as the platform console, a tenant subdomain of a configured base domain,
or a custom domain (looked up in ``tenant_domains`` by the caller). Anything else
is rejected; subdomains never create tenants by themselves.
"""

import re
from dataclasses import dataclass
from enum import StrEnum

SUBDOMAIN_MIN_LENGTH = 3
SUBDOMAIN_MAX_LENGTH = 40
HOSTNAME_MAX_LENGTH = 253

# Lowercase letters, digits and single hyphens; must start and end alphanumeric.
_SUBDOMAIN_RE = re.compile(r"^[a-z0-9](?:[a-z0-9]|-(?!-))*[a-z0-9]$")
_LABEL_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$")
_PORT_RE = re.compile(r":\d{1,5}$")

# Names a company may never claim: platform services, auth flows, infrastructure and
# names that invite phishing. Extend with RESERVED_SUBDOMAINS in settings.
RESERVED_SUBDOMAINS: frozenset[str] = frozenset(
    {
        "about", "account", "accounts", "admin", "administrator", "api", "app", "apps", "assets",
        "auth", "billing", "blog", "cdn", "connecthive", "console", "dashboard", "demo", "dev",
        "docs", "email", "ftp", "help", "home", "imap", "internal", "localhost", "login", "logout",
        "mail", "media", "mx", "ns1", "ns2", "owner", "platform", "pop", "pop3", "portal", "register",
        "root", "security", "signin", "signup", "smtp", "staging", "static", "status", "support",
        "sysadmin", "system", "test", "www",
    }
)  # fmt: skip


class SubdomainError(ValueError):
    """Raised with a user-presentable message when a requested subdomain is unusable."""


def normalize_subdomain(raw: str, *, extra_reserved: frozenset[str] = frozenset()) -> str:
    """Validate a requested company subdomain and return its canonical (lower-case) form.

    Only a bare label is accepted: URLs, dotted names, ports and whitespace inside the
    value are rejected rather than "cleaned up", so the user sees exactly what they get.
    """
    value = raw.strip().lower()
    if not value:
        raise SubdomainError("Enter a subdomain")
    if any(c in value for c in "./:@ \t"):
        raise SubdomainError("Enter only the subdomain, without dots, slashes or a full web address")
    if not SUBDOMAIN_MIN_LENGTH <= len(value) <= SUBDOMAIN_MAX_LENGTH:
        raise SubdomainError(f"Use {SUBDOMAIN_MIN_LENGTH}–{SUBDOMAIN_MAX_LENGTH} characters")
    if value.startswith("xn--"):
        raise SubdomainError("Internationalised (punycode) subdomains are not supported")
    if not _SUBDOMAIN_RE.match(value):
        raise SubdomainError("Use lower-case letters, digits and single hyphens; start and end with a letter or digit")
    if value in RESERVED_SUBDOMAINS or value in extra_reserved:
        raise SubdomainError("This subdomain is reserved")
    return value


def normalize_hostname(raw: str) -> str | None:
    """Canonical form of a Host header (lower-case, no port, no trailing dot), or None if malformed."""
    host = raw.strip().lower()
    if host.startswith("["):  # IPv6 literals are never tenant hosts
        return None
    host = _PORT_RE.sub("", host).rstrip(".")
    if not host or len(host) > HOSTNAME_MAX_LENGTH:
        return None
    labels = host.split(".")
    if not all(_LABEL_RE.match(label) for label in labels):
        return None
    return host


class HostKind(StrEnum):
    # The bare base domain: public pages such as company registration.
    APEX = "apex"
    PLATFORM = "platform"
    TENANT_SUBDOMAIN = "tenant_subdomain"
    CUSTOM_DOMAIN = "custom_domain"


@dataclass(frozen=True)
class HostMatch:
    kind: HostKind
    hostname: str
    # The tenant slug for TENANT_SUBDOMAIN; None otherwise.
    subdomain: str | None = None


def classify_host(
    raw_host: str,
    *,
    base_domains: tuple[str, ...],
    platform_hosts: tuple[str, ...],
    allow_custom_domains: bool = False,
) -> HostMatch | None:
    """Classify a request host. Returns None for hosts the platform must reject.

    ``acme.connecthivecrm.com`` with base domain ``connecthivecrm.com`` is a tenant
    subdomain and the bare base domain is the public apex; nested subdomains
    (``a.b.connecthivecrm.com``) and reserved names are rejected. A host matching neither is a candidate custom domain
    only when ``allow_custom_domains`` is set; the caller must still find a verified
    ``tenant_domains`` row for it.
    """
    host = normalize_hostname(raw_host)
    if host is None:
        return None
    if host in {h.lower() for h in platform_hosts}:
        return HostMatch(HostKind.PLATFORM, host)
    for base in base_domains:
        base = base.lower()
        suffix = f".{base}"
        if host.endswith(suffix):
            label = host[: -len(suffix)]
            if "." in label:
                return None
            try:
                slug = normalize_subdomain(label)
            except SubdomainError:
                return None
            return HostMatch(HostKind.TENANT_SUBDOMAIN, host, slug)
        if host == base:
            return HostMatch(HostKind.APEX, host)
    if allow_custom_domains and "." in host:
        return HostMatch(HostKind.CUSTOM_DOMAIN, host)
    return None
