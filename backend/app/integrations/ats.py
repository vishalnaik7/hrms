"""Applicant-tracking-system adapters (Phase 19, module 7).

``generic_webhook`` is live: the external ATS (or middleware) posts signed JSON events to the
connection's endpoint on the company host, using the same signing scheme as every other inbound
integration (``X-CHCRM-Timestamp`` and ``X-CHCRM-Signature: v1=HMAC-SHA256(secret, "<ts>." + body)``,
five-minute window)::

    {"event_id": "evt-981", "event": "application.created",
     "data": {"job_id": "R-204", "candidate": {"first_name": "Asha", "last_name": "Rao",
              "email": "asha@example.org", "phone": "+91 98…", "location": "Pune"}}}

Events: ``candidate.upserted`` (candidate only) and ``application.created`` (candidate and an
application to the requisition mapped from ``job_id``). Unknown events are recorded and ignored.
Greenhouse, Lever, Workable and Zoho Recruit API connectors are listed but **not connected**:
they need vendor credentials and a verified sandbox run.
"""

import re
from dataclasses import dataclass
from typing import Any

EVENTS = ("candidate.upserted", "application.created")
JOB_ID = re.compile(r"^[A-Za-z0-9._:\-]{1,120}$")
EMAIL = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,}$")
PHONE = re.compile(r"^[0-9+()\- ]{0,32}$")


@dataclass(frozen=True)
class Provider:
    key: str
    name: str
    live: bool
    description: str


PROVIDERS: dict[str, Provider] = {
    p.key: p
    for p in (
        Provider(
            "generic_webhook",
            "Any ATS (signed webhook)",
            True,
            "Your ATS or middleware posts signed candidate and application events; jobs are matched "
            "through the job mappings you set here.",
        ),
        Provider("greenhouse", "Greenhouse", False, "Not connected: needs Greenhouse Harvest API credentials."),
        Provider("lever", "Lever", False, "Not connected: needs Lever API credentials."),
        Provider("workable", "Workable", False, "Not connected: needs a Workable API token."),
        Provider("zoho_recruit", "Zoho Recruit", False, "Not connected: needs Zoho OAuth credentials."),
    )
}


class InvalidEvent(ValueError):
    pass


def _text(value: Any, limit: int) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise InvalidEvent("text fields must be strings")
    value = value.strip()
    if len(value) > limit:
        raise InvalidEvent(f"a text field is longer than {limit} characters")
    return value or None


def clean(event: str, data: dict[str, Any]) -> dict[str, Any]:
    """Keep only the fields the import uses, validated. Raises ``InvalidEvent``."""
    if event not in EVENTS:
        return {}
    cand = data.get("candidate")
    if not isinstance(cand, dict):
        raise InvalidEvent("data.candidate must be an object")
    out: dict[str, Any] = {
        "candidate": {
            "first_name": _text(cand.get("first_name"), 100),
            "last_name": _text(cand.get("last_name"), 100),
            "email": _text(cand.get("email"), 254),
            "phone": _text(cand.get("phone"), 32),
            "location": _text(cand.get("location"), 120),
        }
    }
    c = out["candidate"]
    if not c["first_name"] or not c["last_name"]:
        raise InvalidEvent("candidate first_name and last_name are required")
    if not c["email"] or not EMAIL.match(c["email"]):
        raise InvalidEvent("candidate email is missing or invalid")
    if c["phone"] and not PHONE.match(c["phone"]):
        raise InvalidEvent("candidate phone has invalid characters")
    if event == "application.created":
        job = data.get("job_id")
        if not isinstance(job, str) or not JOB_ID.match(job):
            raise InvalidEvent("job_id is required (1-120 letters, digits or . _ : -)")
        out["job_id"] = job
    return out
