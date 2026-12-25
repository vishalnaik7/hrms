import hmac
import time
from collections.abc import Callable

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from sqlalchemy import text
from starlette.concurrency import run_in_threadpool

from app.api.deps import DB
from app.core.config import get_settings
from app.core.redis import get_redis

router = APIRouter(prefix="/health", tags=["health"])

# Object storage and the malware scanner are checked at most every 10 seconds (probes are frequent)
# and only *degrade* readiness: uploads already fail closed (files stay "pending scan") and taking
# every instance out of the load balancer because MinIO or ClamAV blinked would stop all traffic.
_DEPENDENCY_TTL = 10.0
_cache: dict[str, tuple[float, str]] = {}


def _cached(name: str, check: Callable[[], str]) -> str:
    now = time.monotonic()
    hit = _cache.get(name)
    if hit and now - hit[0] < _DEPENDENCY_TTL:
        return hit[1]
    try:
        value = check()
    except Exception:  # noqa: BLE001 - reported, never raised from a probe
        value = "degraded"
    _cache[name] = (now, value)
    return value


def _storage() -> str:
    from app.integrations.storage import get_storage

    return "ok" if get_storage().health().ok else "degraded"


def _scanner() -> str:
    s = get_settings()
    if s.document_scanner == "none":
        return "disabled"
    from app.integrations.scanner import ClamdScanner

    return "ok" if ClamdScanner(s.clamav_host, s.clamav_port, timeout=2.0).version() else "degraded"


@router.get("/live")
def live() -> dict:
    # Phase 16: the release identifier lets a deployment confirm which build answers.
    return {"status": "ok", "version": get_settings().app_version}


@router.get("/metrics", include_in_schema=False)
async def metrics(request: Request) -> PlainTextResponse:
    """Phase 16: Prometheus metrics. Off (404) unless METRICS_TOKEN is set; then the scraper sends
    ``Authorization: Bearer <METRICS_TOKEN>``. Aggregates only, no company or personal data."""
    token = get_settings().metrics_token
    if not token:
        return PlainTextResponse("Not found\n", status_code=404)
    supplied = request.headers.get("authorization", "")
    expected = f"Bearer {token}"
    if not hmac.compare_digest(supplied.encode(), expected.encode()):
        return PlainTextResponse(
            "Unauthorized\n", status_code=401, headers={"WWW-Authenticate": 'Bearer realm="metrics"'}
        )
    from app.services import metrics_service  # noqa: PLC0415

    body = await run_in_threadpool(metrics_service.collect)
    return PlainTextResponse(body, media_type="text/plain; version=0.0.4; charset=utf-8")


@router.get("/ready")
def ready(db: DB) -> JSONResponse:
    checks: dict[str, str] = {}
    try:
        db.execute(text("SELECT 1"))
        checks["database"] = "ok"
    except Exception:
        checks["database"] = "error"
    client = get_redis()
    if client is None:
        checks["redis"] = "disabled"
    else:
        try:
            client.ping()
            checks["redis"] = "ok"
        except Exception:
            # Redis is optional (in-memory fallback), so it degrades rather than fails readiness.
            checks["redis"] = "degraded"
    checks["storage"] = _cached("storage", _storage)
    checks["scanner"] = _cached("scanner", _scanner)
    ok = checks["database"] == "ok"
    status = "error" if not ok else ("degraded" if "degraded" in checks.values() else "ok")
    return JSONResponse({"status": status, "checks": checks}, status_code=200 if ok else 503)
