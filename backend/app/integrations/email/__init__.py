"""E-mail delivery behind a small adapter interface.

Backends:
- ``console``: logs each message (without the body, which may contain a token) and keeps
  it in an in-memory outbox. Used by tests and local runs without a mail server.
- ``smtp``: sends over SMTP. In docker compose this points at Mailpit, which captures
  every message at http://localhost:8025 and delivers nothing.

No production provider is configured yet; real delivery must be configured and tested
before e-mail can be relied on.

Callers send *after* their database transaction commits (FastAPI background tasks), so
a slow or failing mail server never holds a transaction open or rolls back a change.
"""

import logging
import smtplib
import threading
from dataclasses import dataclass
from email.message import EmailMessage as _MimeMessage
from functools import lru_cache
from typing import Protocol

from app.core.config import get_settings

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class EmailMessage:
    to: str
    subject: str
    text: str
    # Template name, for logs and tests (e.g. "verify_email").
    kind: str


class EmailSender(Protocol):
    def send(self, message: EmailMessage) -> None: ...


class ConsoleEmailSender:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.outbox: list[EmailMessage] = []

    def send(self, message: EmailMessage) -> None:
        with self._lock:
            self.outbox.append(message)
        log.info("email captured (console backend)", extra={"kind": message.kind, "subject": message.subject})


class SmtpEmailSender:
    def send(self, message: EmailMessage) -> None:
        settings = get_settings()
        mime = _MimeMessage()
        mime["From"] = settings.email_from
        mime["To"] = message.to
        mime["Subject"] = message.subject
        mime.set_content(message.text)
        with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=settings.smtp_timeout_seconds) as smtp:
            if settings.smtp_starttls:
                smtp.starttls()
            if settings.smtp_username:
                smtp.login(settings.smtp_username, settings.smtp_password or "")
            smtp.send_message(mime)
        log.info("email sent", extra={"kind": message.kind})


@lru_cache
def get_email_sender() -> EmailSender:
    backend = get_settings().email_backend
    return SmtpEmailSender() if backend == "smtp" else ConsoleEmailSender()


def deliver(message: EmailMessage) -> None:
    """Send one message; failures are logged, never raised (runs after the response)."""
    try:
        get_email_sender().send(message)
    except Exception:
        log.exception("email delivery failed", extra={"kind": message.kind})
