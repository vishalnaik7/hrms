"""Subdomain validation and host classification used for tenant resolution."""

import pytest

from app.tenancy.hostnames import HostKind, SubdomainError, classify_host, normalize_hostname, normalize_subdomain


@pytest.mark.parametrize(
    "raw,expected",
    [("acme", "acme"), ("  Acme-Corp ", "acme-corp"), ("abc", "abc"), ("a1b2c3", "a1b2c3"), ("x" * 40, "x" * 40)],
)
def test_valid_subdomains_are_normalised(raw, expected):
    assert normalize_subdomain(raw) == expected


@pytest.mark.parametrize(
    "raw,message",
    [
        ("", "Enter a subdomain"),
        ("ab", "characters"),
        ("x" * 41, "characters"),
        ("-acme", "single hyphens"),
        ("acme-", "single hyphens"),
        ("ac--me", "single hyphens"),
        ("ac_me", "single hyphens"),
        ("acmé", "single hyphens"),
        ("xn--acme", "punycode"),
        ("acme.example.com", "without dots"),
        ("https://acme", "without dots"),
        ("acme:8080", "without dots"),
        ("ac me", "without dots"),
        ("www", "reserved"),
        ("ADMIN", "reserved"),
        ("platform", "reserved"),
    ],
)
def test_invalid_subdomains_are_rejected(raw, message):
    with pytest.raises(SubdomainError, match=message):
        normalize_subdomain(raw)


def test_extra_reserved_names():
    with pytest.raises(SubdomainError, match="reserved"):
        normalize_subdomain("careers", extra_reserved=frozenset({"careers"}))


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Acme.ConnectHiveCRM.com", "acme.connecthivecrm.com"),
        ("acme.localhost:5173", "acme.localhost"),
        ("acme.example.com.", "acme.example.com"),
        ("[::1]:8000", None),
        ("bad_host.example.com", None),
        ("-bad.example.com", None),
        ("a..b.com", None),
        ("", None),
        ("a" * 64 + ".com", None),
    ],
)
def test_normalize_hostname(raw, expected):
    assert normalize_hostname(raw) == expected


BASES = ("connecthivecrm.com", "localhost")
PLATFORM = ("admin.connecthivecrm.com", "admin.localhost")


def classify(host, **kw):
    return classify_host(host, base_domains=BASES, platform_hosts=PLATFORM, **kw)


def test_tenant_subdomain():
    match = classify("Acme.connecthivecrm.com")
    assert match.kind == HostKind.TENANT_SUBDOMAIN and match.subdomain == "acme"
    assert classify("acme.localhost:5173").subdomain == "acme"


def test_platform_host_wins_over_reserved_subdomain_rule():
    assert classify("admin.connecthivecrm.com").kind == HostKind.PLATFORM
    assert classify("ADMIN.localhost:5173").kind == HostKind.PLATFORM


@pytest.mark.parametrize(
    "host",
    [
        "a.b.connecthivecrm.com",  # nested subdomain
        "www.connecthivecrm.com",  # reserved
        "ab.connecthivecrm.com",  # too short
        "evilconnecthivecrm.com",  # suffix without a dot boundary
        "acme.evil.com",  # unknown domain, custom domains disabled
        "127.0.0.1:8000",
    ],
)
def test_rejected_hosts(host):
    assert classify(host) is None


def test_custom_domain_is_only_a_candidate_when_enabled():
    assert classify("hr.acme.com") is None
    match = classify("hr.acme.com", allow_custom_domains=True)
    assert match.kind == HostKind.CUSTOM_DOMAIN and match.hostname == "hr.acme.com"


def test_bare_base_domain_is_the_public_apex():
    assert classify("connecthivecrm.com").kind == HostKind.APEX
    assert classify("localhost:5173").kind == HostKind.APEX
