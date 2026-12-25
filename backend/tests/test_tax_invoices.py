"""Jurisdiction-aware tax, invoice snapshots and invoice PDFs (Phase 9).

All rates below are TEST FIXTURES (deliberately odd numbers), not real tax rates. The product
ships with no rates; real ones must be entered from validated rules.
"""

import io
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from app.billing import billing_service, tax
from app.billing.pricing import Line, quote
from app.core.config import get_settings
from app.core.permissions import RoleCode
from app.models import BillingTaxProfile, Subscription, TaxRate
from tests.conftest import auth_headers

TODAY = datetime.now(UTC).date()  # invoices are dated in UTC


@pytest.fixture
def seller_in_mh(monkeypatch):
    s = get_settings()
    monkeypatch.setattr(s, "billing_seller_country", "IN")
    monkeypatch.setattr(s, "billing_seller_region", "MH")
    monkeypatch.setattr(s, "billing_seller_tax_id", "TESTSELLER01")
    monkeypatch.setattr(s, "billing_tax_rate_bp", 0)


def rates(db):
    note = "TEST FIXTURE ONLY - not a real rule"
    db.add_all(
        [
            TaxRate(
                country="IN",
                component="TAX-A",
                rate_bp=450,
                applies_to="same_region",
                effective_from=TODAY - timedelta(days=10),
                approval_note=note,
            ),
            TaxRate(
                country="IN",
                component="TAX-B",
                rate_bp=450,
                applies_to="same_region",
                effective_from=TODAY - timedelta(days=10),
                approval_note=note,
            ),
            TaxRate(
                country="IN",
                component="TAX-C",
                rate_bp=900,
                applies_to="other_region",
                effective_from=TODAY - timedelta(days=10),
                approval_note=note,
            ),
            # Ended yesterday: must not apply.
            TaxRate(
                country="IN",
                component="OLD",
                rate_bp=1234,
                applies_to="any",
                effective_from=TODAY - timedelta(days=100),
                effective_to=TODAY,
                approval_note=note,
            ),
        ]
    )
    db.flush()


def profile(db, fx, region):
    db.add(
        BillingTaxProfile(
            tenant_id=fx.org.id, legal_name="Acme Pvt Ltd", tax_id="TESTBUYER01", country="IN", region=region
        )
    )
    db.flush()


def test_components_follow_the_supply_type(db, acme, seller_in_mh):
    rates(db)
    profile(db, acme, "MH")
    same = tax.calculate(db, acme.org.id, 100_001, TODAY)
    assert same.supply == "same_region"
    assert [(t.component, t.amount_minor) for t in same.lines] == [("TAX-A", 4500), ("TAX-B", 4500)]  # half up
    assert same.total_minor == 9000 and same.customer["tax_id"] == "TESTBUYER01"
    db.get(BillingTaxProfile, acme.org.id).region = "KA"
    db.flush()
    other = tax.calculate(db, acme.org.id, 100_000, TODAY)
    assert other.supply == "other_region" and [(t.component, t.amount_minor) for t in other.lines] == [("TAX-C", 9000)]
    db.get(BillingTaxProfile, acme.org.id).country = "SG"
    db.flush()
    abroad = tax.calculate(db, acme.org.id, 100_000, TODAY)
    assert abroad.supply == "cross_border" and abroad.lines == () and "No tax configured" in abroad.note
    # The ended rate applied on an earlier date only.
    assert any(t.component == "OLD" for t in tax.calculate(db, acme.org.id, 100, TODAY - timedelta(days=50)).lines)


def test_no_rules_means_no_invented_tax(db, acme, seller_in_mh):
    result = tax.calculate(db, acme.org.id, 50_000, TODAY)
    assert result.lines == () and result.total_minor == 0
    get_settings().billing_tax_rate_bp = 1800  # legacy flat setting still honoured, and labelled
    try:
        flat = tax.calculate(db, acme.org.id, 50_000, TODAY)
        assert [(t.component, t.amount_minor) for t in flat.lines] == [
            ("Tax", 9000)
        ] and "BILLING_TAX_RATE_BP" in flat.note
    finally:
        get_settings().billing_tax_rate_bp = 0


def test_invoices_freeze_tax_and_parties(db, acme, seller_in_mh):
    rates(db)
    profile(db, acme, "MH")
    sub = db.scalar(select(Subscription).where(Subscription.tenant_id == acme.org.id))
    now = datetime.now(UTC)
    inv = billing_service.create_invoice(
        db,
        sub,
        quote("INR", [Line("Growth plan", 200_000)], 0),
        purpose="checkout",
        target=None,
        now=now,
        provider_name="mock",
        simulated=True,
    )
    assert (inv.subtotal_minor, inv.tax_minor, inv.total_minor) == (200_000, 18_000, 218_000)
    assert [t["component"] for t in inv.tax_lines] == ["TAX-A", "TAX-B"]
    assert inv.seller_details["tax_id"] == "TESTSELLER01" and inv.customer_details["name"] == "Acme Pvt Ltd"
    assert [line.description for line in inv.lines][-2:] == ["TAX-A (4.5%)", "TAX-B (4.5%)"]
    # Later changes do not touch the issued invoice.
    db.get(BillingTaxProfile, acme.org.id).legal_name = "Renamed Ltd"
    for r in db.scalars(select(TaxRate)):
        r.rate_bp = 0
    db.flush()
    db.refresh(inv)
    assert inv.tax_minor == 18_000 and inv.customer_details["name"] == "Acme Pvt Ltd"


def test_invoice_pdf_access_and_content(client, db, acme, globex, owner, seller_in_mh):
    from pypdf import PdfReader  # noqa: PLC0415 - test-only

    rates(db)
    profile(db, acme, "KA")
    sub = db.scalar(select(Subscription).where(Subscription.tenant_id == acme.org.id))
    inv = billing_service.create_invoice(
        db,
        sub,
        quote("INR", [Line("Growth plan", 100_000)], 0),
        purpose="checkout",
        target=None,
        now=datetime.now(UTC),
        provider_name="mock",
        simulated=True,
    )
    admin = auth_headers(acme.users[RoleCode.COMPANY_ADMIN])
    r = client.get(f"/api/v1/company/subscription/invoices/{inv.id}/pdf", headers=admin)
    assert r.status_code == 200 and r.headers["content-type"] == "application/pdf"
    assert "no-store" in r.headers["cache-control"]
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(r.content)).pages)
    for expected in (
        inv.number,
        "TAX-C (9% of INR 1,000.00)",
        "INR 1,090.00",
        "TESTBUYER01",
        "TESTSELLER01",
        "simulated",
    ):
        assert expected in text, expected
    g = auth_headers(globex.users[RoleCode.COMPANY_ADMIN])
    assert client.get(f"/api/v1/company/subscription/invoices/{inv.id}/pdf", headers=g).status_code == 404
    assert client.get(f"/api/v1/platform/invoices/{inv.id}/pdf", headers=auth_headers(owner)).status_code == 200


def test_tax_rate_administration(client, db, owner, acme):
    h = auth_headers(owner)
    body = {
        "country": "IN",
        "component": "FIXT",
        "rate_bp": 700,
        "applies_to": "any",
        "effective_from": TODAY.isoformat(),
        "approval_note": "TEST FIXTURE ONLY",
    }
    assert (
        client.post("/api/v1/platform/tax-rates", json={**body, "approval_note": "short"}, headers=h).status_code == 422
    )
    r = client.post("/api/v1/platform/tax-rates", json=body, headers=h)
    assert r.status_code == 201, r.text
    assert client.post("/api/v1/platform/tax-rates", json=body, headers=h).status_code == 409  # overlap
    end = client.post(
        f"/api/v1/platform/tax-rates/{r.json()['id']}/end",
        json={"effective_to": (TODAY + timedelta(days=30)).isoformat()},
        headers=h,
    )
    assert end.status_code == 200
    # Companies manage their own tax profile only.

    admin = auth_headers(acme.users[RoleCode.COMPANY_ADMIN])
    put = client.put(
        "/api/v1/company/billing/tax-profile",
        json={"legal_name": "Acme Pvt Ltd", "tax_id": "TESTBUYER01", "country": "IN", "region": "MH"},
        headers=admin,
    )
    assert put.status_code == 200 and put.json()["region"] == "MH"
    assert client.post("/api/v1/platform/tax-rates", json=body, headers=admin).status_code in (401, 403, 404)
    assert (
        client.put(
            "/api/v1/company/billing/tax-profile",
            json={"legal_name": "X", "country": "IN"},
            headers=auth_headers(acme.users[RoleCode.EMPLOYEE]),
        ).status_code
        == 403
    )
