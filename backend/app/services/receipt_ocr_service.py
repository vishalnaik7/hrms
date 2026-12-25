"""Receipt scans: reading merchant, date, amount, currency and tax from an uploaded receipt
(Phase 19).

Reading is done by a *provider adapter*:

* ``pdf_text`` (built in): reads the text layer of a PDF receipt (e-mailed invoices, e-receipts)
  with pypdf and extracts fields with patterns, each with a confidence score. It is text
  extraction, not optical character recognition.
* Images (photos and scans) need an OCR provider. None is configured (``RECEIPT_OCR_PROVIDER`` is
  ``none``), so image receipts are stored with status ``ocr_unavailable`` and the employee types
  the values. Live OCR is BLOCKED until a provider is contracted and verified; nothing is
  simulated.

Whatever is read stays *unverified* until the employee confirms or corrects it; only confirmed
scans become expense items, and an expense claim still goes through the normal approval workflow.
Nothing is approved because of a scan. Possible duplicates (the same file, or the same merchant,
date and amount) are flagged for the approver, never silently dropped.
"""

import io
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import ExpenseCategory, ExpenseClaim, ExpenseItem, ReceiptScan, StoredFile
from app.services import audit_service, expense_service
from app.services.schedule_service import local_today

FIELDS = ("merchant", "date", "amount", "currency", "tax")


@dataclass
class Extraction:
    provider: str
    status: str  # extracted | no_text | ocr_unavailable
    fields: dict[str, dict[str, Any]] = field(default_factory=dict)


class ReceiptReader(Protocol):
    name: str

    def read(self, data: bytes, content_type: str) -> Extraction: ...


# --- built-in PDF text reader ------------------------------------------------------------------

_CURRENCIES = {
    "₹": "INR",
    "RS": "INR",
    "INR": "INR",
    "$": "USD",
    "USD": "USD",
    "€": "EUR",
    "EUR": "EUR",
    "£": "GBP",
    "GBP": "GBP",
}
# A money amount, not a percentage ("GST 5% INR 12.50" is 12.50).
_NUMBER = re.compile(r"(?<![0-9.])([0-9][0-9,]*(?:\.[0-9]{1,2})?)(?![0-9]*\s*%)")
_TOTAL = re.compile(r"(?i)\b(grand\s+total|total\s+amount|amount\s+paid|total\s+due|net\s+amount|total)\b")
_TAX = re.compile(r"(?i)\b(gst|igst|cgst|sgst|vat|tax)\b")
_DATES = [
    (re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b"), "ymd"),
    (re.compile(r"\b(\d{1,2})[/.-](\d{1,2})[/.-](\d{4})\b"), "dmy"),
    (
        re.compile(r"\b(\d{1,2})\s+(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?,?\s+(\d{4})\b", re.I),
        "dMy",
    ),
]
_MONTHS = {
    m: i for i, m in enumerate(("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), 1)
}


def _money(raw: str) -> Decimal | None:
    try:
        value = Decimal(raw.replace(",", ""))
    except InvalidOperation:
        return None
    return value if value > 0 else None


def _last_amount(line: str, start: int) -> Decimal | None:
    """The last money amount on a line after a label (receipts print the amount at the end)."""
    found = [v for m in _NUMBER.finditer(line, start) if (v := _money(m[1])) is not None]
    return found[-1] if found else None


def _find_date(text: str) -> tuple[date, float] | None:
    for pattern, kind in _DATES:
        for m in pattern.finditer(text):
            try:
                if kind == "ymd":
                    d = date(int(m[1]), int(m[2]), int(m[3]))
                elif kind == "dmy":
                    d = date(int(m[3]), int(m[2]), int(m[1]))
                else:
                    d = date(int(m[3]), _MONTHS[m[2].lower()[:3]], int(m[1]))
            except ValueError:
                continue
            # Unambiguous forms score higher than day/month numbers that could be swapped.
            return d, 0.9 if kind in ("ymd", "dMy") or int(m[1]) > 12 else 0.6
    return None


def extract_fields(text: str) -> dict[str, dict[str, Any]]:
    """Pattern extraction from receipt text, each value with a confidence between 0 and 1."""
    out: dict[str, dict[str, Any]] = {}
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if lines:
        first = next(
            (
                ln
                for ln in lines[:5]
                if re.search(r"[A-Za-z]{3}", ln) and not re.search(r"(?i)invoice|receipt|bill|tax", ln)
            ),
            None,
        )
        if first:
            out["merchant"] = {"value": first[:120], "confidence": 0.5}
    totals = [(m[1].lower(), v) for ln in lines if (m := _TOTAL.search(ln)) and (v := _last_amount(ln, m.end()))]
    if totals:
        preferred = [v for label, v in totals if label != "total"] or [v for _, v in totals]
        value = max(preferred) if preferred else None
        if value is not None:
            out["amount"] = {"value": str(value), "confidence": 0.85 if len(set(preferred)) == 1 else 0.6}
    found_tax = [_last_amount(ln, m.end()) for ln in lines if (m := _TAX.search(ln)) and not _TOTAL.search(ln)]
    tax = [t for t in found_tax if t is not None and ("amount" not in out or t < Decimal(out["amount"]["value"]))]
    if tax:
        out["tax"] = {"value": str(sum(tax, Decimal("0"))), "confidence": 0.6 if len(tax) > 1 else 0.7}
    found = _find_date(text)
    if found:
        out["date"] = {"value": found[0].isoformat(), "confidence": found[1]}
    upper = text.upper()
    for symbol, code in _CURRENCIES.items():
        if symbol in upper:
            out["currency"] = {"value": code, "confidence": 0.8 if len(symbol) == 3 else 0.6}
            break
    return out


class PdfTextReader:
    name = "pdf_text"

    def read(self, data: bytes, content_type: str) -> Extraction:
        from pypdf import PdfReader  # noqa: PLC0415

        try:
            reader = PdfReader(io.BytesIO(data))
            text = "\n".join((page.extract_text() or "") for page in reader.pages[:3])
        except Exception:  # noqa: BLE001 - a malformed PDF is simply unreadable
            text = ""
        if len(text.strip()) < 10:
            return Extraction(provider=self.name, status="no_text")
        return Extraction(provider=self.name, status="extracted", fields=extract_fields(text))


class NoOcrProvider:
    """Images need optical character recognition, and no provider is configured."""

    name = "none"

    def read(self, data: bytes, content_type: str) -> Extraction:
        return Extraction(provider=self.name, status="ocr_unavailable")


def reader_for(content_type: str) -> ReceiptReader:
    if content_type == "application/pdf":
        return PdfTextReader()
    provider = get_settings().receipt_ocr_provider
    if provider != "none":
        # A provider name without an adapter would be a fake integration: refuse instead.
        raise ConflictError(
            f"OCR provider '{provider}' is not available in this build", code="ocr_provider_unavailable"
        )
    return NoOcrProvider()


# --- service -----------------------------------------------------------------------------------


def _now() -> datetime:
    return datetime.now(UTC)


def _employee(ctx: AuthContext) -> uuid.UUID:
    if not ctx.has(Perm.EXPENSES_SUBMIT):
        raise PermissionDeniedError("You cannot submit expenses")
    if ctx.employee_id is None:
        raise PermissionDeniedError("Your account is not linked to an employee record", code="no_employee_record")
    return ctx.employee_id


def _out(db: Session, s: ReceiptScan) -> dict[str, Any]:
    name = db.scalar(select(StoredFile.original_name).where(StoredFile.id == s.file_id))
    return {
        "id": s.id,
        "status": s.status,
        "provider": s.provider,
        "verified": s.status == "confirmed",
        "file_name": name,
        "extracted": s.extracted,
        "merchant": s.merchant,
        "receipt_date": s.receipt_date,
        "amount": s.amount,
        "currency": s.currency,
        "tax_amount": s.tax_amount,
        "corrected_fields": s.corrected_fields,
        "confirmed_at": s.confirmed_at,
        "duplicate_reason": s.duplicate_reason,
        "expense_item_id": s.expense_item_id,
        "created_at": s.created_at,
    }


def _own(db: Session, ctx: AuthContext, scan_id: uuid.UUID, *, lock: bool = False) -> ReceiptScan:
    emp = _employee(ctx)
    q = select(ReceiptScan).where(
        ReceiptScan.id == scan_id, ReceiptScan.tenant_id == ctx.tenant_id, ReceiptScan.employee_id == emp
    )
    s = db.scalar(q.with_for_update() if lock else q)
    if s is None:
        raise NotFoundError("Receipt not found")
    return s


def upload(db: Session, ctx: AuthContext, *, data: bytes, filename: str | None) -> dict[str, Any]:
    emp = _employee(ctx)
    stored = expense_service.store_receipt(db, ctx, data, filename)
    result = reader_for(stored.content_type).read(data, stored.content_type)
    # Same file uploaded before by anyone in the company: flag for the approver (the employee is
    # told only that it was seen before).
    earlier = db.scalar(
        select(ReceiptScan.id)
        .where(
            ReceiptScan.tenant_id == ctx.tenant_id,
            ReceiptScan.sha256 == stored.sha256,
            ReceiptScan.status != "discarded",
        )
        .order_by(ReceiptScan.created_at)
        .limit(1)
    )
    s = ReceiptScan(
        tenant_id=ctx.tenant_id,
        employee_id=emp,
        file_id=stored.id,
        sha256=stored.sha256,
        uploaded_by=ctx.user_id,
        status=result.status,
        provider=result.provider,
        extracted=result.fields,
        duplicate_of=earlier,
        duplicate_reason="same_file" if earlier else None,
    )
    db.add(s)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="expense.receipt_scanned",
        resource_type="receipt_scan",
        resource_id=s.id,
        metadata={
            "provider": s.provider,
            "status": s.status,
            "fields": sorted(result.fields),
            "duplicate": s.duplicate_reason,
        },
    )
    db.commit()
    return _out(db, s)


def list_mine(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    emp = _employee(ctx)
    rows = db.scalars(
        select(ReceiptScan)
        .where(
            ReceiptScan.tenant_id == ctx.tenant_id, ReceiptScan.employee_id == emp, ReceiptScan.status != "discarded"
        )
        .order_by(ReceiptScan.created_at.desc())
        .limit(100)
    )
    return [_out(db, s) for s in rows]


def get(db: Session, ctx: AuthContext, scan_id: uuid.UUID) -> dict[str, Any]:
    return _out(db, _own(db, ctx, scan_id))


def _possible_duplicate(db: Session, s: ReceiptScan) -> uuid.UUID | None:
    """Another confirmed receipt or expense of this employee with the same merchant, date and
    amount."""
    if s.receipt_date is None or s.amount is None:
        return None
    other = db.scalar(
        select(ReceiptScan.id).where(
            ReceiptScan.tenant_id == s.tenant_id,
            ReceiptScan.employee_id == s.employee_id,
            ReceiptScan.id != s.id,
            ReceiptScan.status == "confirmed",
            ReceiptScan.receipt_date == s.receipt_date,
            ReceiptScan.amount == s.amount,
            ReceiptScan.merchant.ilike(s.merchant or ""),
        )
    )
    if other:
        return other
    item = db.scalar(
        select(ExpenseItem.id)
        .join(ExpenseClaim, ExpenseClaim.id == ExpenseItem.claim_id)
        .where(
            ExpenseClaim.tenant_id == s.tenant_id,
            ExpenseClaim.employee_id == s.employee_id,
            ExpenseClaim.status.notin_(("cancelled", "rejected")),
            ExpenseItem.expense_date == s.receipt_date,
            ExpenseItem.amount == s.amount,
        )
    )
    return s.id if item else None


def confirm(db: Session, ctx: AuthContext, scan_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    """The employee checks (and corrects) what was read. Required before any use."""
    s = _own(db, ctx, scan_id, lock=True)
    if s.status in ("confirmed", "discarded") and s.expense_item_id is not None:
        raise ConflictError("This receipt is already on an expense", code="already_used")
    if s.status == "discarded":
        raise ConflictError("This receipt was discarded", code="discarded")
    if data["receipt_date"] > local_today(db, ctx.tenant_id):
        raise ValidationFailedError("A receipt cannot be dated in the future", details=[{"field": "receipt_date"}])
    if data.get("tax_amount") is not None and data["tax_amount"] > data["amount"]:
        raise ValidationFailedError("Tax cannot exceed the amount", details=[{"field": "tax_amount"}])
    confirmed = {
        "merchant": data["merchant"].strip(),
        "date": data["receipt_date"].isoformat(),
        "amount": str(data["amount"]),
        "currency": data["currency"].upper(),
        "tax": str(data["tax_amount"]) if data.get("tax_amount") is not None else None,
    }
    corrected = []
    for key in FIELDS:
        read = (s.extracted.get(key) or {}).get("value")
        if read is not None and str(read) != str(confirmed[key]):
            if key in ("amount", "tax"):
                try:
                    if confirmed[key] is not None and Decimal(str(read)) == Decimal(str(confirmed[key])):
                        continue
                except InvalidOperation:
                    pass
            corrected.append(key)
    s.merchant, s.receipt_date, s.amount = confirmed["merchant"], data["receipt_date"], data["amount"]
    s.currency, s.tax_amount = confirmed["currency"], data.get("tax_amount")
    s.corrected_fields = corrected
    s.status, s.confirmed_by, s.confirmed_at = "confirmed", ctx.user_id, _now()
    dup = _possible_duplicate(db, s)
    if dup and s.duplicate_reason is None:
        s.duplicate_of = dup if dup != s.id else None
        s.duplicate_reason = "same_merchant_date_amount"
    audit_service.record(
        db,
        ctx=ctx,
        action="expense.receipt_confirmed",
        resource_type="receipt_scan",
        resource_id=s.id,
        metadata={"corrected": corrected, "duplicate": s.duplicate_reason},
    )
    db.commit()
    return _out(db, s)


def discard(db: Session, ctx: AuthContext, scan_id: uuid.UUID) -> None:
    s = _own(db, ctx, scan_id, lock=True)
    if s.expense_item_id is not None:
        raise ConflictError("This receipt is already on an expense; remove the expense first", code="already_used")
    s.status = "discarded"
    db.commit()


def to_item(
    db: Session, ctx: AuthContext, scan_id: uuid.UUID, *, claim_id: uuid.UUID, category_id: uuid.UUID, description: str
):
    """Add a confirmed receipt to a draft claim as an expense with the confirmed values."""
    s = _own(db, ctx, scan_id, lock=True)
    if s.status != "confirmed":
        raise ConflictError("Check and confirm what was read from the receipt first", code="receipt_unverified")
    if s.expense_item_id is not None and db.get(ExpenseItem, s.expense_item_id) is not None:
        raise ConflictError("This receipt is already on an expense", code="already_used")
    claim = db.scalar(select(ExpenseClaim).where(ExpenseClaim.id == claim_id, ExpenseClaim.tenant_id == ctx.tenant_id))
    if claim is None or claim.employee_id != ctx.employee_id:
        raise NotFoundError("Expense claim not found")
    if claim.status != "draft":
        raise ConflictError("Only draft claims can be changed", code="claim_not_draft")
    if s.currency != claim.currency:
        raise ConflictError(
            f"The receipt is in {s.currency}; this claim is in {claim.currency}", code="currency_mismatch"
        )
    cat = db.get(ExpenseCategory, category_id)
    if cat is None or cat.tenant_id != ctx.tenant_id or cat.status != "active":
        raise ValidationFailedError("Choose an active expense category")
    assert s.receipt_date is not None and s.amount is not None
    item = ExpenseItem(
        tenant_id=ctx.tenant_id,
        claim_id=claim.id,
        category_id=cat.id,
        expense_date=s.receipt_date,
        description=description.strip()[:300],
        merchant=s.merchant,
        amount=s.amount,
        receipt_file_id=s.file_id,
    )
    db.add(item)
    db.flush()
    s.expense_item_id = item.id
    expense_service._recompute_total(db, claim)  # noqa: SLF001 - same module family
    audit_service.record(
        db,
        ctx=ctx,
        action="expense.item_from_receipt",
        resource_type="expense_claim",
        resource_id=claim.id,
        metadata={
            "scan_id": str(s.id),
            "item_id": str(item.id),
            "corrected": s.corrected_fields,
            "duplicate": s.duplicate_reason,
        },
    )
    db.commit()
    return expense_service.get_claim(db, ctx, claim.id)


def claim_checks(db: Session, ctx: AuthContext, claim_id: uuid.UUID) -> list[dict[str, Any]]:
    """For approvers: per expense, whether it came from a receipt scan, what the employee
    corrected and any duplicate flag. Visibility follows the claim."""
    claim = expense_service._claim(db, ctx, claim_id)  # noqa: SLF001 - reuses the claim's access rules
    rows = db.execute(
        select(ExpenseItem.id, ExpenseItem.description, ReceiptScan)
        .join(ReceiptScan, ReceiptScan.expense_item_id == ExpenseItem.id)
        .where(ExpenseItem.claim_id == claim.id)
    ).all()
    return [
        {
            "item_id": item_id,
            "description": desc,
            "provider": s.provider,
            "read_status": s.status,
            "confirmed_at": s.confirmed_at,
            "corrected_fields": s.corrected_fields,
            "duplicate_reason": s.duplicate_reason,
        }
        for item_id, desc, s in rows
    ]
