"""HR letters (Phase 19, module 15).

HR (``letters:manage``) keeps letter templates with ``{{placeholders}}`` from a fixed list; an
unknown placeholder is refused when the template is saved. Templates with salary or exit data, and
salary certificates and relieving letters, are **sensitive**: such a letter must be approved by a
``letters:approve`` holder who is neither the person who prepared it nor the employee it is about,
before it can be issued.

A letter is prepared from the employee's current records: when a value the template needs is
missing (for example no designation), the letter is refused with the list of missing fields rather
than issued with a blank or invented value. The prepared text is frozen on the letter; issuing
renders it to a PDF (stored like other generated documents, with its SHA-256) that the employee and
HR can download. Employees may request letters from templates marked as requestable; HR prepares
and issues them. Every step is audited.
"""

import hashlib
import re
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from fpdf import FPDF
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    CompanyProfile,
    Department,
    Designation,
    Employee,
    FnfSettlement,
    HrLetter,
    LetterTemplate,
    StoredFile,
    Tenant,
    User,
)
from app.services import approval_service, audit_service, notification_service
from app.services.settlement_common import permission_holders

PLACEHOLDER = re.compile(r"\{\{\s*([a-z_]+\.[a-z_]+)\s*\}\}")
FIELDS: dict[str, str] = {
    "employee.full_name": "Employee name",
    "employee.employee_code": "Employee code",
    "employee.designation": "Designation",
    "employee.department": "Department",
    "employee.date_of_joining": "Date of joining",
    "employee.work_email": "Work e-mail",
    "employee.address": "Employee address",
    "employee.employment_type": "Employment type",
    "company.name": "Company name",
    "company.address": "Company address",
    "letter.number": "Letter number",
    "letter.date": "Letter date",
    "letter.purpose": "Purpose",
    "letter.addressee": "Addressed to",
    "salary.annual_ctc": "Annual CTC (sensitive)",
    "salary.currency": "Salary currency (sensitive)",
    "exit.last_working_day": "Last working day (sensitive)",
}
SENSITIVE_FIELDS = {"salary.annual_ctc", "salary.currency", "exit.last_working_day"}
SENSITIVE_KINDS = {"salary_certificate", "relieving"}
BRAND = (255, 121, 0)
INK = (23, 23, 23)


def _now() -> datetime:
    return datetime.now(UTC)


def _manage(ctx: AuthContext) -> None:
    if not ctx.has(Perm.LETTERS_MANAGE):
        raise PermissionDeniedError("You cannot prepare HR letters")


def placeholders(body: str) -> list[str]:
    return list(dict.fromkeys(PLACEHOLDER.findall(body)))


# --- Templates -------------------------------------------------------------------------------------


def _template_out(t: LetterTemplate) -> dict[str, Any]:
    return {
        "id": t.id,
        "name": t.name,
        "kind": t.kind,
        "subject": t.subject,
        "body": t.body,
        "sensitive": t.sensitive,
        "employee_requestable": t.employee_requestable,
        "status": t.status,
        "version": t.version,
        "placeholders": placeholders(t.subject + "\n" + t.body),
        "updated_at": t.updated_at,
    }


def fields() -> list[dict[str, Any]]:
    return [{"key": k, "label": v, "sensitive": k in SENSITIVE_FIELDS} for k, v in FIELDS.items()]


def list_templates(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    conds: list[Any] = [LetterTemplate.tenant_id == ctx.tenant_id]
    if not ctx.has(Perm.LETTERS_MANAGE):
        # Employees see only what they can request, without the template text.
        conds += [LetterTemplate.status == "active", LetterTemplate.employee_requestable.is_(True)]
        return [
            {"id": t.id, "name": t.name, "kind": t.kind, "sensitive": t.sensitive}
            for t in db.scalars(select(LetterTemplate).where(*conds).order_by(LetterTemplate.name))
        ]
    return [_template_out(t) for t in db.scalars(select(LetterTemplate).where(*conds).order_by(LetterTemplate.name))]


def save_template(db: Session, ctx: AuthContext, template_id: uuid.UUID | None, data: dict[str, Any]) -> dict[str, Any]:
    _manage(ctx)
    name, subject, body = data["name"].strip(), data["subject"].strip(), data["body"].strip()
    used = placeholders(subject + "\n" + body)
    unknown = [p for p in used if p not in FIELDS]
    if unknown:
        raise ValidationFailedError(
            f"Unknown placeholders: {', '.join(unknown)}", code="unknown_placeholder", details={"unknown": unknown}
        )
    if "{{" in re.sub(PLACEHOLDER, "", subject + body):
        raise ValidationFailedError(
            "A placeholder is not closed or not of the form {{group.field}}", code="bad_placeholder"
        )
    sensitive = (
        bool(data.get("sensitive")) or data["kind"] in SENSITIVE_KINDS or any(p in SENSITIVE_FIELDS for p in used)
    )
    if db.scalar(
        select(LetterTemplate.id).where(
            LetterTemplate.tenant_id == ctx.tenant_id, LetterTemplate.name == name, LetterTemplate.id != template_id
        )
    ):
        raise ConflictError("A template with this name already exists", code="duplicate_name")
    t: LetterTemplate | None
    if template_id is None:
        t = LetterTemplate(tenant_id=ctx.tenant_id, name=name, created_by=ctx.user_id, version=1)
        db.add(t)
    else:
        t = db.scalar(
            select(LetterTemplate)
            .where(LetterTemplate.id == template_id, LetterTemplate.tenant_id == ctx.tenant_id)
            .with_for_update()
        )
        if t is None:
            raise NotFoundError("Template not found")
        if (t.subject, t.body) != (subject, body):
            t.version += 1
    t.name, t.kind, t.subject, t.body = name, data["kind"], subject, body
    t.sensitive = sensitive
    t.employee_requestable = bool(data.get("employee_requestable"))
    if data.get("status"):
        t.status = data["status"]
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="letters.template_saved",
        resource_type="letter_template",
        resource_id=t.id,
        metadata={"version": t.version, "sensitive": t.sensitive, "status": t.status},
    )
    db.commit()
    return _template_out(t)


# --- Rendering -------------------------------------------------------------------------------------


def _fmt_date(d: date | None) -> str | None:
    return d.strftime("%d %B %Y") if d else None


def _fmt_money(v: Decimal | None) -> str | None:
    return f"{v:,.2f}" if v is not None else None


def _values(db: Session, tenant_id: uuid.UUID, emp: Employee, letter: HrLetter, used: list[str]) -> dict[str, Any]:
    company = db.scalar(select(CompanyProfile).where(CompanyProfile.tenant_id == tenant_id))
    tenant = db.get(Tenant, tenant_id)
    values: dict[str, Any] = {
        "employee.full_name": emp.full_name,
        "employee.employee_code": emp.employee_code,
        "employee.date_of_joining": _fmt_date(emp.date_of_joining),
        "employee.work_email": emp.work_email,
        "employee.address": emp.address,
        "employee.employment_type": str(getattr(emp.employment_type, "value", emp.employment_type)).replace("_", " "),
        "company.name": (company.legal_name or company.display_name) if company else (tenant.name if tenant else None),
        "company.address": ", ".join(
            x
            for x in (
                company.address_line1,
                company.address_line2,
                company.city,
                company.region,
                company.postal_code,
            )
            if x
        )
        or None
        if company
        else None,
        "letter.number": letter.number,
        "letter.date": _fmt_date(_now().date()),
        "letter.purpose": letter.purpose,
        "letter.addressee": letter.addressee,
    }
    if "employee.designation" in used:
        values["employee.designation"] = (
            db.scalar(select(Designation.title).where(Designation.id == emp.designation_id))
            if emp.designation_id
            else None
        )
    if "employee.department" in used:
        values["employee.department"] = (
            db.scalar(select(Department.name).where(Department.id == emp.department_id)) if emp.department_id else None
        )
    if "salary.annual_ctc" in used:
        values["salary.annual_ctc"] = _fmt_money(emp.annual_ctc)
    if "salary.currency" in used:
        values["salary.currency"] = emp.currency
    if "exit.last_working_day" in used:
        values["exit.last_working_day"] = _fmt_date(
            db.scalar(
                select(FnfSettlement.last_working_day)
                .where(FnfSettlement.employee_id == emp.id, FnfSettlement.status != "cancelled")
                .order_by(FnfSettlement.created_at.desc())
                .limit(1)
            )
        )
    return values


def _render(t: LetterTemplate, values: dict[str, Any]) -> tuple[str, str]:
    used = placeholders(t.subject + "\n" + t.body)
    missing = [p for p in used if not values.get(p)]
    if missing:
        raise ConflictError(
            "Some details the letter needs are missing: " + ", ".join(FIELDS[m] for m in missing),
            code="missing_data",
            details={"missing": missing},
        )

    def sub(text_: str) -> str:
        return PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), text_)

    return sub(t.subject), sub(t.body)


def _t(value: object) -> str:
    return str(value if value is not None else "").encode("latin-1", "replace").decode("latin-1")


def render_pdf(company: str, letter: HrLetter) -> bytes:
    pdf = FPDF(format="A4")
    pdf.set_auto_page_break(auto=True, margin=20)
    pdf.add_page()
    pdf.set_title(_t(f"{letter.subject} ({letter.number})"))
    pdf.set_creator("ConnectHiveCRM")
    pdf.set_font("Helvetica", "B", 15)
    pdf.set_text_color(*BRAND)
    pdf.cell(0, 9, _t(company), new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(*INK)
    pdf.set_font("Helvetica", "", 9)
    pdf.cell(
        0,
        5,
        _t(f"Ref. {letter.number}   Date {_fmt_date((letter.issued_at or _now()).date())}"),
        new_x="LMARGIN",
        new_y="NEXT",
    )
    pdf.ln(6)
    pdf.set_font("Helvetica", "B", 12)
    pdf.multi_cell(0, 7, _t(letter.subject))
    pdf.ln(3)
    pdf.set_font("Helvetica", "", 11)
    pdf.multi_cell(0, 6, _t(letter.rendered_body))
    pdf.ln(10)
    pdf.set_font("Helvetica", "I", 8)
    pdf.set_text_color(91, 91, 91)
    pdf.multi_cell(0, 4, _t(f"Generated by the HR system. Reference {letter.number}."))
    return bytes(pdf.output())


# --- Letters ---------------------------------------------------------------------------------------


def _number(db: Session, tenant_id: uuid.UUID) -> str:
    year = _now().year
    approval_service.lock(db, tenant_id, "letter_number", year)
    n = db.scalar(select(func.count()).where(HrLetter.tenant_id == tenant_id, HrLetter.number.like(f"LTR-{year}-%")))
    return f"LTR-{year}-{(n or 0) + 1:05d}"


def _letter(db: Session, ctx: AuthContext, letter_id: uuid.UUID, *, lock: bool = False) -> tuple[HrLetter, str]:
    stmt = select(HrLetter).where(HrLetter.id == letter_id, HrLetter.tenant_id == ctx.tenant_id)
    letter = db.scalar(stmt.with_for_update() if lock else stmt)
    if letter is None:
        raise NotFoundError("Letter not found")
    if ctx.has_any(Perm.LETTERS_MANAGE, Perm.LETTERS_APPROVE) and letter.employee_id != ctx.employee_id:
        return letter, "hr"
    if letter.employee_id == ctx.employee_id:
        return letter, "employee"
    raise NotFoundError("Letter not found")


def _letter_out(db: Session, ctx: AuthContext, letter: HrLetter, rel: str) -> dict[str, Any]:
    emp = db.get(Employee, letter.employee_id)
    tpl = db.get(LetterTemplate, letter.template_id)
    users = dict(
        db.execute(
            select(User.id, User.full_name).where(
                User.id.in_(
                    {u for u in (letter.requested_by, letter.prepared_by, letter.approver_id, letter.issued_by) if u}
                )
            )
        )
        .tuples()
        .all()
    )
    show_text = rel == "hr" or letter.status == "issued"
    return {
        "id": letter.id,
        "number": letter.number,
        "template_id": letter.template_id,
        "template": tpl.name if tpl else None,
        "kind": tpl.kind if tpl else None,
        "employee_id": letter.employee_id,
        "employee_name": emp.full_name if emp else None,
        "purpose": letter.purpose,
        "addressee": letter.addressee,
        "sensitive": letter.sensitive,
        "status": letter.status,
        "subject": letter.subject if show_text else None,
        "body": letter.rendered_body if show_text else None,
        "requested_by": users.get(letter.requested_by) if letter.requested_by else None,
        "prepared_by": users.get(letter.prepared_by) if letter.prepared_by else None,
        "approver": users.get(letter.approver_id) if letter.approver_id else None,
        "decided_at": letter.decided_at,
        "decision_comment": letter.decision_comment,
        "issued_at": letter.issued_at,
        "issued_by": users.get(letter.issued_by) if letter.issued_by else None,
        "sha256": letter.sha256,
        "created_at": letter.created_at,
        "can_approve": rel == "hr"
        and letter.status == "pending_approval"
        and ctx.has(Perm.LETTERS_APPROVE)
        and ctx.user_id not in _conflicted(db, letter),
        "can_issue": rel == "hr" and letter.status == "approved" and ctx.has(Perm.LETTERS_MANAGE),
    }


def _conflicted(db: Session, letter: HrLetter) -> set[uuid.UUID]:
    """People who may not approve this letter: its requester, its preparer and the employee."""
    out = {u for u in (letter.requested_by, letter.prepared_by) if u}
    emp_user = approval_service.user_for_employee(db, letter.tenant_id, letter.employee_id)
    if emp_user:
        out.add(emp_user)
    return out


def _prepare_text(db: Session, ctx: AuthContext, letter: HrLetter, tpl: LetterTemplate, emp: Employee) -> None:
    used = placeholders(tpl.subject + "\n" + tpl.body)
    subject, body = _render(tpl, _values(db, ctx.tenant_id, emp, letter, used))
    letter.subject, letter.rendered_body = subject, body
    letter.template_version = tpl.version


def request(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    """An employee asks for a letter from a requestable template (HR prepares it)."""
    if ctx.employee_id is None:
        raise ConflictError("Your account is not linked to an employee", code="no_employee")
    tpl = db.scalar(
        select(LetterTemplate).where(
            LetterTemplate.id == data["template_id"],
            LetterTemplate.tenant_id == ctx.tenant_id,
            LetterTemplate.status == "active",
            LetterTemplate.employee_requestable.is_(True),
        )
    )
    if tpl is None:
        raise NotFoundError("Template not found")
    letter = HrLetter(
        tenant_id=ctx.tenant_id,
        number=_number(db, ctx.tenant_id),
        template_id=tpl.id,
        template_version=tpl.version,
        employee_id=ctx.employee_id,
        requested_by=ctx.user_id,
        purpose=(data.get("purpose") or "").strip() or None,
        addressee=(data.get("addressee") or "").strip() or None,
        sensitive=tpl.sensitive,
        status="requested",
    )
    db.add(letter)
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="letters.requested",
        resource_type="hr_letter",
        resource_id=letter.id,
        metadata={"number": letter.number, "template": tpl.name},
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=permission_holders(db, ctx.tenant_id, Perm.LETTERS_MANAGE),
        type="letters.requested",
        title="An employee requested a letter",
        body=f"Letter {letter.number}",
        resource_type="hr_letter",
        resource_id=letter.id,
        link="/letters",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return _letter_out(db, ctx, letter, "employee")


def prepare(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict[str, Any]:
    """HR prepares a letter (new, or from an employee's request). Sensitive letters go for approval;
    others are ready to issue."""
    _manage(ctx)
    tpl: LetterTemplate | None
    if data.get("letter_id"):
        letter, _ = _letter(db, ctx, data["letter_id"], lock=True)
        if letter.status != "requested":
            raise ConflictError("This letter is already prepared", code="already_prepared")
        tpl = db.get_one(LetterTemplate, letter.template_id)
    else:
        tpl = db.scalar(
            select(LetterTemplate).where(
                LetterTemplate.id == data["template_id"],
                LetterTemplate.tenant_id == ctx.tenant_id,
                LetterTemplate.status == "active",
            )
        )
        if tpl is None:
            raise NotFoundError("Template not found")
        emp_id = data["employee_id"]
        if emp_id == ctx.employee_id:
            raise PermissionDeniedError("You cannot prepare a letter about yourself", code="self_letter")
        approval_service.employee_or_404(db, ctx.tenant_id, emp_id)
        letter = HrLetter(
            tenant_id=ctx.tenant_id,
            number=_number(db, ctx.tenant_id),
            template_id=tpl.id,
            template_version=tpl.version,
            employee_id=emp_id,
            requested_by=ctx.user_id,
            sensitive=tpl.sensitive,
            status="requested",
        )
        db.add(letter)
    if letter.employee_id == ctx.employee_id:
        raise PermissionDeniedError("You cannot prepare a letter about yourself", code="self_letter")
    if data.get("purpose") is not None:
        letter.purpose = data["purpose"].strip() or None
    if data.get("addressee") is not None:
        letter.addressee = data["addressee"].strip() or None
    letter.sensitive = tpl.sensitive
    emp = db.get_one(Employee, letter.employee_id)
    db.flush()
    _prepare_text(db, ctx, letter, tpl, emp)
    letter.prepared_by = ctx.user_id
    letter.status = "pending_approval" if letter.sensitive else "approved"
    audit_service.record(
        db,
        ctx=ctx,
        action="letters.prepared",
        resource_type="hr_letter",
        resource_id=letter.id,
        metadata={"number": letter.number, "sensitive": letter.sensitive, "template_version": tpl.version},
    )
    if letter.sensitive:
        approvers = [
            u for u in permission_holders(db, ctx.tenant_id, Perm.LETTERS_APPROVE) if u not in _conflicted(db, letter)
        ]
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=approvers,
            type="letters.approval_needed",
            title="A sensitive letter needs approval",
            body=f"Letter {letter.number}",
            resource_type="hr_letter",
            resource_id=letter.id,
            link="/letters",
            exclude_user=ctx.user_id,
        )
    db.commit()
    return _letter_out(db, ctx, letter, "hr")


def decide(db: Session, ctx: AuthContext, letter_id: uuid.UUID, approve: bool, comment: str | None) -> dict[str, Any]:
    if not ctx.has(Perm.LETTERS_APPROVE):
        raise PermissionDeniedError("You cannot approve letters")
    letter, rel = _letter(db, ctx, letter_id, lock=True)
    if rel != "hr":
        raise NotFoundError("Letter not found")
    if letter.status != "pending_approval":
        raise ConflictError("This letter is not waiting for approval", code="not_pending")
    if ctx.user_id in _conflicted(db, letter):
        raise PermissionDeniedError(
            "A letter is approved by someone other than the employee, the requester and the preparer",
            code="self_approval",
        )
    if not approve and not (comment or "").strip():
        raise ValidationFailedError("Give a reason for rejecting", code="comment_required")
    letter.status = "approved" if approve else "rejected"
    letter.approver_id, letter.decided_at = ctx.user_id, _now()
    letter.decision_comment = (comment or "").strip() or None
    audit_service.record(
        db,
        ctx=ctx,
        action=f"letters.{letter.status}",
        resource_type="hr_letter",
        resource_id=letter.id,
        metadata={"number": letter.number},
    )
    db.commit()
    return _letter_out(db, ctx, letter, rel)


def issue(db: Session, ctx: AuthContext, letter_id: uuid.UUID) -> dict[str, Any]:
    from app.integrations.storage import get_storage, new_key  # noqa: PLC0415

    _manage(ctx)
    letter, rel = _letter(db, ctx, letter_id, lock=True)
    if rel != "hr":
        raise NotFoundError("Letter not found")
    if letter.status != "approved":
        code = "approval_required" if letter.status == "pending_approval" else "not_ready"
        raise ConflictError("Only approved letters can be issued", code=code)
    tpl = db.get_one(LetterTemplate, letter.template_id)
    if letter.sensitive and letter.approver_id is None:
        raise ConflictError("A sensitive letter needs approval", code="approval_required")
    letter.issued_at, letter.issued_by = _now(), ctx.user_id
    company = db.scalar(select(CompanyProfile).where(CompanyProfile.tenant_id == ctx.tenant_id))
    tenant = db.get_one(Tenant, ctx.tenant_id)
    name = (company.legal_name or company.display_name) if company else tenant.name
    pdf = render_pdf(name, letter)
    key = new_key(ctx.tenant_id, "hr_letter", "pdf")
    get_storage().put(key, pdf, "application/pdf")
    digest = hashlib.sha256(pdf).hexdigest()
    f = StoredFile(
        tenant_id=ctx.tenant_id,
        purpose="hr_letter",
        storage_key=key,
        content_type="application/pdf",
        size_bytes=len(pdf),
        sha256=digest,
        original_name=f"{letter.number}.pdf",
        uploaded_by=ctx.user_id,
        scan_status="not_required",
    )
    db.add(f)
    db.flush()
    letter.file_id, letter.sha256, letter.status = f.id, digest, "issued"
    audit_service.record(
        db,
        ctx=ctx,
        action="letters.issued",
        resource_type="hr_letter",
        resource_id=letter.id,
        metadata={"number": letter.number, "sha256": digest, "template_version": letter.template_version},
    )
    user = approval_service.user_for_employee(db, ctx.tenant_id, letter.employee_id)
    if user:
        notification_service.notify(
            db,
            tenant_id=ctx.tenant_id,
            user_ids=[user],
            type="letters.issued",
            title=f"Your letter is ready: {tpl.name}",
            body=f"Letter {letter.number}",
            resource_type="hr_letter",
            resource_id=letter.id,
            link="/letters",
            exclude_user=ctx.user_id,
        )
    db.commit()
    return _letter_out(db, ctx, letter, rel)


def cancel(db: Session, ctx: AuthContext, letter_id: uuid.UUID, reason: str) -> dict[str, Any]:
    letter, rel = _letter(db, ctx, letter_id, lock=True)
    if letter.status in ("issued", "cancelled", "rejected"):
        raise ConflictError("This letter is closed", code="closed")
    if rel == "employee" and (letter.status != "requested" or letter.requested_by != ctx.user_id):
        raise PermissionDeniedError("You can only withdraw your own pending request")
    if rel == "hr" and not ctx.has(Perm.LETTERS_MANAGE):
        raise PermissionDeniedError("You cannot cancel letters")
    letter.status, letter.decision_comment = "cancelled", reason.strip()
    audit_service.record(
        db,
        ctx=ctx,
        action="letters.cancelled",
        resource_type="hr_letter",
        resource_id=letter.id,
        metadata={"number": letter.number},
    )
    db.commit()
    return _letter_out(db, ctx, letter, rel)


def list_letters(
    db: Session, ctx: AuthContext, *, scope: str, status: str | None, page: int, page_size: int
) -> dict[str, Any]:
    conds: list[Any] = [HrLetter.tenant_id == ctx.tenant_id]
    if scope == "all":
        if not ctx.has_any(Perm.LETTERS_MANAGE, Perm.LETTERS_APPROVE):
            raise PermissionDeniedError("You cannot see other people's letters")
        if ctx.employee_id:
            conds.append(HrLetter.employee_id != ctx.employee_id)
        rel = "hr"
    else:
        if ctx.employee_id is None:
            return {"items": [], "total": 0, "page": page, "page_size": page_size}
        conds.append(HrLetter.employee_id == ctx.employee_id)
        rel = "employee"
    if status:
        conds.append(HrLetter.status == status)
    total = db.scalar(select(func.count()).select_from(HrLetter).where(*conds)) or 0
    rows = list(
        db.scalars(
            select(HrLetter)
            .where(*conds)
            .order_by(HrLetter.created_at.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    return {
        "items": [_letter_out(db, ctx, x, rel) for x in rows],
        "total": total,
        "page": page,
        "page_size": page_size,
    }


def get(db: Session, ctx: AuthContext, letter_id: uuid.UUID) -> dict[str, Any]:
    letter, rel = _letter(db, ctx, letter_id)
    return _letter_out(db, ctx, letter, rel)


def download(db: Session, ctx: AuthContext, letter_id: uuid.UUID) -> tuple[bytes, StoredFile]:
    from app.services import file_service  # noqa: PLC0415

    letter, rel = _letter(db, ctx, letter_id)
    if letter.status != "issued" or letter.file_id is None:
        raise ConflictError("This letter has not been issued", code="not_issued")
    found = file_service.read(db, ctx.tenant_id, letter.file_id)
    if found is None:
        raise NotFoundError("File not found")
    audit_service.record(
        db,
        ctx=ctx,
        action="letters.downloaded",
        resource_type="hr_letter",
        resource_id=letter.id,
        metadata={"number": letter.number, "by": rel},
    )
    db.commit()
    return found
