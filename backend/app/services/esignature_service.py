"""E-signature requests (Phase 7, feature ``strength.esignature``).

- The company configures a provider adapter (``esignature:configure``); credentials are stored
  encrypted and never returned. A request can be sent only when the configuration is
  ``active`` (a successful connection test). In this installation only the *simulated* adapter
  exists (development/test, no legal effect); production offers no provider until a real
  adapter is implemented and tested, and the UI says so.
- Sending (``esignature:send``) needs read access to the document under the normal document
  rules (sensitive categories included). The employee is always the first signer.
- Webhooks: the signature is verified with the company's webhook secret (timestamp tolerance
  against replays), each provider event id is processed once (duplicates acknowledged without
  effect), and the request is found by the provider's request id, so the result can only touch
  the company that sent it. Statuses only move forward; terminal statuses never change.
- On completion the signed copy is stored as a new employee document in the same category
  (same access rules), with the SHA-256 of the file that was sent kept on the request. Every
  change is in the status history and the audit log.
"""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.billing import entitlements
from app.billing.features import ESIGNATURE
from app.core import secrets as secret_store
from app.core.config import get_settings
from app.core.context import AuthContext
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.integrations import esignature as adapters
from app.integrations.storage import get_storage, new_key
from app.models import (
    DocumentCategory,
    Employee,
    EmployeeDocument,
    ESignatureConfig,
    IntegrationWebhookEvent,
    SignatureEvent,
    SignatureRecipient,
    SignatureRequest,
    StoredFile,
    TenantDomain,
    User,
)
from app.schemas.common import Page
from app.schemas.employee import EmployeeRef
from app.schemas.esignature import (
    ESignConfigOut,
    ESignConfigWrite,
    EventOut,
    ProviderOut,
    RecipientOut,
    SignatureRequestDetail,
    SignatureRequestIn,
    SignatureRequestOut,
)
from app.services import approval_service, audit_service, document_service, file_service, notification_service

TERMINAL = ("completed", "declined", "expired", "cancelled", "failed")
WEBHOOK_PATH = "/api/v1/integrations/esignature/webhooks/{provider}"


def _now() -> datetime:
    return datetime.now(UTC)


def _webhook_url(db: Session, tenant_id: uuid.UUID, provider: str | None) -> str:
    host = db.scalar(
        select(TenantDomain.hostname).where(TenantDomain.tenant_id == tenant_id, TenantDomain.is_primary.is_(True))
    )
    return get_settings().public_url(host or "", WEBHOOK_PATH.format(provider=provider or "<provider>"))


# --- Configuration ----------------------------------------------------------------------


def _require_configure(ctx: AuthContext) -> None:
    if not ctx.has(Perm.ESIGNATURE_CONFIGURE):
        raise PermissionDeniedError("You cannot configure e-signature")


def _config(db: Session, tenant_id: uuid.UUID, *, lock: bool = False) -> ESignatureConfig | None:
    stmt = select(ESignatureConfig).where(ESignatureConfig.tenant_id == tenant_id)
    if lock:
        stmt = stmt.with_for_update()
    return db.scalar(stmt)


def config_out(db: Session, ctx: AuthContext) -> ESignConfigOut:
    if not ctx.has_any(Perm.ESIGNATURE_CONFIGURE, Perm.ESIGNATURE_SEND):
        raise PermissionDeniedError("You cannot view e-signature settings")
    c = _config(db, ctx.tenant_id)
    provider = adapters.get_provider(c.provider) if c else None
    base = {
        "feature_available": entitlements.allowed(db, ctx.tenant_id, ESIGNATURE),
        "available_providers": [
            ProviderOut(code=p.code, name=p.name, simulated=p.simulated) for p in adapters.available()
        ],
        "webhook_url": _webhook_url(db, ctx.tenant_id, c.provider if c else None),
    }
    if c is None:
        return ESignConfigOut(configured=False, **base)
    return ESignConfigOut(
        configured=True,
        provider=c.provider,
        provider_name=provider.name if provider else None,
        simulated=bool(provider and provider.simulated),
        status=c.status if provider else "unconfigured",
        account_id=c.account_id,
        api_key_hint=secret_store.hint(secret_store.decrypt(c.api_key_encrypted))
        if ctx.has(Perm.ESIGNATURE_CONFIGURE)
        else None,
        webhook_secret_set=bool(c.webhook_secret_encrypted),
        last_test_at=c.last_test_at,
        last_test_ok=c.last_test_ok,
        last_test_message=c.last_test_message,
        **base,
    )


def save_config(db: Session, ctx: AuthContext, data: ESignConfigWrite) -> ESignConfigOut:
    _require_configure(ctx)
    entitlements.ensure(db, ctx.tenant_id, ESIGNATURE, write=True)
    if adapters.get_provider(data.provider) is None:
        raise ValidationFailedError(
            "This e-signature provider is not available in this installation",
            details=[{"field": "provider", "message": "Not available"}],
        )
    c = _config(db, ctx.tenant_id, lock=True)
    if c is None:
        if not (data.api_key and data.webhook_secret):
            raise ValidationFailedError("Enter the API key and the webhook secret")
        c = ESignatureConfig(tenant_id=ctx.tenant_id)
        db.add(c)
    c.provider, c.account_id, c.updated_by = data.provider, data.account_id, ctx.user_id
    if data.api_key:
        c.api_key_encrypted = secret_store.encrypt(data.api_key)
    if data.webhook_secret:
        c.webhook_secret_encrypted = secret_store.encrypt(data.webhook_secret)
    c.status, c.last_test_ok = "configured", None  # tested again after any change
    db.flush()
    audit_service.record(
        db,
        ctx=ctx,
        action="esignature.config_saved",
        resource_type="esignature_config",
        resource_id=c.id,
        metadata={
            "provider": c.provider,
            "api_key_changed": bool(data.api_key),
            "secret_changed": bool(data.webhook_secret),
        },
    )
    db.commit()
    return config_out(db, ctx)


def _creds(c: ESignatureConfig) -> adapters.Credentials:
    return adapters.Credentials(account_id=c.account_id, api_key=secret_store.decrypt(c.api_key_encrypted))


def test_config(db: Session, ctx: AuthContext) -> ESignConfigOut:
    _require_configure(ctx)
    entitlements.ensure(db, ctx.tenant_id, ESIGNATURE, write=True)
    c = _config(db, ctx.tenant_id, lock=True)
    provider = adapters.get_provider(c.provider) if c else None
    if c is None or provider is None:
        raise NotFoundError("E-signature is not configured")
    try:
        ok, message = provider.test_connection(_creds(c))
    except Exception:  # noqa: BLE001 - provider errors are reported, not raised
        ok, message = False, "The provider could not be reached"
    c.last_test_at, c.last_test_ok, c.last_test_message = _now(), ok, message[:300]
    c.status = "active" if ok else "configured"
    audit_service.record(
        db,
        ctx=ctx,
        action="esignature.tested",
        resource_type="esignature_config",
        resource_id=c.id,
        metadata={"ok": ok},
    )
    db.commit()
    return config_out(db, ctx)


# --- Requests ---------------------------------------------------------------------------


def _out_rows(db: Session, rows: list[tuple[SignatureRequest, Employee, str, str | None]]) -> list[dict]:
    ids = [r.id for r, _, _, _ in rows]
    recipients: dict[uuid.UUID, list[RecipientOut]] = {i: [] for i in ids}
    for rec in (
        db.scalars(
            select(SignatureRecipient)
            .where(SignatureRecipient.request_id.in_(ids))
            .order_by(SignatureRecipient.position)
        )
        if ids
        else []
    ):
        recipients[rec.request_id].append(
            RecipientOut(
                position=rec.position, name=rec.name, email=rec.email, status=rec.status, signed_at=rec.signed_at
            )
        )
    out = []
    for r, emp, title, creator in rows:
        provider = adapters.REGISTRY.get(r.provider)
        out.append(
            {
                "id": r.id,
                "employee": EmployeeRef(id=emp.id, employee_code=emp.employee_code, full_name=emp.full_name),
                "document_id": r.document_id,
                "document_title": title,
                "signed_document_id": r.signed_document_id,
                "provider": r.provider,
                "simulated": bool(provider and provider.simulated),
                "subject": r.subject,
                "status": r.status,
                "expires_at": r.expires_at,
                "completed_at": r.completed_at,
                "created_at": r.created_at,
                "created_by": creator,
                "recipients": recipients[r.id],
            }
        )
    return out


def _query(ctx: AuthContext):
    return (
        select(SignatureRequest, Employee, EmployeeDocument.title, User.full_name)
        .join(Employee, Employee.id == SignatureRequest.employee_id)
        .join(EmployeeDocument, EmployeeDocument.id == SignatureRequest.document_id)
        .outerjoin(User, User.id == SignatureRequest.created_by)
        .where(SignatureRequest.tenant_id == ctx.tenant_id)
    )


def list_requests(
    db: Session,
    ctx: AuthContext,
    *,
    mine: bool,
    status: str | None,
    employee_id: uuid.UUID | None,
    page: int,
    page_size: int,
) -> Page[SignatureRequestOut]:
    stmt = _query(ctx)
    if mine:
        stmt = stmt.where(SignatureRequest.employee_id == ctx.employee_id) if ctx.employee_id else stmt.where(False)
    elif not ctx.has(Perm.ESIGNATURE_SEND):
        raise PermissionDeniedError("You cannot view signature requests")
    if status:
        stmt = stmt.where(SignatureRequest.status == status)
    if employee_id:
        stmt = stmt.where(SignatureRequest.employee_id == employee_id)
    total = db.scalar(select(func.count()).select_from(stmt.with_only_columns(SignatureRequest.id).subquery())) or 0
    rows = db.execute(
        stmt.order_by(SignatureRequest.created_at.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()
    return Page.build(
        [SignatureRequestOut(**x) for x in _out_rows(db, [tuple(r) for r in rows])], total, page, page_size
    )


def get_request(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> SignatureRequestDetail:
    row = db.execute(_query(ctx).where(SignatureRequest.id == request_id)).first()
    if row is None or not (ctx.has(Perm.ESIGNATURE_SEND) or row[0].employee_id == ctx.employee_id):
        raise NotFoundError("Signature request not found")
    data = _out_rows(db, [tuple(row)])[0]
    events = db.execute(
        select(SignatureEvent, User.full_name)
        .outerjoin(User, User.id == SignatureEvent.actor_user_id)
        .where(SignatureEvent.request_id == request_id)
        .order_by(SignatureEvent.id)
    ).all()
    return SignatureRequestDetail(
        **data,
        events=[
            EventOut(status=e.status, source=e.source, actor=name, occurred_at=e.occurred_at) for e, name in events
        ],
    )


def _event(
    db: Session,
    r: SignatureRequest,
    status: str,
    source: str,
    *,
    actor: uuid.UUID | None = None,
    event_id: str | None = None,
) -> None:
    db.add(
        SignatureEvent(
            tenant_id=r.tenant_id,
            request_id=r.id,
            status=status,
            source=source,
            actor_user_id=actor,
            provider_event_id=event_id,
        )
    )


def create_request(db: Session, ctx: AuthContext, data: SignatureRequestIn) -> SignatureRequestDetail:
    if not ctx.has(Perm.ESIGNATURE_SEND):
        raise PermissionDeniedError("You cannot send documents for signature")
    entitlements.ensure(db, ctx.tenant_id, ESIGNATURE, write=True)
    c = _config(db, ctx.tenant_id)
    provider = adapters.get_provider(c.provider) if c else None
    if c is None or provider is None or c.status != "active":
        raise ConflictError(
            "E-signature is not set up. An administrator must configure and test a provider first.",
            code="esignature_not_configured",
        )
    doc, _cat, stored = document_service._load(db, ctx, data.document_id)  # same access rules as viewing
    if doc.status != "active":
        raise ConflictError("Archived documents cannot be sent for signature", code="archived")
    # Never pass an unscanned or quarantined file on to a provider.
    file_service.ensure_servable(stored)
    content = get_storage().get(stored.storage_key)
    if content is None:
        raise NotFoundError("Document file not found")
    emp = db.get_one(Employee, doc.employee_id)
    recipients = [adapters.Recipient(name=emp.full_name, email=emp.work_email)] + [
        adapters.Recipient(name=r.name, email=str(r.email)) for r in data.extra_recipients
    ]
    expires_at = _now() + timedelta(days=data.expires_in_days)
    try:
        created = provider.create_request(
            _creds(c),
            document=content,
            filename=stored.original_name or "document",
            subject=data.subject,
            message=data.message,
            recipients=recipients,
            expires_at=expires_at,
        )
    except Exception:  # noqa: BLE001 - nothing is recorded as sent when the provider fails
        raise ConflictError("The e-signature provider did not accept the request", code="provider_error") from None
    r = SignatureRequest(
        tenant_id=ctx.tenant_id,
        employee_id=emp.id,
        document_id=doc.id,
        document_sha256=hashlib.sha256(content).hexdigest(),
        provider=provider.code,
        provider_request_id=created.provider_request_id,
        subject=data.subject,
        message=data.message,
        status="sent",
        expires_at=expires_at,
        created_by=ctx.user_id,
    )
    db.add(r)
    db.flush()
    signer_user = approval_service.user_for_employee(db, ctx.tenant_id, emp.id)
    for i, (rec, pid) in enumerate(zip(recipients, created.recipient_ids, strict=True)):
        db.add(
            SignatureRecipient(
                tenant_id=ctx.tenant_id,
                request_id=r.id,
                position=i,
                name=rec.name,
                email=rec.email,
                user_id=signer_user if i == 0 else None,
                provider_recipient_id=pid,
            )
        )
    _event(db, r, "sent", "user", actor=ctx.user_id)
    audit_service.record(
        db,
        ctx=ctx,
        action="esignature.sent",
        resource_type="signature_request",
        resource_id=r.id,
        metadata={
            "document_id": str(doc.id),
            "employee_id": str(emp.id),
            "provider": provider.code,
            "recipients": len(recipients),
        },
    )
    notification_service.notify(
        db,
        tenant_id=ctx.tenant_id,
        user_ids=[signer_user],
        type="document.signature_requested",
        title="A document was sent to you for signature",
        resource_type="signature_request",
        resource_id=r.id,
        link="/signatures",
        exclude_user=ctx.user_id,
    )
    db.commit()
    return get_request(db, ctx, r.id)


def cancel(db: Session, ctx: AuthContext, request_id: uuid.UUID) -> SignatureRequestDetail:
    if not ctx.has(Perm.ESIGNATURE_SEND):
        raise PermissionDeniedError("You cannot cancel signature requests")
    r = db.scalar(
        select(SignatureRequest)
        .where(SignatureRequest.id == request_id, SignatureRequest.tenant_id == ctx.tenant_id)
        .with_for_update()
    )
    if r is None:
        raise NotFoundError("Signature request not found")
    if r.status in TERMINAL:
        raise ConflictError("This request is already closed", code="closed")
    c = _config(db, ctx.tenant_id)
    provider = adapters.get_provider(r.provider)
    if c and provider:
        try:
            provider.cancel(_creds(c), r.provider_request_id)
        except Exception:  # noqa: BLE001
            raise ConflictError("The provider did not accept the cancellation", code="provider_error") from None
    r.status = "cancelled"
    _event(db, r, "cancelled", "user", actor=ctx.user_id)
    audit_service.record(
        db, ctx=ctx, action="esignature.cancelled", resource_type="signature_request", resource_id=r.id
    )
    db.commit()
    return get_request(db, ctx, r.id)


# --- Webhooks ---------------------------------------------------------------------------


def handle_webhook(db: Session, provider_code: str, headers: dict[str, str], body: bytes) -> str:
    """Returns "processed", "duplicate" or "ignored". Raises ``InvalidWebhook`` (400) when the
    request cannot be verified, ``LookupError`` (404) for an unknown provider."""
    provider = adapters.get_provider(provider_code)
    if provider is None:
        raise LookupError(provider_code)
    request_id = provider.request_id_of(body)
    r = (
        db.scalar(
            select(SignatureRequest)
            .where(SignatureRequest.provider == provider.code, SignatureRequest.provider_request_id == request_id)
            .with_for_update()
        )
        if request_id
        else None
    )
    c = _config(db, r.tenant_id) if r else None
    secret = secret_store.decrypt(c.webhook_secret_encrypted) if c and c.provider == provider.code else None
    if r is None or not secret:
        raise adapters.InvalidWebhook("unknown request")
    event = provider.verify_webhook(secret, headers, body)  # signature + timestamp tolerance
    if event.provider_request_id != r.provider_request_id:
        raise adapters.InvalidWebhook("request mismatch")
    inserted = db.scalar(
        pg_insert(IntegrationWebhookEvent)
        .values(
            integration="esignature",
            provider=provider.code,
            event_id=event.event_id,
            tenant_id=r.tenant_id,
            event_type=event.event_type,
            outcome="processed",
        )
        .on_conflict_do_nothing(index_elements=["integration", "provider", "event_id"])
        .returning(IntegrationWebhookEvent.id)
    )
    if inserted is None:
        db.commit()
        return "duplicate"
    outcome = _apply(db, provider, c, r, event) if c else "ignored"
    if outcome == "ignored":
        db.execute(
            update(IntegrationWebhookEvent).where(IntegrationWebhookEvent.id == inserted).values(outcome="ignored")
        )
    db.commit()
    return outcome


def _apply(db: Session, provider: Any, c: ESignatureConfig, r: SignatureRequest, event: adapters.WebhookEvent) -> str:
    if r.status in TERMINAL:
        return "ignored"  # statuses only move forward
    recipient = (
        db.scalar(
            select(SignatureRecipient).where(
                SignatureRecipient.request_id == r.id, SignatureRecipient.provider_recipient_id == event.recipient_id
            )
        )
        if event.recipient_id
        else None
    )
    t = event.event_type
    if t == "recipient_signed" and recipient and recipient.status == "pending":
        recipient.status, recipient.signed_at = "signed", _now()
        r.status = "partially_signed"
    elif t == "recipient_declined" and recipient and recipient.status == "pending":
        recipient.status, r.status = "declined", "declined"
    elif t in ("expired", "cancelled"):
        r.status = t
    elif t == "completed":
        db.execute(
            update(SignatureRecipient)
            .where(SignatureRecipient.request_id == r.id, SignatureRecipient.status == "pending")
            .values(status="signed", signed_at=_now())
        )
        _store_signed(db, provider, c, r)
        r.status, r.completed_at = "completed", _now()
    else:
        return "ignored"
    _event(db, r, r.status if t != "recipient_signed" else "recipient_signed", "webhook", event_id=event.event_id)
    audit_service.record(
        db,
        action=f"esignature.{t}",
        resource_type="signature_request",
        resource_id=r.id,
        tenant_id=r.tenant_id,
        metadata={"provider_event_id": event.event_id},
    )
    if r.status in ("completed", "declined", "expired"):
        notification_service.notify(
            db,
            tenant_id=r.tenant_id,
            user_ids=[r.created_by, approval_service.user_for_employee(db, r.tenant_id, r.employee_id)],
            type=f"document.signature_{r.status}",
            title=f"A signature request was {r.status}",
            resource_type="signature_request",
            resource_id=r.id,
            link="/signatures",
        )
    return "processed"


def _store_signed(db: Session, provider: Any, c: ESignatureConfig, r: SignatureRequest) -> None:
    original = db.get_one(EmployeeDocument, r.document_id)
    stored = db.get_one(StoredFile, original.file_id)
    content = get_storage().get(stored.storage_key) or b""
    signed = provider.fetch_signed_document(_creds(c), r.provider_request_id, content)
    key = new_key(r.tenant_id, document_service.DOCUMENT_PURPOSE, stored.storage_key.rsplit(".", 1)[-1])
    # A file coming back from a provider is scanned like an upload; an infected one is refused.
    scan = file_service.scan_upload(
        signed, tenant_id=r.tenant_id, purpose=document_service.DOCUMENT_PURPOSE, actor=None
    )
    get_storage().put(key, signed, stored.content_type)
    f = StoredFile(
        tenant_id=r.tenant_id,
        purpose=document_service.DOCUMENT_PURPOSE,
        storage_key=key,
        content_type=stored.content_type,
        size_bytes=len(signed),
        sha256=hashlib.sha256(signed).hexdigest(),
        original_name=f"signed-{stored.original_name or 'document'}"[:255],
        uploaded_by=None,
        **scan,
    )
    db.add(f)
    db.flush()
    category = db.get_one(DocumentCategory, original.category_id)
    doc = EmployeeDocument(
        tenant_id=r.tenant_id,
        employee_id=r.employee_id,
        category_id=category.id,
        title=f"{original.title} (signed)"[:200],
        file_id=f.id,
        notes="Signed copy received from the e-signature provider"
        + (" (SIMULATED - no legal effect)" if getattr(provider, "simulated", False) else ""),
    )
    db.add(doc)
    db.flush()
    r.signed_document_id = doc.id
