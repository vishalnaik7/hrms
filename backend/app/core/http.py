"""HTTP helpers shared by routers."""

import re
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from fastapi import Response

_UNSAFE = re.compile(r"[^A-Za-z0-9._ -]+")


def file_response(content: bytes, content_type: str, filename: str, *, inline: bool = False) -> Response:
    """A private, non-cacheable file download. The user-supplied name is reduced to safe
    characters for the plain ``filename`` and percent-encoded for ``filename*``."""
    plain = _UNSAFE.sub("_", filename).strip(" .")[:150] or "download"
    disposition = "inline" if inline else "attachment"
    return Response(
        content=content,
        media_type=content_type,
        headers={
            "Content-Disposition": f"{disposition}; filename=\"{plain}\"; filename*=UTF-8''{quote(filename[:150])}",
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Security-Policy": "default-src 'none'; sandbox",
        },
    )


def plain_json(value: Any) -> Any:
    """Decimals as strings in dict/list responses built without a response model, matching the
    rest of the API (FastAPI would otherwise turn them into floats)."""
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return {k: plain_json(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [plain_json(v) for v in value]
    return value
