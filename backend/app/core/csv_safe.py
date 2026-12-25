"""CSV writing that is safe to open in spreadsheets."""

import csv
import io
from collections.abc import Iterable, Iterator
from typing import Any

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def safe_cell(value: Any) -> str:
    """Neutralise spreadsheet formula injection (OWASP CSV injection guidance)."""
    s = "" if value is None else str(value)
    return "'" + s if s.startswith(_FORMULA_PREFIXES) else s


def stream_csv(header: list[str], rows: Iterable[Iterable[Any]]) -> Iterator[str]:
    """Yield a CSV document chunk by chunk (one header, then rows in batches), so large
    exports never build the whole file in memory."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow([safe_cell(h) for h in header])
    for i, row in enumerate(rows, start=1):
        writer.writerow([safe_cell(v) for v in row])
        if i % 500 == 0:
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate()
    yield buffer.getvalue()
