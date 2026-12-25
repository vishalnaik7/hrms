"""Invoice PDFs (Phase 9), rendered on the server from the invoice's frozen values only — its
lines, tax components and seller/customer snapshots — so a PDF made today for an old invoice
shows exactly what was issued. Invoices issued before snapshots existed (Phase 2–8) say so.
"""

from datetime import datetime

from fpdf import FPDF

from app.billing.pricing import format_minor
from app.models import Invoice

BRAND = (255, 121, 0)  # ConnectHiveCRM orange
INK = (23, 23, 23)
MUTED = (91, 91, 91)


def _text(value: object) -> str:
    # The core PDF fonts are Latin-1: replace anything else rather than fail.
    return str(value or "").encode("latin-1", "replace").decode("latin-1")


def _date(d: datetime | None) -> str:
    return d.strftime("%d %b %Y") if d else "-"


def render(invoice: Invoice, payment_status: str | None) -> bytes:
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()
    pdf.set_title(_text(f"Invoice {invoice.number}"))
    pdf.set_creator("ConnectHiveCRM")

    seller = invoice.seller_details or {}
    customer = invoice.customer_details or {}

    pdf.set_font("Helvetica", "B", 18)
    pdf.set_text_color(*BRAND)
    pdf.cell(0, 10, _text(seller.get("name") or "ConnectHiveCRM"), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(*MUTED)
    for line in (seller.get("address"), seller.get("tax_id") and f"Tax ID: {seller['tax_id']}"):
        if line:
            pdf.multi_cell(0, 5, _text(line), new_x="LMARGIN", new_y="NEXT")

    pdf.ln(4)
    pdf.set_text_color(*INK)
    pdf.set_font("Helvetica", "B", 14)
    title = "Invoice (simulated - not a real charge)" if invoice.is_simulated else "Invoice"
    pdf.cell(0, 8, _text(title), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    meta = [
        ("Invoice number", invoice.number),
        ("Issue date", _date(invoice.issued_at)),
        ("Due date", _date(invoice.due_at)),
        ("Status", invoice.status + (f" (payment {payment_status})" if payment_status else "")),
    ]
    if invoice.period_start and invoice.period_end:
        meta.append(("Service period", f"{_date(invoice.period_start)} - {_date(invoice.period_end)}"))
    for label, value in meta:
        pdf.set_text_color(*MUTED)
        pdf.cell(40, 6, _text(label))
        pdf.set_text_color(*INK)
        pdf.cell(0, 6, _text(value), new_x="LMARGIN", new_y="NEXT")

    pdf.ln(3)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(0, 6, "Billed to", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    if customer:
        for line in (
            customer.get("name"),
            customer.get("address"),
            ", ".join(x for x in (customer.get("region"), customer.get("country")) if x),
            customer.get("tax_id") and f"Tax ID: {customer['tax_id']}",
        ):
            if line:
                pdf.multi_cell(0, 5, _text(line), new_x="LMARGIN", new_y="NEXT")
    else:
        pdf.set_text_color(*MUTED)
        pdf.multi_cell(0, 5, "Issued before billing details were recorded on invoices.", new_x="LMARGIN", new_y="NEXT")
        pdf.set_text_color(*INK)

    pdf.ln(4)
    pdf.set_fill_color(255, 241, 229)
    pdf.set_font("Helvetica", "B", 10)
    pdf.cell(110, 7, "Description", fill=True)
    pdf.cell(20, 7, "Qty", fill=True, align="R")
    pdf.cell(0, 7, "Amount", fill=True, align="R", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 10)
    for line in sorted(invoice.lines, key=lambda x: x.position):
        pdf.cell(110, 7, _text(line.description)[:70])
        pdf.cell(20, 7, str(line.quantity), align="R")
        pdf.cell(
            0, 7, _text(format_minor(line.amount_minor, invoice.currency)), align="R", new_x="LMARGIN", new_y="NEXT"
        )

    pdf.ln(2)
    totals = [("Subtotal", invoice.subtotal_minor)]
    totals += [
        (
            f"{t['component']} ({t['rate_bp'] / 100:g}% of {format_minor(t['taxable_minor'], invoice.currency)})",
            t["amount_minor"],
        )
        for t in invoice.tax_lines or []
    ]
    if invoice.tax_lines is None and invoice.tax_minor:
        totals.append(("Tax", invoice.tax_minor))
    totals += [("Total", invoice.total_minor), ("Paid", invoice.amount_paid_minor)]
    for label, amount in totals:
        bold = label in ("Total",)
        pdf.set_font("Helvetica", "B" if bold else "", 10)
        pdf.cell(130, 7, _text(label), align="R")
        pdf.cell(0, 7, _text(format_minor(amount, invoice.currency)), align="R", new_x="LMARGIN", new_y="NEXT")

    pdf.ln(4)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*MUTED)
    note = invoice.tax_note or "Issued before jurisdiction tax rules were introduced (flat-rate tax)."
    pdf.multi_cell(0, 4, _text(note), new_x="LMARGIN", new_y="NEXT")
    return bytes(pdf.output())
