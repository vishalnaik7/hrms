"""Output formats for queued report runs (Phase 11): CSV (Phase 7), Excel and PDF.

All three are written from the same rows the report produced, after its permission checks, and
every cell goes through ``safe_cell`` so a value starting with ``=``, ``+``, ``-`` or ``@`` can
never become a spreadsheet formula. Excel uses openpyxl's streaming (write-only) mode. PDF is a
plain table rendered with fpdf2 and is limited to ``PDF_MAX_ROWS`` rows — larger results should use
CSV or Excel.
"""

import csv
import io
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime
from typing import Any

from app.core.csv_safe import safe_cell

FORMATS = ("csv", "xlsx", "pdf")
CONTENT_TYPES = {
    "csv": "text/csv",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}
PDF_MAX_ROWS = 2000


class TooManyRows(Exception):
    def __init__(self, limit: int) -> None:
        super().__init__(limit)
        self.limit = limit


def _limited(rows: Iterable[list[Any]], limit: int) -> Iterator[list[str]]:
    for count, row in enumerate(rows, start=1):
        if count > limit:
            raise TooManyRows(limit)
        yield [safe_cell(v) for v in row]


def write(fmt: str, title: str, columns: list[str], rows: Iterable[list[Any]], limit: int) -> tuple[bytes, int]:
    """Render ``rows`` as ``fmt``; returns (bytes, row count). Raises ``TooManyRows``."""
    header = [safe_cell(c) for c in columns]
    if fmt == "pdf":
        limit = min(limit, PDF_MAX_ROWS)
    body = _limited(rows, limit)
    if fmt == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf, lineterminator="\r\n")
        writer.writerow(header)
        n = 0
        for row in body:
            writer.writerow(row)
            n += 1
        return buf.getvalue().encode("utf-8"), n
    if fmt == "xlsx":
        from openpyxl import Workbook  # noqa: PLC0415 - only needed for Excel output

        wb = Workbook(write_only=True)
        ws = wb.create_sheet(title=title[:31] or "Report")
        ws.append(header)
        n = 0
        for row in body:
            ws.append(row)
            n += 1
        out = io.BytesIO()
        wb.save(out)
        return out.getvalue(), n
    if fmt == "pdf":
        return _pdf(title, header, list(body))
    raise ValueError(f"Unknown format {fmt}")


def _pdf(title: str, header: list[str], rows: list[list[str]]) -> tuple[bytes, int]:
    from fpdf import FPDF  # noqa: PLC0415
    from fpdf.fonts import FontFace  # noqa: PLC0415

    pdf = FPDF(orientation="L" if len(header) > 6 else "P", format="A4")
    pdf.set_auto_page_break(auto=True, margin=12)
    pdf.add_page()
    pdf.set_font("Helvetica", "B", 13)
    pdf.cell(0, 8, _latin(title), new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", "", 8)
    stamp = datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")
    pdf.cell(0, 5, _latin(f"Generated {stamp} - {len(rows)} rows"), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    pdf.set_font("Helvetica", "", 7)
    with pdf.table(headings_style=FontFace(emphasis="BOLD", fill_color=(255, 241, 230)), line_height=4) as table:
        table.row([_latin(c) for c in header])
        for row in rows:
            table.row([_latin(c[:120]) for c in row])
    return bytes(pdf.output()), len(rows)


def _latin(value: str) -> str:
    # Core PDF fonts cover Latin-1 only; other characters are replaced rather than failing.
    return value.encode("latin-1", "replace").decode("latin-1")
