"""Jurisdiction-aware tax on subscription invoices (Phase 9).

The application contains **no tax rates**. The platform owner enters effective-dated components
(``tax_rates``) for the seller's country from rules validated by a qualified tax professional,
with an approval note. For each invoice:

1. Seller: ``BILLING_SELLER_*`` settings. Customer: the company's ``billing_tax_profiles`` row
   (falling back to the company profile's country).
2. Supply type: ``cross_border`` if the countries differ; otherwise ``same_region`` or
   ``other_region`` by comparing regions (states). This is the shape Indian GST needs
   (CGST+SGST within a state, IGST across states) without hard-coding any of it.
3. Components effective on the invoice date whose ``applies_to`` is ``any`` or the supply type.
4. Each component: ``taxable × rate_bp / 10 000``, rounded half up to the minor unit.

When no component is configured, the legacy flat ``BILLING_TAX_RATE_BP`` (default 0) applies and
the invoice says so. The result (components, both parties' details, a note) is frozen on the
invoice. Production use requires validation of the configured rules by tax personnel.
"""

import uuid
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from app.billing.pricing import tax_minor
from app.core.config import get_settings
from app.models import BillingTaxProfile, CompanyProfile, TaxRate, Tenant


@dataclass(frozen=True)
class TaxLine:
    component: str
    rate_bp: int
    taxable_minor: int
    amount_minor: int


@dataclass(frozen=True)
class TaxResult:
    lines: tuple[TaxLine, ...]
    seller: dict[str, Any]
    customer: dict[str, Any]
    supply: str
    note: str
    total_minor: int = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "total_minor", sum(line.amount_minor for line in self.lines))

    def snapshot(self) -> list[dict[str, Any]]:
        return [
            {
                "component": t.component,
                "rate_bp": t.rate_bp,
                "taxable_minor": t.taxable_minor,
                "amount_minor": t.amount_minor,
            }
            for t in self.lines
        ]


def seller_details() -> dict[str, Any]:
    s = get_settings()
    return {
        "name": s.billing_seller_name,
        "address": s.billing_seller_address or None,
        "country": s.billing_seller_country,
        "region": s.billing_seller_region or None,
        "tax_id": s.billing_seller_tax_id or None,
    }


def customer_details(db: Session, tenant_id: uuid.UUID) -> dict[str, Any]:
    p = db.get(BillingTaxProfile, tenant_id)
    if p is not None:
        return {
            "name": p.legal_name,
            "address": p.address,
            "country": p.country,
            "region": p.region,
            "tax_id": p.tax_id,
        }
    tenant = db.get_one(Tenant, tenant_id)
    profile = db.scalar(select(CompanyProfile).where(CompanyProfile.tenant_id == tenant_id))
    return {
        "name": (profile.legal_name or profile.display_name) if profile else tenant.name,
        "address": None,
        "country": (profile.country if profile else None) or tenant.country,
        "region": None,
        "tax_id": None,
    }


def supply_type(seller: dict[str, Any], customer: dict[str, Any]) -> str:
    if (customer.get("country") or "").upper() != (seller.get("country") or "").upper():
        return "cross_border"
    if seller.get("region") and customer.get("region") and seller["region"] == customer["region"]:
        return "same_region"
    return "other_region"


def calculate(db: Session, tenant_id: uuid.UUID, taxable_minor: int, on: date) -> TaxResult:
    seller = seller_details()
    customer = customer_details(db, tenant_id)
    supply = supply_type(seller, customer)
    rates = db.scalars(
        select(TaxRate)
        .where(
            TaxRate.country == seller["country"],
            TaxRate.effective_from <= on,
            or_(TaxRate.effective_to.is_(None), TaxRate.effective_to > on),
            TaxRate.applies_to.in_(("any", supply)),
        )
        .order_by(TaxRate.component)
    ).all()
    taxable = max(taxable_minor, 0)
    if rates:
        lines = tuple(TaxLine(r.component, r.rate_bp, taxable, tax_minor(taxable, r.rate_bp)) for r in rates)
        note = f"Tax per configured rules for {seller['country']} ({supply.replace('_', ' ')} supply)."
        return TaxResult(lines, seller, customer, supply, note)
    flat = get_settings().billing_tax_rate_bp
    if flat:
        return TaxResult(
            (TaxLine("Tax", flat, taxable, tax_minor(taxable, flat)),),
            seller,
            customer,
            supply,
            "Flat rate from BILLING_TAX_RATE_BP (no jurisdiction rules configured).",
        )
    return TaxResult((), seller, customer, supply, "No tax configured for this supply; no tax charged.")
