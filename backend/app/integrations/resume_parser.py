"""Deterministic resume parsing (Phase 10).

Resumes are untrusted input. Nothing in them is executed, followed or interpreted as an
instruction: text is extracted (PDF via ``pypdf`` with page and size limits, DOCX via
``defusedxml`` from ``word/document.xml`` only — macros, links and embedded objects are ignored),
then matched against plain patterns. Every extracted value carries the excerpt it came from.

What it does **not** do: guess qualifications, infer experience from dates, OCR images, or rank
people. Years of experience are reported only when the resume states them ("7 years of
experience"). Skills are reported only when a known skill term appears literally in the text.
A recruiter reviews and chooses what to copy into the candidate profile.
"""

import io
import re
import zipfile
from dataclasses import dataclass
from typing import Any

from defusedxml import ElementTree as SafeET

MAX_PAGES = 30
MAX_CHARS = 200_000
MAX_DOCX_XML = 5 * 1024 * 1024
EXCERPT = 90

# A small, generic vocabulary; requisition skills of the company are added at parse time.
COMMON_SKILLS = (
    "Python",
    "Java",
    "JavaScript",
    "TypeScript",
    "Go",
    "C#",
    "C++",
    "Ruby",
    "PHP",
    "Kotlin",
    "Swift",
    "SQL",
    "PostgreSQL",
    "MySQL",
    "MongoDB",
    "Redis",
    "React",
    "Angular",
    "Vue",
    "Node.js",
    "Django",
    "FastAPI",
    "Flask",
    "Spring",
    "AWS",
    "Azure",
    "GCP",
    "Docker",
    "Kubernetes",
    "Terraform",
    "Linux",
    "Git",
    "Excel",
    "Power BI",
    "Tableau",
    "Salesforce",
    "SAP",
    "Figma",
    "Photoshop",
    "Accounting",
    "Payroll",
    "Recruitment",
    "Sales",
    "Marketing",
    "SEO",
    "Project Management",
    "Agile",
    "Scrum",
)
SECTION_HEADINGS = {
    "experience": ("experience", "work experience", "employment history", "professional experience", "work history"),
    "education": ("education", "academic background", "qualifications"),
    "skills": ("skills", "technical skills", "key skills", "core competencies"),
    "certifications": ("certifications", "certificates", "licenses"),
    "projects": ("projects", "key projects"),
}
EMAIL_RE = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
PHONE_RE = re.compile(r"(?:\+?\d[\d\s().-]{7,}\d)")
YEARS_RE = re.compile(r"(\d{1,2}(?:\.\d)?)\+?\s*(?:years?|yrs?)(?:\s+of)?\s+(?:\w+\s+){0,3}?experience", re.IGNORECASE)
DATE_RANGE_RE = re.compile(
    r"((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{4}|\d{1,2}/\d{4}|\d{4})\s*(?:-|–|—|to)\s*"
    r"((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{4}|\d{1,2}/\d{4}|\d{4}|present|current|now)",
    re.IGNORECASE,
)
DEGREE_RE = re.compile(
    r"\b(B\.?\s?Tech|B\.?\s?E\.?|B\.?\s?Sc|B\.?\s?Com|BCA|BBA|M\.?\s?Tech|M\.?\s?Sc|MCA|MBA|Ph\.?\s?D|"
    r"Bachelor(?:'s)?(?: of [A-Z][a-z]+)?|Master(?:'s)?(?: of [A-Z][a-z]+)?|Diploma)\b"
)


class ParseError(Exception):
    """``code`` is safe to show: unsupported, unreadable, too_large, empty."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class Extracted:
    text: str
    pages: int


def extract_text(data: bytes, content_type: str) -> Extracted:
    if content_type == "application/pdf":
        return _pdf(data)
    if content_type.endswith("wordprocessingml.document"):
        return _docx(data)
    raise ParseError("unsupported")


def _pdf(data: bytes) -> Extracted:
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
        if reader.is_encrypted:
            raise ParseError("unreadable")
        pages = reader.pages[:MAX_PAGES]
        parts: list[str] = []
        size = 0
        for page in pages:
            chunk = page.extract_text() or ""
            parts.append(chunk)
            size += len(chunk)
            if size > MAX_CHARS:
                break
    except ParseError:
        raise
    except (PdfReadError, ValueError, KeyError, TypeError, OSError, RecursionError):
        raise ParseError("unreadable") from None
    text = "\n".join(parts)[:MAX_CHARS]
    if not text.strip():
        raise ParseError("empty")  # e.g. a scanned image without text (no OCR)
    return Extracted(text, len(pages))


def _docx(data: bytes) -> Extracted:
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            info = z.getinfo("word/document.xml")
            if info.file_size > MAX_DOCX_XML:
                raise ParseError("too_large")
            xml = z.read(info)
        root = SafeET.fromstring(xml)
    except ParseError:
        raise
    except (KeyError, zipfile.BadZipFile, SafeET.ParseError, ValueError, Exception):  # noqa: BLE001 - defusedxml raises several types
        raise ParseError("unreadable") from None
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    lines = []
    for para in root.iter(f"{ns}p"):
        line = "".join(t.text or "" for t in para.iter(f"{ns}t"))
        if line.strip():
            lines.append(line)
    text = "\n".join(lines)[:MAX_CHARS]
    if not text.strip():
        raise ParseError("empty")
    return Extracted(text, 1)


def _excerpt(text: str, start: int, end: int) -> str:
    a, b = max(0, start - EXCERPT // 2), min(len(text), end + EXCERPT // 2)
    return " ".join(text[a:b].split())


def _sections(lines: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    current: str | None = None
    for line in lines:
        key = line.strip().rstrip(":").lower()
        found = next((name for name, heads in SECTION_HEADINGS.items() if key in heads), None)
        if found:
            current = found
            out.setdefault(found, [])
            continue
        if current:
            out[current].append(line.strip())
    return out


def parse(text: str, vocabulary: list[str] | None = None) -> dict[str, Any]:
    """Structured data with an excerpt per value. Everything is a suggestion for recruiter review."""
    lines = [ln for ln in text.splitlines() if ln.strip()]
    sections = _sections(lines)
    lower = text.lower()

    skills = []
    seen = set()
    for term in list(dict.fromkeys([*(vocabulary or []), *COMMON_SKILLS])):
        t = term.strip()
        if not t or t.lower() in seen:
            continue
        pattern = re.compile(rf"(?<![A-Za-z0-9]){re.escape(t.lower())}(?![A-Za-z0-9])")
        m = pattern.search(lower)
        if m:
            seen.add(t.lower())
            skills.append({"value": t, "excerpt": _excerpt(text, m.start(), m.end())})

    emails = [{"value": m.group(0), "excerpt": _excerpt(text, m.start(), m.end())} for m in EMAIL_RE.finditer(text)][:3]
    phones = []
    for m in PHONE_RE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 8 <= len(digits) <= 15 and not DATE_RANGE_RE.search(m.group(0)):
            phones.append({"value": m.group(0).strip(), "excerpt": _excerpt(text, m.start(), m.end())})
    years = None
    ym = YEARS_RE.search(text)
    if ym:
        years = {"value": float(ym.group(1)), "excerpt": _excerpt(text, ym.start(), ym.end())}

    experience = []
    for line in sections.get("experience", [])[:60]:
        dm = DATE_RANGE_RE.search(line)
        if dm:
            experience.append({"value": line[:200], "start": dm.group(1), "end": dm.group(2), "excerpt": line[:200]})
    education = []
    for line in (sections.get("education") or lines)[:200]:
        dm = DEGREE_RE.search(line)
        if dm:
            education.append({"value": line.strip()[:200], "degree": dm.group(1), "excerpt": line.strip()[:200]})
        if len(education) >= 10:
            break
    certifications = [{"value": ln[:200], "excerpt": ln[:200]} for ln in sections.get("certifications", [])[:20]]
    projects = [{"value": ln[:200], "excerpt": ln[:200]} for ln in sections.get("projects", [])[:20]]
    return {
        "parser": "deterministic-v1",
        "skills": skills,
        "emails": emails,
        "phones": phones[:3],
        "experience_years": years,
        "work_history": experience,
        "education": education,
        "certifications": certifications,
        "projects": projects,
        "sections_found": sorted(sections),
        "limitations": [
            "Values are text matches with their source excerpt, not verified facts.",
            "Experience years appear only when stated in the resume; dates are not added up.",
            "Images and scanned pages are not read (no OCR).",
        ],
    }
