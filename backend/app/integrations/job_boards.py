"""Job board adapters (Phase 19, module 6).

``xml_feed`` is live: a pull feed (XML in the widely used aggregator layout, and JSON) at a secret
URL on the company's host that job boards and aggregators fetch on their own schedule. Nothing is
pushed, so there is no third-party credential to hold.

Vendor push APIs (LinkedIn job posting, Indeed job sync, Naukri, Monster) are listed so
administrators can see what is planned, but they are **not connected**: each needs a partner
agreement, credentials and a verified sandbox run. Creating a channel with them is refused; no
posting is ever reported as live on a board that was not actually called.
"""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from xml.etree import ElementTree as ET


@dataclass(frozen=True)
class Provider:
    key: str
    name: str
    kind: str  # feed | push
    live: bool
    description: str


PROVIDERS: dict[str, Provider] = {
    p.key: p
    for p in (
        Provider(
            "xml_feed",
            "Job feed (XML / JSON)",
            "feed",
            True,
            "A private feed URL that job boards and aggregators fetch. Lists only published, open jobs "
            "with public fields; each job links back to your career page with this channel's tracking.",
        ),
        Provider(
            "linkedin",
            "LinkedIn Jobs",
            "push",
            False,
            "Not connected: needs a LinkedIn job-posting partner agreement and verified API credentials.",
        ),
        Provider(
            "indeed",
            "Indeed (direct sync)",
            "push",
            False,
            "Not connected: needs Indeed partner credentials. Indeed can read the XML job feed instead.",
        ),
        Provider("naukri", "Naukri", "push", False, "Not connected: needs Naukri recruiter API access."),
        Provider("monster", "Monster / foundit", "push", False, "Not connected: needs partner API access."),
    )
}

TYPE_LABEL = {"full_time": "fulltime", "part_time": "parttime", "contract": "contract", "intern": "internship"}


def _iso(value: date | datetime | None) -> str | None:
    return value.isoformat() if value else None


def feed_xml(publisher: str, publisher_url: str, jobs: list[dict[str, Any]], generated: datetime) -> bytes:
    """The aggregator XML layout (``<source><job>…``). Text is escaped by ElementTree."""
    root = ET.Element("source")
    ET.SubElement(root, "publisher").text = publisher
    ET.SubElement(root, "publisherurl").text = publisher_url
    ET.SubElement(root, "lastBuildDate").text = generated.isoformat()
    for j in jobs:
        job = ET.SubElement(root, "job")
        for tag, value in (
            ("title", j["title"]),
            ("date", _iso(j.get("published_at"))),
            ("referencenumber", str(j["id"])),
            ("url", j["url"]),
            ("company", publisher),
            ("city", j.get("location")),
            ("description", j.get("description") or ""),
            ("jobtype", TYPE_LABEL.get(j.get("employment_type") or "", j.get("employment_type"))),
            ("remotetype", "remote" if j.get("workplace") == "remote" else j.get("workplace")),
            ("category", j.get("department")),
            ("expirationdate", _iso(j.get("deadline"))),
            ("salary", j.get("salary_text")),
        ):
            if value:
                ET.SubElement(job, tag).text = str(value)
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)
