"""Phase 16: optional error tracking through a Sentry-compatible DSN (ERROR_TRACKING_DSN).

Off unless a DSN is configured. Events are scrubbed before they leave the process. They carry:

- the exception type, message and stack frames (code only: ``include_local_variables=False``);
- the route template, HTTP method and request id;
- release and environment.

They never carry request bodies, query strings, cookies, headers, user identities, IP addresses or
breadcrumbs with log messages (those can hold employee data). Exception *messages* are kept,
because the code raises its own messages. An exception that wraps a database error has the
statement and parameters removed by :func:`_scrub_event`.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.config import Settings

log = logging.getLogger("app.error_tracking")
_enabled = False

_KEEP_REQUEST_KEYS = {"method", "url"}


def _scrub_event(event: dict[str, Any], _hint: dict[str, Any] | None = None) -> dict[str, Any] | None:
    request = event.get("request")
    if isinstance(request, dict):
        cleaned = {k: v for k, v in request.items() if k in _KEEP_REQUEST_KEYS}
        if isinstance(cleaned.get("url"), str):
            # Path only: no query string, and the host reveals the tenant, so it goes too.
            url = cleaned["url"].split("?", 1)[0].split("#", 1)[0]
            if "://" in url:
                parts = url.split("://", 1)[1].split("/", 1)
                url = "/" + parts[1] if len(parts) > 1 else "/"
            cleaned["url"] = url
        event["request"] = cleaned
    event.pop("user", None)
    event.pop("breadcrumbs", None)
    event.pop("extra", None)
    for exc in (event.get("exception") or {}).get("values") or []:
        value = exc.get("value")
        # SQLAlchemy errors embed the SQL text and bound parameters after "[SQL: ...]".
        if isinstance(value, str) and "[SQL:" in value:
            exc["value"] = value.split("[SQL:", 1)[0].strip()
        for frame in (exc.get("stacktrace") or {}).get("frames") or []:
            frame.pop("vars", None)
    return event


def init(settings: Settings) -> bool:
    """Initialise the SDK when a DSN is configured. Returns whether tracking is on."""
    global _enabled
    if not settings.error_tracking_dsn:
        return False
    try:
        import sentry_sdk  # noqa: PLC0415 - optional at runtime
    except ImportError:  # pragma: no cover - the dependency ships in requirements.txt
        log.warning("ERROR_TRACKING_DSN is set but sentry-sdk is not installed; error tracking is off")
        return False
    sentry_sdk.init(
        dsn=settings.error_tracking_dsn,
        environment=settings.environment,
        release=settings.app_version,
        sample_rate=settings.error_tracking_sample_rate,
        traces_sample_rate=0.0,
        send_default_pii=False,
        include_local_variables=False,
        max_breadcrumbs=0,
        before_send=_scrub_event,  # type: ignore[arg-type]
        # Our own handler reports unhandled errors (capture below); avoid duplicate events from the
        # logging integration, whose messages could carry data.
        default_integrations=False,
        integrations=[],
    )
    _enabled = True
    log.info("error tracking enabled", extra={"environment": settings.environment})
    return True


def capture(exc: BaseException) -> None:
    if not _enabled:
        return
    try:
        import sentry_sdk  # noqa: PLC0415

        from app.core.logging import request_id_var  # noqa: PLC0415

        with sentry_sdk.new_scope() as scope:
            if rid := request_id_var.get():
                scope.set_tag("request_id", rid)
            sentry_sdk.capture_exception(exc)
    except Exception:  # noqa: BLE001 - error tracking must never break error handling
        log.warning("error tracking failed to send an event")
