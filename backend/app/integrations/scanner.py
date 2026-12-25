"""Malware scanning of uploaded files (Phase 9).

``DOCUMENT_SCANNER``:
- ``clamav`` — a clamd daemon (the ``clamav`` service of docker compose, or any ClamAV
  deployment) over TCP using clamd's ``INSTREAM`` command. Required in production.
- ``none`` — no scanner (development and tests only). Files stay "not scanned" and are shown as
  such; nothing is ever reported clean without a scan.

A scan returns a ``Verdict``: clean, infected (with the signature name), or error. An error —
the daemon is down, times out, or answers something unexpected — is *never* treated as clean:
the file stays pending and is retried by the worker (fail closed).
"""

import socket
import struct
from dataclasses import dataclass
from functools import lru_cache
from typing import Literal, Protocol

from app.core.config import get_settings

Result = Literal["clean", "infected", "error", "not_scanned"]


@dataclass(frozen=True)
class Verdict:
    result: Result
    # Signature name when infected; a short error description when the scan failed.
    detail: str | None = None
    engine: str | None = None  # e.g. "ClamAV 1.4.3/27800/Tue Oct 28 08:30:00 2026"


class Scanner(Protocol):
    name: str

    def scan(self, data: bytes) -> Verdict: ...
    def version(self) -> str | None: ...


class NoScanner:
    name = "none"

    def scan(self, data: bytes) -> Verdict:
        return Verdict("not_scanned", None, None)

    def version(self) -> str | None:
        return None


class ClamdScanner:
    """clamd over TCP. INSTREAM: chunks prefixed with a 4-byte big-endian length, then a zero
    length; the reply is ``stream: OK`` or ``stream: <Signature> FOUND``."""

    name = "clamav"
    CHUNK = 64 * 1024

    def __init__(self, host: str, port: int, timeout: float = 30.0) -> None:
        self.host, self.port, self.timeout = host, port, timeout

    def _command(self, payload: bytes, chunks: list[bytes] | None = None) -> str:
        with socket.create_connection((self.host, self.port), timeout=self.timeout) as sock:
            sock.sendall(payload)
            for chunk in chunks or []:
                sock.sendall(struct.pack("!L", len(chunk)) + chunk)
            if chunks is not None:
                sock.sendall(struct.pack("!L", 0))
            reply = b""
            while not reply.endswith(b"\0"):
                part = sock.recv(4096)
                if not part:
                    break
                reply += part
        return reply.rstrip(b"\0").decode("utf-8", "replace").strip()

    def version(self) -> str | None:
        try:
            return self._command(b"zVERSION\0")
        except OSError:
            return None

    def scan(self, data: bytes) -> Verdict:
        try:
            engine = self._command(b"zVERSION\0")
            chunks = [data[i : i + self.CHUNK] for i in range(0, len(data), self.CHUNK)] or [b""]
            reply = self._command(b"zINSTREAM\0", chunks)
        except OSError as exc:
            return Verdict("error", f"scanner unavailable ({type(exc).__name__})")
        if reply.endswith(" FOUND"):
            signature = reply.removeprefix("stream:").removesuffix("FOUND").strip()
            return Verdict("infected", signature[:200], engine)
        if reply == "stream: OK":
            return Verdict("clean", None, engine)
        # e.g. "INSTREAM size limit exceeded. ERROR"
        return Verdict("error", reply[:200] or "empty reply", engine)


@lru_cache
def get_scanner() -> Scanner:
    s = get_settings()
    if s.document_scanner == "clamav":
        return ClamdScanner(s.clamav_host, s.clamav_port, s.clamav_timeout_seconds)
    if s.document_scanner == "none":
        return NoScanner()
    raise RuntimeError("unknown document scanner")
