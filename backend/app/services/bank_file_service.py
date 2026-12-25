"""Bank salary files (Phase 19).

A payroll officer (``payroll:process``) prepares a file for an *approved* payroll run; someone
else holding ``payroll:approve`` approves it, and only then is the file generated. The system
never sends money: the file is downloaded and uploaded to the bank by the company, and payment
outcomes are still recorded through payroll's existing "record payment" step.

* Layouts are configured by the company from its bank's specification (delimited, chosen columns
  from a fixed whitelist); no bank-specific format is invented here.
* Only employees with a *verified* bank account and a positive net pay that is not already paid
  are included; everyone else is listed as excluded, with the reason.
* A payroll item can be in only one live file (a partial unique index); rejecting or cancelling a
  file releases its items.
* The generated file holds full account numbers, so it is stored Fernet-encrypted, re-read and
  validated after generation, and every download is audited. Screens show the last 4 digits only.
* Approved payroll data is read, never changed.
"""

import csv
import hashlib
import io
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import secrets as fernet
from app.core.context import AuthContext
from app.core.csv_safe import safe_cell
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.models import (
    BankAccount,
    BankFileFormat,
    BankSalaryFile,
    BankSalaryFileLine,
    Employee,
    PayrollPeriod,
    PayrollRun,
    PayrollRunItem,
    StoredFile,
    User,
)
from app.models.payroll import RunStatus
from app.services import audit_service

# Columns a layout may use. account_number is the only sensitive one and appears only in the
# generated (encrypted) file.
FIELDS: dict[str, str] = {
    "employee_code": "Employee code",
    "employee_name": "Employee name",
    "account_holder": "Account holder",
    "account_number": "Account number",
    "routing_code": "Branch / routing code (e.g. IFSC)",
    "bank_name": "Bank name",
    "amount": "Amount",
    "currency": "Currency",
    "value_date": "Value (payment) date",
    "reference": "Payment reference",
    "narration": "Narration",
}
DELIMITERS = {",": "comma", ";": "semicolon", "|": "pipe", "\t": "tab"}
DATE_FORMATS = ("%Y-%m-%d", "%d-%m-%Y", "%d/%m/%Y", "%Y%m%d", "%d%m%Y")
EXPORTABLE_RUN_STATUSES = (RunStatus.APPROVED, RunStatus.PAYMENT_PROCESSING)
PURPOSE = "bank_salary_file"


def _now() -> datetime:
    return datetime.now(UTC)


def _require(ctx: AuthContext, perm: Perm, message: str) -> None:
    if not ctx.has(perm):
        raise PermissionDeniedError(message)


def _can_view(ctx: AuthContext) -> None:
    if not ctx.has_any(Perm.PAYROLL_PROCESS, Perm.PAYROLL_APPROVE, Perm.PAYROLL_CONFIGURE):
        raise PermissionDeniedError("You cannot view bank salary files")


# --- formats -----------------------------------------------------------------------------------


def _format_out(f: BankFileFormat) -> dict[str, Any]:
    return {
        "id": f.id,
        "name": f.name,
        "columns": f.columns,
        "delimiter": f.delimiter,
        "header": f.header,
        "date_format": f.date_format,
        "decimals": f.decimals,
        "debit_account_hint": f.debit_account_hint,
        "status": f.status,
        "updated_at": f.updated_at,
    }


def fields() -> dict[str, Any]:
    return {"fields": FIELDS, "delimiters": DELIMITERS, "date_formats": list(DATE_FORMATS)}


def list_formats(db: Session, ctx: AuthContext) -> list[dict[str, Any]]:
    _can_view(ctx)
    rows = db.scalars(
        select(BankFileFormat).where(BankFileFormat.tenant_id == ctx.tenant_id).order_by(BankFileFormat.name)
    )
    return [_format_out(f) for f in rows]


def _validate_format(data: dict[str, Any]) -> None:
    cols = data.get("columns") or []
    unknown = [c for c in cols if c not in FIELDS]
    if not cols or unknown:
        raise ValidationFailedError(
            f"Unknown or missing columns: {', '.join(unknown) or 'none chosen'}", details=[{"field": "columns"}]
        )
    if len(set(cols)) != len(cols):
        raise ValidationFailedError("A column is listed twice", details=[{"field": "columns"}])
    for required in ("account_number", "routing_code", "amount"):
        if required not in cols:
            raise ValidationFailedError(
                f"A bank file needs the {FIELDS[required].lower()} column", details=[{"field": "columns"}]
            )
    if data.get("delimiter") not in DELIMITERS:
        raise ValidationFailedError("Unsupported delimiter", details=[{"field": "delimiter"}])
    if data.get("date_format") not in DATE_FORMATS:
        raise ValidationFailedError("Unsupported date format", details=[{"field": "date_format"}])
    hint = data.get("debit_account_hint")
    if hint and (len(hint) != 4 or not hint.isdigit()):
        raise ValidationFailedError(
            "Give only the last 4 digits of the paying account", details=[{"field": "debit_account_hint"}]
        )


def save_format(
    db: Session, ctx: AuthContext, data: dict[str, Any], format_id: uuid.UUID | None = None
) -> dict[str, Any]:
    _require(ctx, Perm.PAYROLL_CONFIGURE, "You cannot configure bank file formats")
    _validate_format(data)
    if format_id:
        f = db.get(BankFileFormat, format_id)
        if f is None or f.tenant_id != ctx.tenant_id:
            raise NotFoundError("Format not found")
    else:
        f = BankFileFormat(tenant_id=ctx.tenant_id, created_by=ctx.user_id)
        db.add(f)
    for key in ("name", "columns", "delimiter", "header", "date_format", "decimals", "debit_account_hint", "status"):
        if key in data and data[key] is not None:
            setattr(f, key, data[key])
    f.debit_account_hint = data.get("debit_account_hint") or None
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("A format with this name exists", code="duplicate_name") from None
    audit_service.record(
        db,
        ctx=ctx,
        action="bank_file.format_saved",
        resource_type="bank_file_format",
        resource_id=f.id,
        metadata={"name": f.name, "columns": f.columns},
    )
    db.commit()
    return _format_out(f)


# --- files -------------------------------------------------------------------------------------


def _user_name(db: Session, user_id: uuid.UUID | None) -> str | None:
    return db.scalar(select(User.full_name).where(User.id == user_id)) if user_id else None


def _file_out(db: Session, f: BankSalaryFile, *, lines: bool = False) -> dict[str, Any]:
    period = db.scalar(
        select(PayrollPeriod.name)
        .join(PayrollRun, PayrollRun.period_id == PayrollPeriod.id)
        .where(PayrollRun.id == f.run_id)
    )
    out: dict[str, Any] = {
        "id": f.id,
        "number": f.number,
        "run_id": f.run_id,
        "period": period,
        "format_name": f.format_snapshot.get("name"),
        "status": f.status,
        "currency": f.currency,
        "value_date": f.value_date,
        "line_count": f.line_count,
        "total_amount": f.total_amount,
        "excluded": f.excluded,
        "prepared_by": _user_name(db, f.prepared_by),
        "prepared_by_id": f.prepared_by,
        "decided_by": _user_name(db, f.decided_by),
        "decided_at": f.decided_at,
        "decision_comment": f.decision_comment,
        "generated": f.file_id is not None,
        "sha256": f.sha256,
        "validation": f.validation,
        "download_count": f.download_count,
        "created_at": f.created_at,
    }
    if lines:
        rows = db.execute(
            select(BankSalaryFileLine, Employee.employee_code, Employee.first_name, Employee.last_name)
            .join(Employee, Employee.id == BankSalaryFileLine.employee_id)
            .where(BankSalaryFileLine.file_id == f.id)
            .order_by(Employee.employee_code)
        ).all()
        out["lines"] = [
            {
                "employee_code": code,
                "employee_name": f"{first} {last or ''}".strip(),
                "amount": line.amount,
                "account": f"••••{line.account_last4}",
                "routing_code": line.routing_code,
                "active": line.active,
            }
            for line, code, first, last in rows
        ]
    return out


def list_files(db: Session, ctx: AuthContext, run_id: uuid.UUID | None = None) -> list[dict[str, Any]]:
    _can_view(ctx)
    q = select(BankSalaryFile).where(BankSalaryFile.tenant_id == ctx.tenant_id)
    if run_id:
        q = q.where(BankSalaryFile.run_id == run_id)
    return [_file_out(db, f) for f in db.scalars(q.order_by(BankSalaryFile.created_at.desc()).limit(200))]


def _get(db: Session, ctx: AuthContext, file_id: uuid.UUID, *, lock: bool = False) -> BankSalaryFile:
    q = select(BankSalaryFile).where(BankSalaryFile.id == file_id, BankSalaryFile.tenant_id == ctx.tenant_id)
    f = db.scalar(q.with_for_update() if lock else q)
    if f is None:
        raise NotFoundError("Bank file not found")
    return f


def get(db: Session, ctx: AuthContext, file_id: uuid.UUID) -> dict[str, Any]:
    _can_view(ctx)
    return _file_out(db, _get(db, ctx, file_id), lines=True)


def _next_number(db: Session, tenant_id: uuid.UUID) -> str:
    count = (
        db.scalar(select(func.count()).select_from(BankSalaryFile).where(BankSalaryFile.tenant_id == tenant_id)) or 0
    )
    return f"BSF-{count + 1:05d}"


def prepare(
    db: Session, ctx: AuthContext, *, run_id: uuid.UUID, format_id: uuid.UUID, value_date: date
) -> dict[str, Any]:
    """Maker step: choose who is paid. Nothing is generated or sent yet."""
    _require(ctx, Perm.PAYROLL_PROCESS, "You cannot prepare bank salary files")
    run = db.scalar(
        select(PayrollRun).where(PayrollRun.id == run_id, PayrollRun.tenant_id == ctx.tenant_id).with_for_update()
    )
    if run is None:
        raise NotFoundError("Payroll run not found")
    if run.status not in EXPORTABLE_RUN_STATUSES:
        raise ConflictError("Only an approved payroll run can be exported to the bank", code="run_not_approved")
    fmt = db.get(BankFileFormat, format_id)
    if fmt is None or fmt.tenant_id != ctx.tenant_id or fmt.status != "active":
        raise NotFoundError("Format not found")
    if value_date < date.today():
        raise ValidationFailedError("The value date cannot be in the past", details=[{"field": "value_date"}])

    taken = set(
        db.scalars(
            select(BankSalaryFileLine.run_item_id)
            .join(PayrollRunItem, PayrollRunItem.id == BankSalaryFileLine.run_item_id)
            .where(PayrollRunItem.run_id == run.id, BankSalaryFileLine.active.is_(True))
        )
    )
    items = db.execute(
        select(PayrollRunItem, Employee.employee_code)
        .join(Employee, Employee.id == PayrollRunItem.employee_id)
        .where(PayrollRunItem.run_id == run.id)
        .order_by(Employee.employee_code)
    ).all()
    accounts = {
        a.employee_id: a
        for a in db.scalars(
            select(BankAccount).where(
                BankAccount.tenant_id == ctx.tenant_id, BankAccount.employee_id.in_([i.employee_id for i, _ in items])
            )
        )
    }
    included: list[tuple[PayrollRunItem, BankAccount]] = []
    excluded: list[dict[str, Any]] = []
    for item, code in items:
        acct = accounts.get(item.employee_id)
        reason = None
        if item.id in taken:
            reason = "already_in_a_bank_file"
        elif item.payment_status == "paid":
            reason = "already_paid"
        elif item.status == "error":
            reason = "payroll_error"
        elif item.net <= 0:
            reason = "no_net_pay"
        elif acct is None:
            reason = "no_bank_account"
        elif acct.status != "verified":
            reason = "bank_account_not_verified"
        elif item.currency != run.currency:
            reason = "currency_mismatch"
        if reason:
            excluded.append({"employee_code": code, "reason": reason, "amount": str(item.net)})
        else:
            assert acct is not None
            included.append((item, acct))
    if not included:
        raise ConflictError("No one in this run can be paid by bank file", code="nothing_to_pay")

    f = BankSalaryFile(
        tenant_id=ctx.tenant_id,
        number=_next_number(db, ctx.tenant_id),
        run_id=run.id,
        format_id=fmt.id,
        format_snapshot=_format_out(fmt) | {"id": str(fmt.id), "updated_at": None},
        status="pending_approval",
        currency=run.currency,
        value_date=value_date,
        line_count=len(included),
        total_amount=sum((i.net for i, _ in included), Decimal("0")),
        excluded=excluded,
        prepared_by=ctx.user_id,
    )
    db.add(f)
    db.flush()
    for item, acct in included:
        db.add(
            BankSalaryFileLine(
                tenant_id=ctx.tenant_id,
                file_id=f.id,
                run_item_id=item.id,
                employee_id=item.employee_id,
                bank_account_id=acct.id,
                amount=item.net,
                account_last4=acct.account_last4,
                routing_code=acct.routing_code,
            )
        )
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise ConflictError("Someone included these employees in another bank file", code="duplicate_payment") from None
    audit_service.record(
        db,
        ctx=ctx,
        action="bank_file.prepared",
        resource_type="bank_salary_file",
        resource_id=f.id,
        metadata={
            "number": f.number,
            "run_id": str(run.id),
            "lines": f.line_count,
            "total": str(f.total_amount),
            "excluded": len(excluded),
        },
    )
    db.commit()
    return _file_out(db, f, lines=True)


def _render(db: Session, f: BankSalaryFile) -> tuple[str, list[dict[str, Any]]]:
    """Build the file text. Refuses if any account changed since preparation."""
    fmt = f.format_snapshot
    rows = db.execute(
        select(BankSalaryFileLine, BankAccount, Employee)
        .join(Employee, Employee.id == BankSalaryFileLine.employee_id)
        .outerjoin(BankAccount, BankAccount.id == BankSalaryFileLine.bank_account_id)
        .where(BankSalaryFileLine.file_id == f.id, BankSalaryFileLine.active.is_(True))
        .order_by(Employee.employee_code)
    ).all()
    period = (
        db.scalar(
            select(PayrollPeriod.name)
            .join(PayrollRun, PayrollRun.period_id == PayrollPeriod.id)
            .where(PayrollRun.id == f.run_id)
        )
        or ""
    )
    changed = [
        e.employee_code
        for line, acct, e in rows
        if acct is None
        or acct.status != "verified"
        or acct.account_last4 != line.account_last4
        or acct.routing_code != line.routing_code
    ]
    if changed:
        raise ConflictError(
            f"Bank details changed after preparation for {', '.join(changed[:5])}; "
            "reject this file and prepare a new one.",
            code="bank_details_changed",
        )
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=fmt["delimiter"], lineterminator="\r\n")
    if fmt["header"]:
        writer.writerow([FIELDS[c] for c in fmt["columns"]])
    expected: list[dict[str, Any]] = []
    quant = Decimal(1).scaleb(-int(fmt["decimals"]))
    for line, acct, e in rows:
        number = fernet.decrypt(acct.account_number_encrypted) or ""
        values = {
            "employee_code": e.employee_code,
            "employee_name": e.full_name,
            "account_holder": acct.account_holder,
            "account_number": number,
            "routing_code": acct.routing_code,
            "bank_name": acct.bank_name,
            "amount": str(line.amount.quantize(quant)),
            "currency": f.currency,
            "value_date": f.value_date.strftime(fmt["date_format"]),
            "reference": f"{f.number}-{e.employee_code}"[:35],
            "narration": f"Salary {period}"[:35],
        }
        writer.writerow([safe_cell(values[c]) for c in fmt["columns"]])
        expected.append(
            {"account_number": number, "routing_code": acct.routing_code, "amount": line.amount.quantize(quant)}
        )
    return buffer.getvalue(), expected


def _validate(text: str, f: BankSalaryFile, expected: list[dict[str, Any]]) -> dict[str, Any]:
    """Read the generated file back and compare it with what was approved."""
    fmt = f.format_snapshot
    rows = list(csv.reader(io.StringIO(text), delimiter=fmt["delimiter"]))
    if fmt["header"]:
        rows = rows[1:]
    cols = fmt["columns"]
    problems = []
    if len(rows) != f.line_count or len(expected) != f.line_count:
        problems.append("row_count")
    total = Decimal("0")
    for row, exp in zip(rows, expected, strict=False):
        rec = dict(zip(cols, row, strict=False))
        amount = Decimal(rec["amount"])
        total += amount
        if rec["account_number"] != exp["account_number"] or not rec["account_number"]:
            problems.append("account_number")
        if rec["routing_code"] != exp["routing_code"]:
            problems.append("routing_code")
        if amount != exp["amount"] or amount <= 0:
            problems.append("amount")
    if total != f.total_amount:
        problems.append("total")
    return {
        "ok": not problems,
        "problems": sorted(set(problems)),
        "rows": len(rows),
        "total": str(total),
        "checked_at": _now().isoformat(),
    }


def decide(db: Session, ctx: AuthContext, file_id: uuid.UUID, *, approve: bool, comment: str | None) -> dict[str, Any]:
    """Checker step. Approval generates, validates and stores the encrypted file."""
    from app.integrations.storage import get_storage, new_key  # noqa: PLC0415

    _require(ctx, Perm.PAYROLL_APPROVE, "You cannot approve bank salary files")
    f = _get(db, ctx, file_id, lock=True)
    if f.status != "pending_approval":
        raise ConflictError("This file has already been decided", code="already_decided")
    if f.prepared_by == ctx.user_id:
        raise ConflictError("The person who prepared a bank file cannot approve it", code="maker_checker")
    run = db.get_one(PayrollRun, f.run_id)
    if approve and run.status not in EXPORTABLE_RUN_STATUSES:
        raise ConflictError("The payroll run is no longer approved", code="run_not_approved")
    if not approve and not (comment or "").strip():
        raise ValidationFailedError("Give a reason for rejecting", details=[{"field": "comment"}])
    f.decided_by, f.decided_at, f.decision_comment = ctx.user_id, _now(), (comment or "").strip() or None
    if not approve:
        f.status = "rejected"
        db.execute(update(BankSalaryFileLine).where(BankSalaryFileLine.file_id == f.id).values(active=False))
        audit_service.record(
            db,
            ctx=ctx,
            action="bank_file.rejected",
            resource_type="bank_salary_file",
            resource_id=f.id,
            metadata={"number": f.number, "comment": f.decision_comment},
        )
        db.commit()
        return _file_out(db, f, lines=True)

    text, expected = _render(db, f)
    validation = _validate(text, f, expected)
    if not validation["ok"]:
        db.rollback()
        raise ConflictError(
            f"The generated file failed validation: {', '.join(validation['problems'])}", code="validation_failed"
        )
    raw = text.encode("utf-8")
    digest = hashlib.sha256(raw).hexdigest()
    sealed = fernet.encrypt(text).encode("ascii")
    key = new_key(ctx.tenant_id, PURPOSE, "enc")
    get_storage().put(key, sealed, "application/octet-stream")
    stored = StoredFile(
        tenant_id=ctx.tenant_id,
        purpose=PURPOSE,
        storage_key=key,
        content_type="application/octet-stream",
        size_bytes=len(sealed),
        sha256=hashlib.sha256(sealed).hexdigest(),
        original_name=f"{f.number}.enc",
        uploaded_by=ctx.user_id,
        scan_status="not_required",
    )
    db.add(stored)
    db.flush()
    f.status, f.file_id, f.sha256, f.validation = "approved", stored.id, digest, validation
    audit_service.record(
        db,
        ctx=ctx,
        action="bank_file.approved",
        resource_type="bank_salary_file",
        resource_id=f.id,
        metadata={"number": f.number, "sha256": digest, "lines": f.line_count, "total": str(f.total_amount)},
    )
    db.commit()
    return _file_out(db, f, lines=True)


def cancel(db: Session, ctx: AuthContext, file_id: uuid.UUID, reason: str) -> dict[str, Any]:
    """Withdraw a file (for example the bank refused it) so its employees can be prepared again.
    Payment outcomes are never changed here."""
    _require(ctx, Perm.PAYROLL_PROCESS, "You cannot cancel bank salary files")
    if len((reason or "").strip()) < 5:
        raise ValidationFailedError("Give a reason", details=[{"field": "reason"}])
    f = _get(db, ctx, file_id, lock=True)
    if f.status not in ("pending_approval", "approved"):
        raise ConflictError("This file cannot be cancelled", code="not_cancellable")
    f.status = "cancelled"
    f.decision_comment = reason.strip()
    db.execute(update(BankSalaryFileLine).where(BankSalaryFileLine.file_id == f.id).values(active=False))
    audit_service.record(
        db,
        ctx=ctx,
        action="bank_file.cancelled",
        resource_type="bank_salary_file",
        resource_id=f.id,
        metadata={"number": f.number, "reason": reason.strip()},
    )
    db.commit()
    return _file_out(db, f, lines=True)


def download(db: Session, ctx: AuthContext, file_id: uuid.UUID) -> tuple[bytes, str]:
    from app.services import file_service  # noqa: PLC0415

    _require(ctx, Perm.PAYROLL_PROCESS, "You cannot download bank salary files")
    f = _get(db, ctx, file_id, lock=True)
    if f.status != "approved" or f.file_id is None:
        raise ConflictError("Only an approved file can be downloaded", code="not_approved")
    found = file_service.read(db, ctx.tenant_id, f.file_id)
    if found is None:
        raise NotFoundError("File not found")
    text = fernet.decrypt(found[0].decode("ascii"))
    if text is None or hashlib.sha256(text.encode("utf-8")).hexdigest() != f.sha256:
        raise ConflictError("The stored file failed its integrity check", code="integrity")
    f.download_count += 1
    audit_service.record(
        db,
        ctx=ctx,
        action="bank_file.downloaded",
        resource_type="bank_salary_file",
        resource_id=f.id,
        metadata={"number": f.number, "sha256": f.sha256},
    )
    db.commit()
    ext = "txt" if f.format_snapshot.get("delimiter") in ("|", "\t") else "csv"
    return text.encode("utf-8"), f"{f.number}.{ext}"
