"""Server-side payslip PDFs (Phase 9).

Rendered only from the payslip's frozen ``content`` (written when the payroll run was approved and
locked), never recalculated from current salary data. Access is checked by
``payroll_service.get_payslip`` (own payslip, or ``payslips:read:all`` — audited); the file is
generated per request, served with ``no-store`` and named by payslip number only.
"""

from typing import Any

from fpdf import FPDF

BRAND = (255, 121, 0)
INK = (23, 23, 23)
MUTED = (91, 91, 91)


def _t(value: object) -> str:
    return str(value if value is not None else "").encode("latin-1", "replace").decode("latin-1")


def render(number: str, content: dict[str, Any], statutory_note: str | None, payment_status: str) -> bytes:
    cur = content.get("currency", "")
    company = content.get("company", {})
    emp = content.get("employee", {})
    period = content.get("period", {})
    days = content.get("days", {})

    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=18)
    pdf.add_page()
    pdf.set_title(_t(f"Payslip {number}"))
    pdf.set_creator("ConnectHiveCRM")

    pdf.set_font("Helvetica", "B", 16)
    pdf.set_text_color(*BRAND)
    pdf.cell(0, 9, _t(company.get("legal_name") or company.get("name")), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(*INK)
    pdf.set_font("Helvetica", "", 10)
    pdf.cell(
        0,
        6,
        _t(f"Payslip {number} - {period.get('name', '')} - pay date {period.get('pay_date', '')}"),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(2)
    for label, value in (
        ("Employee", f"{emp.get('name', '')} ({emp.get('code', '')})"),
        ("Department", emp.get("department")),
        ("Designation", emp.get("designation")),
        ("Days", f"{days.get('payable', '')} payable of {days.get('period', '')}"),
    ):
        if value:
            pdf.set_text_color(*MUTED)
            pdf.cell(35, 6, _t(label))
            pdf.set_text_color(*INK)
            pdf.cell(0, 6, _t(value), new_x="LMARGIN", new_y="NEXT")

    def section(title: str, lines: list[dict[str, Any]], total_label: str, total: object) -> None:
        pdf.ln(3)
        pdf.set_fill_color(255, 241, 229)
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(130, 7, _t(title), fill=True)
        pdf.cell(0, 7, "Amount", fill=True, align="R", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "", 10)
        for line in lines or [{"name": "None", "amount": ""}]:
            pdf.cell(130, 6, _t(line.get("name"))[:80])
            amount = line.get("amount")
            pdf.cell(0, 6, _t(f"{cur} {amount}" if amount != "" else ""), align="R", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font("Helvetica", "B", 10)
        pdf.cell(130, 7, _t(total_label))
        pdf.cell(0, 7, _t(f"{cur} {total}"), align="R", new_x="LMARGIN", new_y="NEXT")

    section("Earnings", content.get("earnings", []), "Gross", content.get("gross"))
    section("Deductions", content.get("deductions", []), "Total deductions", content.get("total_deductions"))

    pdf.ln(3)
    pdf.set_fill_color(255, 241, 229)
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 10, _t(f"Net pay {cur} {content.get('net')}"), fill=True, new_x="LMARGIN", new_y="NEXT")

    pdf.ln(3)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*MUTED)
    if statutory_note:
        pdf.multi_cell(0, 4, _t(statutory_note), new_x="LMARGIN", new_y="NEXT")
    pdf.multi_cell(
        0,
        4,
        _t(
            f"Payment: {'recorded as paid' if payment_status == 'paid' else 'not yet recorded as paid'}. "
            f"Calculation {content.get('calc_version', '')}; inputs hash {content.get('input_hash', '')}. "
            "Issued from the approved, locked payroll run."
        ),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    return bytes(pdf.output())
