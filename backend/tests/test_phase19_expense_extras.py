"""Phase 19, batch 4: receipt scans (OCR adapter) and mileage claims."""

from datetime import date, timedelta
from decimal import Decimal

import pytest
from fpdf import FPDF
from sqlalchemy import select

from app.core.permissions import RoleCode as R
from app.models import AuditLog, ExpenseClaim, ReceiptScan
from app.services import receipt_ocr_service
from tests.conftest import auth_headers
from tests.test_company_admin import png_bytes

X = "/api/v1/expenses"


def h(fx, role):
    return auth_headers(fx.users[role])


def receipt_pdf(lines: list[str]) -> bytes:
    pdf = FPDF()
    pdf.add_page()
    pdf.set_font("Helvetica", size=12)
    for line in lines:
        pdf.cell(0, 8, line, new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())


RECEIPT = [
    "Blue Tokai Coffee",
    "Tax invoice",
    "Date: 2026-03-05",
    "Latte INR 250.00",
    "GST 5% INR 12.50",
    "Total INR 262.50",
]


@pytest.fixture
def category(client, acme):
    r = client.post(
        f"{X}/categories",
        json={"name": "Meals", "code": "MEAL", "receipt_required_above": "100"},
        headers=h(acme, R.FINANCE),
    )
    assert r.status_code == 201, r.text
    return r.json()


def new_claim(client, user, title="March expenses"):
    r = client.post(f"{X}/claims", json={"title": title}, headers=auth_headers(user))
    assert r.status_code == 201, r.text
    return r.json()


def upload(client, user, data, name="receipt.pdf"):
    return client.post(f"{X}/receipts", files={"file": (name, data)}, headers=auth_headers(user))


def test_pattern_extraction_with_confidence():
    out = receipt_ocr_service.extract_fields("\n".join(RECEIPT))
    assert out["amount"]["value"] == "262.50" and out["amount"]["confidence"] >= 0.6
    assert out["date"]["value"] == "2026-03-05" and out["currency"]["value"] == "INR"
    assert out["tax"]["value"] == "12.50" and out["merchant"]["value"] == "Blue Tokai Coffee"
    assert all(0 < f["confidence"] <= 1 for f in out.values())


def test_pdf_receipt_is_read_but_unverified_until_confirmed(client, db, acme, category):
    user = acme.users[R.EMPLOYEE]
    r = upload(client, user, receipt_pdf(RECEIPT))
    assert r.status_code == 201, r.text
    scan = r.json()
    assert scan["provider"] == "pdf_text" and scan["status"] == "extracted" and scan["verified"] is False
    assert scan["extracted"]["amount"]["value"] == "262.50"
    claim = new_claim(client, user)
    # Unconfirmed values cannot become an expense.
    body = {"claim_id": claim["id"], "category_id": category["id"], "description": "Team coffee"}
    r = client.post(f"{X}/receipts/{scan['id']}/expense", json=body, headers=auth_headers(user))
    assert r.status_code == 409 and r.json()["error"]["code"] == "receipt_unverified"

    # The employee corrects the amount; the correction is recorded.
    r = client.post(
        f"{X}/receipts/{scan['id']}/confirm",
        json={
            "merchant": "Blue Tokai Coffee",
            "receipt_date": "2026-03-05",
            "amount": "260.00",
            "currency": "INR",
            "tax_amount": "12.50",
        },
        headers=auth_headers(user),
    )
    assert r.status_code == 200, r.text
    assert r.json()["verified"] and r.json()["corrected_fields"] == ["amount"]
    r = client.post(f"{X}/receipts/{scan['id']}/expense", json=body, headers=auth_headers(user))
    assert r.status_code == 200, r.text
    item = r.json()["items"][0]
    assert Decimal(item["amount"]) == Decimal("260.00") and item["has_receipt"]
    # Used once only.
    assert client.post(f"{X}/receipts/{scan['id']}/expense", json=body, headers=auth_headers(user)).status_code == 409

    # Nothing is approved automatically: the claim is still a draft until submitted and decided.
    assert db.get(ExpenseClaim, claim["id"]).status == "draft"
    sub = client.post(f"{X}/claims/{claim['id']}/submit", headers=auth_headers(user)).json()
    assert sub["status"] not in ("approved", "reimbursed")
    checks = client.get(f"{X}/claims/{claim['id']}/receipt-checks", headers=h(acme, R.MANAGER)).json()
    assert checks[0]["corrected_fields"] == ["amount"] and checks[0]["provider"] == "pdf_text"


def test_image_receipts_have_no_live_ocr(client, acme):
    user = acme.users[R.EMPLOYEE]
    r = upload(client, user, png_bytes(), "photo.png")
    assert r.status_code == 201, r.text
    assert r.json()["status"] == "ocr_unavailable" and r.json()["provider"] == "none" and r.json()["extracted"] == {}


def test_duplicates_are_flagged_and_scans_are_private(client, db, acme, globex, category):
    user = acme.users[R.EMPLOYEE]
    data = receipt_pdf(RECEIPT)
    first = upload(client, user, data).json()
    again = upload(client, user, data).json()
    assert first["duplicate_reason"] is None and again["duplicate_reason"] == "same_file"
    values = {"merchant": "Blue Tokai Coffee", "receipt_date": "2026-03-05", "amount": "262.50", "currency": "INR"}
    client.post(f"{X}/receipts/{first['id']}/confirm", json=values, headers=auth_headers(user))
    other = upload(client, user, receipt_pdf([*RECEIPT, "Table 4"])).json()
    r = client.post(f"{X}/receipts/{other['id']}/confirm", json=values, headers=auth_headers(user))
    assert r.json()["duplicate_reason"] == "same_merchant_date_amount"

    # Another employee, the manager, and another company cannot open it.
    for headers in (h(acme, R.MANAGER), h(acme, R.HR_ADMIN), h(globex, R.COMPANY_ADMIN)):
        assert client.get(f"{X}/receipts/{first['id']}", headers=headers).status_code in (403, 404)
    # Future dates are refused.
    bad = dict(values, receipt_date=(date.today() + timedelta(days=3)).isoformat())
    assert client.post(f"{X}/receipts/{other['id']}/confirm", json=bad, headers=auth_headers(user)).status_code == 422
    assert db.scalar(select(AuditLog).where(AuditLog.action == "expense.receipt_scanned"))
    assert db.scalars(select(ReceiptScan)).all()


# --- mileage -----------------------------------------------------------------------------------


@pytest.fixture
def mileage(client, acme):
    fin = h(acme, R.FINANCE)
    cat = client.post(f"{X}/categories", json={"name": "Mileage", "code": "MIL"}, headers=fin).json()
    r = client.put(
        f"{X}/mileage/settings",
        json={"category_id": cat["id"], "evidence_required_above_km": "100", "max_km_per_trip": "500"},
        headers=fin,
    )
    assert r.status_code == 200, r.text
    r = client.post(
        f"{X}/mileage/rates",
        json={"vehicle_type": "car", "rate_per_km": "9.5", "currency": "INR", "effective_from": "2026-01-01"},
        headers=fin,
    )
    assert r.status_code == 201, r.text
    return {"category": cat, "rate": r.json()}


TRIP = {
    "trip_date": "2026-03-10",
    "purpose": "Client meeting",
    "start_location": "Office, Baner",
    "end_location": "Client site, Hinjewadi",
    "distance_km": "12.4",
    "round_trip": True,
    "vehicle_type": "car",
}


def test_mileage_amount_is_computed_by_the_server(client, acme, mileage):
    user = acme.users[R.EMPLOYEE]
    claim = new_claim(client, user, "Travel March")
    r = client.post(f"{X}/claims/{claim['id']}/trips", json=dict(TRIP, amount="99999"), headers=auth_headers(user))
    assert r.status_code == 201, r.text
    trip = r.json()
    assert Decimal(trip["billable_km"]) == Decimal("24.80") and Decimal(trip["amount"]) == Decimal("235.60")
    detail = client.get(f"{X}/claims/{claim['id']}", headers=auth_headers(user)).json()
    assert Decimal(detail["total_amount"]) == Decimal("235.60")
    # Validation: no rate for the vehicle, future date, distance limits, same place.
    for bad in (
        dict(TRIP, vehicle_type="motorcycle"),
        dict(TRIP, trip_date=(date.today() + timedelta(days=2)).isoformat()),
        dict(TRIP, distance_km="600"),
        dict(TRIP, end_location="office, baner"),
    ):
        assert client.post(f"{X}/claims/{claim['id']}/trips", json=bad, headers=auth_headers(user)).status_code in (
            409,
            422,
        )
    # Rates cannot overlap; only expenses:manage may set them.
    rate = {"vehicle_type": "car", "rate_per_km": "10", "currency": "INR", "effective_from": "2026-02-01"}
    assert client.post(f"{X}/mileage/rates", json=rate, headers=h(acme, R.FINANCE)).status_code == 409
    assert client.post(f"{X}/mileage/rates", json=rate, headers=auth_headers(user)).status_code == 403


def test_mileage_evidence_rule_and_manager_approval(client, acme, globex, mileage):
    user = acme.users[R.EMPLOYEE]
    claim = new_claim(client, user, "Long trip")
    trip = client.post(
        f"{X}/claims/{claim['id']}/trips",
        json=dict(TRIP, distance_km="80", round_trip=True),
        headers=auth_headers(user),
    ).json()
    sub = client.post(f"{X}/claims/{claim['id']}/submit", headers=auth_headers(user))
    assert sub.status_code == 422  # 160 km is over the 100 km evidence threshold
    # Other people cannot add trips or evidence to this claim.
    assert client.post(f"{X}/claims/{claim['id']}/trips", json=TRIP, headers=h(acme, R.MANAGER)).status_code == 404
    assert client.get(f"{X}/claims/{claim['id']}/trips", headers=h(globex, R.COMPANY_ADMIN)).status_code in (403, 404)

    r = client.post(
        f"{X}/claims/{claim['id']}/trips/{trip['id']}/evidence",
        files={"file": ("map.png", png_bytes())},
        headers=auth_headers(user),
    )
    assert r.status_code == 200 and r.json()["has_evidence"]
    sub = client.post(f"{X}/claims/{claim['id']}/submit", headers=auth_headers(user))
    assert sub.status_code == 200, sub.text
    trips = client.get(f"{X}/claims/{claim['id']}/trips", headers=h(acme, R.MANAGER)).json()
    assert trips[0]["start_location"] == TRIP["start_location"]
    r = client.post(f"{X}/claims/{claim['id']}/decision", json={"action": "approve"}, headers=h(acme, R.MANAGER))
    assert r.status_code == 200, r.text

    report = client.get(
        f"{X}/mileage/report", params={"start": "2026-03-01", "end": "2026-03-31"}, headers=h(acme, R.FINANCE)
    )
    assert report.status_code == 200
    row = report.json()[0]
    assert (
        row["trips"] == 1 and Decimal(row["km"]) == Decimal("160.00") and Decimal(row["amount"]) == Decimal("1520.00")
    )
    assert (
        client.get(
            f"{X}/mileage/report", params={"start": "2026-03-01", "end": "2026-03-31"}, headers=auth_headers(user)
        ).status_code
        == 403
    )
