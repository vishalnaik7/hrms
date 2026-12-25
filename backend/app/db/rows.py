"""Small typed helpers for SQLAlchemy result rows."""

from collections.abc import Iterable
from typing import Any


def as_dict(rows: Iterable[Any]) -> dict[Any, Any]:
    """``{first column: second column}`` for two-column rows (typed, unlike ``dict(rows)``)."""
    return {row[0]: row[1] for row in rows}
