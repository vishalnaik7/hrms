import hashlib
import logging
import time
import uuid

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.api.v1 import (
    analytics,
    assets,
    assistant,
    attendance,
    auth,
    billing,
    biometric,
    careers,
    checklists,
    comp_off,
    company,
    compensation,
    dashboard,
    documents,
    domains,
    employees,
    enablement,
    enterprise_dashboard,
    esignature,
    expense_extras,
    expenses,
    experience,
    feedback,
    governance,
    grievances,
    headcount,
    health,
    imports,
    integrations,
    leave,
    me,
    mfa,
    notifications,
    operations,
    org,
    payroll,
    payroll_exports,
    people,
    performance,
    platform,
    platform_security,
    preboarding,
    projects,
    recruitment,
    reminders,
    report_builder,
    report_library,
    reports,
    rosters,
    security,
    settlement,
    sms,
    statutory,
    surveys,
    talent,
    templates,
    timeline,
    timesheets,
    travel,
    users,
    verification,
    workflows,
)
from app.core import error_tracking
from app.core.config import get_settings
from app.core.errors import AppError, RateLimitedError
from app.core.logging import configure_logging, request_id_var
from app.core.redis import incr_window
from app.middleware.body_limit import BodySizeLimitMiddleware
from app.services import ops_service

settings = get_settings()
configure_logging(settings.log_level)
log = logging.getLogger("app")
error_tracking.init(settings)


def _error(status_code: int, code: str, message: str, details=None, headers=None) -> JSONResponse:
    body = {"error": {"code": code, "message": message, "details": details, "request_id": request_id_var.get()}}
    return JSONResponse(body, status_code=status_code, headers=headers)


# Phase 15: paths outside the general API limit (health checks have no user; inbound webhooks and
# sign-in endpoints keep their own, stricter limits).
_UNLIMITED_PREFIXES = ("/api/v1/health",)


def _limit_key(request: Request) -> str:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer ") and len(auth) > 7:
        return "rl:api:t:" + hashlib.sha256(auth[7:].encode()).hexdigest()[:24]
    client = request.client.host if request.client else "unknown"
    return "rl:api:ip:" + client


def create_app() -> FastAPI:
    # Phase 16: interactive docs and the schema are off in staging/production unless API_DOCS_ENABLED.
    docs = settings.docs_enabled
    app = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        openapi_url="/api/v1/openapi.json" if docs else None,
        docs_url="/api/docs" if docs else None,
        redoc_url=None,
    )
    log.info("starting", extra={"version": settings.app_version, "environment": settings.environment})

    app.add_middleware(
        BodySizeLimitMiddleware,
        max_bytes=settings.max_request_body_bytes,
        # Multipart framing adds a little over the file itself.
        overrides={"/api/v1/company/imports": settings.import_max_bytes + 64 * 1024},
        # Paths matched by prefix + suffix (per-employee upload endpoints).
        pattern_overrides=[
            (r"^/api/v1/employees/[^/]+/(documents|photo)$", settings.document_max_bytes + 64 * 1024),
            (r"^/api/v1/expenses/claims/[^/]+/items/[^/]+/receipt$", settings.receipt_max_bytes + 64 * 1024),
            (r"^/api/v1/leave/requests/[^/]+/attachment$", settings.receipt_max_bytes + 64 * 1024),
            (r"^/api/v1/travel-requests/[^/]+/attachments$", settings.travel_attachment_max_bytes + 64 * 1024),
            (r"^/api/v1/attendance/verified-punch/(in|out)$", settings.selfie_max_bytes + 64 * 1024),
            (r"^/api/v1/preboarding-portal/tasks/[^/]+/upload$", settings.preboarding_upload_max_bytes + 64 * 1024),
        ],
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Authorization", "Content-Type", "X-Requested-With", "X-Request-ID"],
        max_age=600,
    )

    @app.middleware("http")
    async def request_context(request: Request, call_next):
        incoming = request.headers.get("x-request-id", "")
        rid = incoming if 0 < len(incoming) <= 64 else uuid.uuid4().hex
        token = request_id_var.set(rid)
        start = time.perf_counter()
        path = request.url.path
        limit = settings.api_rate_limit_per_minute
        if limit > 0 and path.startswith("/api/v1/") and not path.startswith(_UNLIMITED_PREFIXES):
            count, retry_after = await run_in_threadpool(incr_window, _limit_key(request), 60)
            if count > limit:
                limited = _error(
                    429,
                    "rate_limited",
                    "Too many requests. Please wait a moment and try again.",
                    headers={"Retry-After": str(retry_after), "X-Request-ID": rid},
                )
                request_id_var.reset(token)
                return limited
        # Exceptions propagate to the handlers below with the request id still set.
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - start) * 1000, 1)
        response.headers["X-Request-ID"] = rid
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        if settings.cookie_secure:
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
        if request.url.path.startswith("/api/v1/") and "cache-control" not in response.headers:
            response.headers["Cache-Control"] = "no-store"
        route = request.scope.get("route")
        if route is not None and path.startswith("/api/v1/"):
            host = getattr(request.state, "resolved_host", None)
            ops_service.observe(
                getattr(host, "tenant_id", None),
                request.method,
                getattr(route, "path", path),
                response.status_code,
                duration_ms,
            )
        log.info(
            "request",
            extra={
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        request_id_var.reset(token)
        return response

    @app.exception_handler(AppError)
    async def app_error_handler(_: Request, exc: AppError):
        headers = {"Retry-After": str(exc.retry_after)} if isinstance(exc, RateLimitedError) else None
        if exc.status_code == 401:
            headers = {"WWW-Authenticate": "Bearer"}
        return _error(exc.status_code, exc.code, exc.message, exc.details, headers)

    @app.exception_handler(RequestValidationError)
    async def validation_handler(_: Request, exc: RequestValidationError):
        details = [
            {
                "field": ".".join(str(p) for p in err["loc"] if p not in ("body", "query", "path")),
                "message": err["msg"],
            }
            for err in exc.errors()
        ]
        return _error(422, "validation_failed", "Request validation failed", details)

    @app.exception_handler(IntegrityError)
    async def integrity_handler(_: Request, exc: IntegrityError):
        log.warning("integrity error", extra={"error": str(exc.orig)})
        return _error(409, "conflict", "The request conflicts with existing data")

    @app.exception_handler(Exception)
    async def unhandled_handler(_: Request, exc: Exception):
        log.exception("unhandled error")
        error_tracking.capture(exc)
        return _error(500, "internal_error", "An unexpected error occurred")

    api = "/api/v1"
    # Probes are served at /health/* (for orchestrators, any Host) and under /api/v1.
    app.include_router(health.router)
    app.include_router(health.router, prefix=api)
    app.include_router(auth.router, prefix=api)
    app.include_router(security.public, prefix=api)
    app.include_router(security.company, prefix=api)
    app.include_router(security.me, prefix=api)
    # Phase 19, batch 4: two-step verification.
    app.include_router(mfa.public, prefix=api)
    app.include_router(mfa.me, prefix=api)
    app.include_router(mfa.company, prefix=api)
    app.include_router(payroll_exports.router, prefix=api)
    app.include_router(expense_extras.router, prefix=api)
    # Phase 20: platform-console MFA and security administration.
    app.include_router(platform_security.me, prefix=api)
    app.include_router(platform_security.admin, prefix=api)
    app.include_router(platform_security.encryption, prefix=api)
    app.include_router(company.router, prefix=api)
    app.include_router(users.router, prefix=api)
    app.include_router(imports.router, prefix=api)
    app.include_router(platform.router, prefix=api)
    # Phase 15: operations, audit extras, notification settings, incidents, AI operations, platform ops.
    app.include_router(operations.router, prefix=api)
    app.include_router(operations.platform_router, prefix=api)
    # Phase 17: cost centres and dated org changes, privacy requests, legal holds, classification.
    app.include_router(governance.org, prefix=api)
    app.include_router(governance.privacy, prefix=api)
    app.include_router(billing.router, prefix=api)
    app.include_router(documents.router, prefix=api)
    # Static /onboarding and /offboarding paths first, so they are not read as record ids.
    app.include_router(templates.onboarding_extra, prefix=api)
    app.include_router(templates.offboarding_extra, prefix=api)
    app.include_router(templates.templates, prefix=api)
    app.include_router(checklists.onboarding, prefix=api)
    app.include_router(checklists.offboarding, prefix=api)
    app.include_router(checklists.tasks, prefix=api)
    app.include_router(notifications.notifications, prefix=api)
    app.include_router(notifications.announcements, prefix=api)
    app.include_router(report_builder.router, prefix=api)
    app.include_router(report_library.router, prefix=api)
    app.include_router(reports.router, prefix=api)
    # Static /attendance paths (verification) before the attendance router.
    app.include_router(verification.router, prefix=api)
    app.include_router(attendance.router, prefix=api)
    app.include_router(attendance.shifts, prefix=api)
    app.include_router(attendance.calendars, prefix=api)
    app.include_router(attendance.overtime, prefix=api)
    app.include_router(leave.router, prefix=api)
    app.include_router(payroll.router, prefix=api)
    app.include_router(payroll.payslips, prefix=api)
    app.include_router(statutory.compliance, prefix=api)
    app.include_router(statutory.statutory, prefix=api)
    app.include_router(statutory.tax, prefix=api)
    app.include_router(compensation.router, prefix=api)
    app.include_router(settlement.loans, prefix=api)
    app.include_router(settlement.advances, prefix=api)
    app.include_router(settlement.arrears, prefix=api)
    app.include_router(settlement.exits, prefix=api)
    app.include_router(settlement.clearances, prefix=api)
    app.include_router(settlement.settlements, prefix=api)
    app.include_router(settlement.encashment, prefix=api)
    app.include_router(expenses.router, prefix=api)
    app.include_router(me.router, prefix=api)
    app.include_router(me.corrections, prefix=api)
    app.include_router(experience.polls, prefix=api)
    app.include_router(experience.recognition, prefix=api)
    app.include_router(travel.router, prefix=api)
    app.include_router(assets.router, prefix=api)
    app.include_router(analytics.router, prefix=api)
    app.include_router(workflows.router, prefix=api)
    app.include_router(workflows.approvals, prefix=api)
    app.include_router(enterprise_dashboard.router, prefix=api)
    app.include_router(integrations.router, prefix=api)
    app.include_router(performance.router, prefix=api)
    app.include_router(feedback.feedback, prefix=api)
    app.include_router(feedback.one_on_ones, prefix=api)
    app.include_router(grievances.router, prefix=api)
    app.include_router(headcount.router, prefix=api)
    app.include_router(sms.router, prefix=api)
    app.include_router(domains.router, prefix=api)
    app.include_router(domains.tls, prefix=api)
    app.include_router(people.records, prefix=api)
    app.include_router(people.bank_admin, prefix=api)
    app.include_router(people.tax, prefix=api)
    app.include_router(people.policies, prefix=api)
    app.include_router(recruitment.router, prefix=api)
    app.include_router(projects.router, prefix=api)
    app.include_router(projects.tasks, prefix=api)
    app.include_router(timesheets.router, prefix=api)
    # Phase 19, batch 1.
    app.include_router(rosters.router, prefix=api)
    app.include_router(biometric.router, prefix=api)
    app.include_router(biometric.devices_api, prefix=api)
    app.include_router(comp_off.router, prefix=api)
    app.include_router(careers.admin, prefix=api)
    app.include_router(careers.public, prefix=api)
    # Phase 19, batch 2.
    app.include_router(talent.job_boards, prefix=api)
    app.include_router(talent.job_feeds, prefix=api)
    app.include_router(talent.ats, prefix=api)
    app.include_router(talent.ats_inbound, prefix=api)
    app.include_router(talent.succession, prefix=api)
    app.include_router(talent.talent, prefix=api)
    app.include_router(talent.career_paths, prefix=api)
    # Phase 19, batch 3.
    app.include_router(enablement.learning, prefix=api)
    app.include_router(enablement.helpdesk, prefix=api)
    app.include_router(enablement.letters, prefix=api)
    app.include_router(assistant.router, prefix=api)
    app.include_router(preboarding.router, prefix=api)
    app.include_router(preboarding.portal, prefix=api)
    app.include_router(timeline.router, prefix=api)
    app.include_router(surveys.router, prefix=api)
    app.include_router(reminders.router, prefix=api)
    app.include_router(esignature.router, prefix=api)
    app.include_router(esignature.webhooks, prefix=api)
    app.include_router(employees.router, prefix=api)
    app.include_router(org.router, prefix=api)
    app.include_router(dashboard.router, prefix=api)
    return app


app = create_app()
