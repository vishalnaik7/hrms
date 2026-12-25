"""Phase 15 APIs: operations dashboard, audit explorer extras (export, retention, integrity),
company notification settings, incident notices, AI-assisted operations and the platform console's
operations, feature flags and incidents.

Every company route takes the company from the authenticated session; no route accepts a tenant id.
"""

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from app.api.deps import DB, Auth, AuthContext, PlatformContext, require, require_platform, require_platform_step_up
from app.core.csv_safe import stream_csv
from app.core.permissions import Perm
from app.services import (
    ai_operations_service,
    audit_integrity_service,
    audit_service,
    notification_service,
    ops_service,
    platform_controls_service,
)

router = APIRouter(tags=["operations"])
platform_router = APIRouter(prefix="/platform", tags=["platform"])

OpsReader = Annotated[AuthContext, Depends(require(Perm.OPERATIONS_READ))]
AuditExporter = Annotated[AuthContext, Depends(require(Perm.AUDIT_READ, Perm.AUDIT_EXPORT))]
AuditManager = Annotated[AuthContext, Depends(require(Perm.AUDIT_MANAGE))]
AuditReader = Annotated[AuthContext, Depends(require(Perm.AUDIT_READ))]
PlatformOps = Annotated[PlatformContext, Depends(require_platform(Perm.PLATFORM_OPERATIONS_READ))]
PlatformFlags = Annotated[PlatformContext, Depends(require_platform_step_up(Perm.PLATFORM_FLAGS_MANAGE))]
PlatformIncidents = Annotated[PlatformContext, Depends(require_platform(Perm.PLATFORM_INCIDENTS_MANAGE))]
PlatformAudit = Annotated[PlatformContext, Depends(require_platform(Perm.PLATFORM_AUDIT_READ))]
Category = Literal[
    "authentication",
    "access",
    "employees",
    "payroll",
    "workflows",
    "integrations",
    "administration",
    "approvals",
    "exports",
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


# --- Operations dashboard ------------------------------------------------------------------------


@router.get("/operations/overview")
def operations_overview(
    db: DB,
    ctx: OpsReader,
    date_from: date | None = None,
    date_to: date | None = None,
    department_id: uuid.UUID | None = None,
) -> dict:
    """Workflow runs, approvals and SLA, integrations, webhook deliveries, notification delivery,
    failed background jobs and API errors of the caller's company, from stored records."""
    return ops_service.overview(db, ctx, date_from=date_from, date_to=date_to, department_id=department_id)


@router.get("/operations/overview.csv", response_class=StreamingResponse)
def operations_export(
    db: DB,
    ctx: Annotated[AuthContext, Depends(require(Perm.OPERATIONS_READ, Perm.REPORTS_EXPORT))],
    date_from: date | None = None,
    date_to: date | None = None,
    department_id: uuid.UUID | None = None,
) -> StreamingResponse:
    """The dashboard's figures as CSV (metric, value). Needs ``reports:export`` too; audited."""
    data = ops_service.overview(db, ctx, date_from=date_from, date_to=date_to, department_id=department_id)
    rows: list[list[Any]] = []

    def walk(prefix: str, value: Any) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(f"{prefix}.{k}" if prefix else str(k), v)
        elif isinstance(value, list):
            for i, v in enumerate(value):
                walk(f"{prefix}[{i}]", v)
        else:
            rows.append([prefix, "" if value is None else value])

    for section in ("workflows", "approvals", "integrations", "webhooks", "notifications", "background_jobs"):
        walk(section, data[section])
    walk("api", {k: v for k, v in data["api"].items() if k in ("requests", "server_errors", "server_error_rate")})
    audit_service.record(
        db,
        ctx=ctx,
        action="operations.exported",
        resource_type="operations",
        metadata={"from": str(data["date_from"]), "to": str(data["date_to"]), "rows": len(rows)},
    )
    db.commit()
    name = f"operations-{data['date_from']}-{data['date_to']}.csv"
    return StreamingResponse(
        stream_csv(["metric", "value"], rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


# --- Audit ---------------------------------------------------------------------------------------


@router.get("/audit-logs/export.csv", response_class=StreamingResponse, tags=["audit"])
def audit_export(
    db: DB,
    ctx: AuditExporter,
    resource_type: Annotated[str | None, Query(max_length=60)] = None,
    action: Annotated[str | None, Query(max_length=60)] = None,
    actor_user_id: uuid.UUID | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
    category: Category | None = None,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> StreamingResponse:
    """The company audit trail as CSV (masked, at most 50,000 rows). The export is audited."""
    filters = {
        "resource_type": resource_type,
        "action": action,
        "actor_user_id": actor_user_id,
        "created_from": created_from,
        "created_to": created_to,
        "category": category,
        "q": q,
    }
    _, rows = audit_service.export_rows(db, ctx, filters)
    return StreamingResponse(
        stream_csv(audit_service.EXPORT_HEADER, rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="audit-trail.csv"'},
    )


class RetentionIn(_Strict):
    retention_days: int | None = Field(default=None, ge=1, le=3650)


@router.get("/audit/settings", tags=["audit"])
def audit_settings(db: DB, ctx: AuditReader) -> dict:
    return audit_integrity_service.settings(db, ctx)


@router.put("/audit/settings", tags=["audit"])
def set_audit_settings(body: RetentionIn, db: DB, ctx: AuditManager) -> dict:
    """Retention in days (365-3650) or null to keep everything. Only whole sealed ranges older than
    this are removed, by the worker."""
    return audit_integrity_service.set_retention(db, ctx, body.retention_days)


@router.post("/audit/verify", tags=["audit"])
def audit_verify(db: DB, ctx: AuditManager) -> dict:
    """Recompute the hash chain over the company's sealed audit ranges."""
    return audit_integrity_service.verify_company(db, ctx)


# --- Company notification settings ---------------------------------------------------------------


class CategorySettingIn(_Strict):
    category: str = Field(max_length=40)
    email_enabled: bool = True
    push_enabled: bool = True
    email_subject: str | None = Field(default=None, max_length=200)
    email_intro: str | None = Field(default=None, max_length=1000)


class CategorySettingsIn(_Strict):
    items: list[CategorySettingIn] = Field(min_length=1, max_length=20)


@router.get("/notifications/company-settings", tags=["notifications"])
def company_notification_settings(db: DB, ctx: Auth) -> list[dict]:
    return notification_service.company_settings(db, ctx)


@router.put("/notifications/company-settings", tags=["notifications"])
def update_company_notification_settings(body: CategorySettingsIn, db: DB, ctx: Auth) -> list[dict]:
    """Per category: whether e-mail and push may be sent at all, and optional e-mail wording
    (``{company}`` is the only placeholder; titles never go in the subject)."""
    return notification_service.update_company_settings(db, ctx, [i.model_dump() for i in body.items])


# --- Incident notices (any signed-in company user) -----------------------------------------------


@router.get("/incidents/active", tags=["operations"])
def active_incidents(db: DB, ctx: Auth) -> list[dict]:
    return platform_controls_service.active_for_companies(db)


# --- AI-assisted operations ----------------------------------------------------------------------


class TextIn(_Strict):
    text: str = Field(min_length=1, max_length=2000)


@router.post("/assistant/ops/approval-summary", tags=["assistant"])
def ai_approval_summary(db: DB, ctx: Auth) -> dict:
    """A summary of the caller's own pending approvals (counts and ages; no names). Decides nothing."""
    return ai_operations_service.approval_summary(db, ctx)


@router.post("/assistant/ops/classify", tags=["assistant"])
def ai_classify(body: TextIn, db: DB, ctx: Auth) -> dict:
    """Where an employee query belongs. Concerns such as harassment always go to a person."""
    return ai_operations_service.classify_query(db, ctx, body.text)


@router.post("/assistant/ops/report-request", tags=["assistant"])
def ai_report_request(body: TextIn, db: DB, ctx: Auth) -> dict:
    """A report-builder definition for a plain-language request, checked against the caller's
    catalogue. Nothing is run or saved."""
    return ai_operations_service.report_request(db, ctx, body.text)


@router.post("/integrations/deliveries/{delivery_id}/explain", tags=["integrations"])
def ai_explain_delivery(delivery_id: int, db: DB, ctx: Auth) -> dict:
    return ai_operations_service.explain_delivery(db, ctx, delivery_id)


# --- Platform console ----------------------------------------------------------------------------


@platform_router.get("/operations")
def platform_operations(db: DB, ctx: PlatformOps, days: Annotated[int, Query(ge=1, le=30)] = 7) -> dict:
    """Tenant health, worker jobs, integration and delivery health, notification failures and API
    metrics: counts and route names only, no employee data."""
    return ops_service.platform_overview(db, ctx, days=days)


@platform_router.get("/flags")
def platform_flags(db: DB, ctx: PlatformOps) -> list[dict]:
    return platform_controls_service.list_flags(db, ctx)


class FlagIn(_Strict):
    enabled: bool
    reason: str = Field(min_length=5, max_length=300)


@platform_router.put("/flags/{key}")
def set_platform_flag(key: str, body: FlagIn, db: DB, ctx: PlatformFlags) -> list[dict]:
    return platform_controls_service.set_flag(db, ctx, key, body.enabled, body.reason)


@platform_router.get("/incidents")
def platform_incident_list(db: DB, ctx: PlatformOps) -> list[dict]:
    return platform_controls_service.list_incidents(db, ctx)


class IncidentIn(_Strict):
    title: str = Field(min_length=3, max_length=200)
    severity: Literal["minor", "major", "critical"]
    components: list[str] = Field(min_length=1, max_length=10)
    public_message: str = Field(min_length=5, max_length=1000)
    status: Literal["investigating", "identified", "monitoring"] = "investigating"


@platform_router.post("/incidents", status_code=201)
def platform_open_incident(body: IncidentIn, db: DB, ctx: PlatformIncidents) -> dict:
    return platform_controls_service.open_incident(db, ctx, body.model_dump())


class IncidentUpdateIn(_Strict):
    status: Literal["investigating", "identified", "monitoring", "resolved"]
    message: str = Field(min_length=5, max_length=1000)
    severity: Literal["minor", "major", "critical"] | None = None
    components: list[str] | None = Field(default=None, max_length=10)


@platform_router.post("/incidents/{incident_id}/updates")
def platform_update_incident(incident_id: uuid.UUID, body: IncidentUpdateIn, db: DB, ctx: PlatformIncidents) -> dict:
    return platform_controls_service.update_incident(db, ctx, incident_id, body.model_dump(exclude_none=True))


@platform_router.post("/audit/verify")
def platform_audit_verify(db: DB, ctx: PlatformAudit) -> dict:
    """Recompute the hash chain over the platform-level audit rows (companies' rows are not read)."""
    result = audit_integrity_service.verify(db, None)
    audit_service.record(
        db, ctx=ctx, action="audit.verified", resource_type="audit_log", metadata={"intact": result["intact"]}
    )
    db.commit()
    return result
