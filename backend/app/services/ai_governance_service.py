"""AI governance (Phase 11): configuration, quotas, versioned settings and monitoring of the
assistant built in Phase 10.

- Provider and model are installation settings (environment); they are shown, never edited here,
  and the API key is never returned.
- Each company controls: the external-provider opt-in (Phase 10), per-feature switches (policy
  answers, assistant actions), a daily request limit and a monthly token quota. The switches are
  enforced on the backend in ``assistant_service`` and ``assistant_tools``.
- Every change writes an ``ai_config_versions`` row (settings + prompt versions) and an audit entry.
- Prompts are identified by version and a short SHA-256 fingerprint; their text is not exposed.
- Monitoring reads ``ai_requests`` / ``ai_tool_calls`` (outcome, tokens, latency — never text).
  Cost is an *estimate* from the prices an administrator entered; without prices it is not shown.
"""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.context import AuthContext
from app.core.errors import PermissionDeniedError, ValidationFailedError
from app.core.permissions import Perm
from app.integrations import ai
from app.models import AiConfigVersion, AiRequest, AiSettings, AiToolCall, User
from app.services import audit_service

# Provider failures are logged as "error_<code>" (timeouts, rate limits, provider errors).
FAILED_PREFIX = "error"
EDITABLE = (
    "policy_answers_enabled",
    "assistant_actions_enabled",
    "daily_request_limit",
    "monthly_token_quota",
    "input_price_per_mtok",
    "output_price_per_mtok",
    "price_currency",
)


def _now() -> datetime:
    return datetime.now(UTC)


def prompt_versions() -> dict[str, str]:
    from app.services import assistant_drafts as drafts  # noqa: PLC0415 - import cycle
    from app.services import assistant_service as a  # noqa: PLC0415 - import cycle

    return {
        a.PROMPT_VERSION: hashlib.sha256(a.SYSTEM_PROMPT.encode()).hexdigest()[:12],
        a.CHAT_PROMPT_VERSION: hashlib.sha256(a.CHAT_SYSTEM.encode()).hexdigest()[:12],
        drafts.PROMPT_VERSION: drafts.prompt_fingerprint(),
    }


def settings_of(db: Session, tenant_id: uuid.UUID) -> AiSettings:
    return db.get(AiSettings, tenant_id) or AiSettings(
        tenant_id=tenant_id, policy_answers_enabled=True, assistant_actions_enabled=True, config_version=0
    )


def _settings_out(s: AiSettings) -> dict[str, Any]:
    return {
        "external_ai_enabled": bool(s.external_ai_enabled),
        "policy_answers_enabled": s.policy_answers_enabled is not False,
        "assistant_actions_enabled": s.assistant_actions_enabled is not False,
        "daily_request_limit": s.daily_request_limit,
        "monthly_token_quota": s.monthly_token_quota,
        "input_price_per_mtok": str(s.input_price_per_mtok) if s.input_price_per_mtok is not None else None,
        "output_price_per_mtok": str(s.output_price_per_mtok) if s.output_price_per_mtok is not None else None,
        "price_currency": s.price_currency,
        "config_version": s.config_version or 0,
    }


def month_tokens(db: Session, tenant_id: uuid.UUID) -> int:
    start = _now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    return int(
        db.scalar(
            select(func.coalesce(func.sum(AiRequest.input_tokens + AiRequest.output_tokens), 0)).where(
                AiRequest.tenant_id == tenant_id, AiRequest.created_at >= start
            )
        )
        or 0
    )


def update_settings(db: Session, ctx: AuthContext, data: dict[str, Any]) -> dict:
    """Change governance settings (``ai:knowledge:manage``). Only the listed fields; a request
    that changes nothing records no new version."""
    if not ctx.has(Perm.AI_KNOWLEDGE_MANAGE):
        raise PermissionDeniedError("You cannot change AI settings")
    unknown = set(data) - set(EDITABLE)
    if unknown:
        raise ValidationFailedError("Unknown settings: " + ", ".join(sorted(unknown)))
    for flag in ("policy_answers_enabled", "assistant_actions_enabled"):
        if flag in data and data[flag] is None:
            raise ValidationFailedError("Choose on or off", details=[{"field": flag}])
    prices = ("input_price_per_mtok", "output_price_per_mtok")
    # Create the row if missing (concurrent first saves cannot collide), then lock it so versions
    # are numbered one after another.
    db.execute(pg_insert(AiSettings).values(tenant_id=ctx.tenant_id).on_conflict_do_nothing())
    s = db.scalar(
        select(AiSettings)
        .where(AiSettings.tenant_id == ctx.tenant_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    assert s is not None
    merged = {k: data.get(k, getattr(s, k)) for k in EDITABLE}
    if any(merged[k] is not None for k in prices) and not merged["price_currency"]:
        raise ValidationFailedError("Enter the currency of the prices", details=[{"field": "price_currency"}])
    before = _settings_out(s)
    for k, v in data.items():
        setattr(s, k, v)
    after = _settings_out(s)
    changed = sorted(k for k in EDITABLE if before.get(k) != after.get(k))
    if not changed:
        return governance(db, ctx)
    s.config_version = (s.config_version or 0) + 1
    s.updated_by, s.updated_at = ctx.user_id, _now()
    snapshot = _settings_out(s)
    db.add(
        AiConfigVersion(
            tenant_id=ctx.tenant_id,
            version=s.config_version,
            settings=snapshot,
            prompt_versions=prompt_versions(),
            changed_by=ctx.user_id,
        )
    )
    audit_service.record(
        db,
        ctx=ctx,
        action="ai.settings_changed",
        resource_type="tenant",
        resource_id=ctx.tenant_id,
        metadata={"version": s.config_version, "changed": changed},
    )
    db.commit()
    return governance(db, ctx)


def history(db: Session, ctx: AuthContext) -> list[dict]:
    if not ctx.has(Perm.AI_USAGE_READ):
        raise PermissionDeniedError("You cannot view AI settings history")
    rows = db.execute(
        select(AiConfigVersion, User.full_name)
        .outerjoin(User, User.id == AiConfigVersion.changed_by)
        .where(AiConfigVersion.tenant_id == ctx.tenant_id)
        .order_by(AiConfigVersion.version.desc())
        .limit(100)
    ).all()
    return [
        {
            "version": v.version,
            "settings": v.settings,
            "prompt_versions": v.prompt_versions,
            "changed_by": name,
            "changed_at": v.created_at,
        }
        for v, name in rows
    ]


def _cost(s: AiSettings, input_tokens: int, output_tokens: int) -> dict | None:
    if s.input_price_per_mtok is None or s.output_price_per_mtok is None or not s.price_currency:
        return None
    amount = (
        Decimal(input_tokens) * s.input_price_per_mtok + Decimal(output_tokens) * s.output_price_per_mtok
    ) / Decimal(1_000_000)
    return {"amount": str(amount.quantize(Decimal("0.01"))), "currency": s.price_currency, "basis": "admin_prices"}


def governance(db: Session, ctx: AuthContext, days: int = 30) -> dict:
    """Configuration and monitoring for ``ai:usage:read``."""
    if not ctx.has(Perm.AI_USAGE_READ):
        raise PermissionDeniedError("You cannot view AI governance")
    days = max(1, min(days, 365))
    t = ctx.tenant_id
    since = _now() - timedelta(days=days)
    s = settings_of(db, t)
    in_range = (AiRequest.tenant_id == t, AiRequest.created_at >= since)
    total, failed, tokens_in, tokens_out, p50, p95 = db.execute(
        select(
            func.count(),
            func.count().filter(AiRequest.status.startswith(FAILED_PREFIX)),
            func.coalesce(func.sum(AiRequest.input_tokens), 0),
            func.coalesce(func.sum(AiRequest.output_tokens), 0),
            func.percentile_cont(0.5).within_group(AiRequest.latency_ms),
            func.percentile_cont(0.95).within_group(AiRequest.latency_ms),
        ).where(*in_range)
    ).one()
    by_outcome = db.execute(
        select(AiRequest.kind, AiRequest.status, func.count())
        .where(*in_range)
        .group_by(AiRequest.kind, AiRequest.status)
    ).all()
    by_model = db.execute(
        select(
            AiRequest.provider,
            AiRequest.model,
            AiRequest.prompt_version,
            func.count(),
            func.sum(AiRequest.input_tokens),
            func.sum(AiRequest.output_tokens),
        )
        .where(*in_range, AiRequest.model.is_not(None))
        .group_by(AiRequest.provider, AiRequest.model, AiRequest.prompt_version)
    ).all()
    tools = db.execute(
        select(AiToolCall.tool, AiToolCall.status, func.count())
        .where(AiToolCall.tenant_id == t, AiToolCall.created_at >= since)
        .group_by(AiToolCall.tool, AiToolCall.status)
    ).all()
    used = month_tokens(db, t)
    provider = ai.describe()
    return {
        "provider": {
            "provider": provider["provider"],
            "model": provider["model"],
            "configured": ai.configured(),
            "note": "Provider and model are installation settings; keys are never shown.",
        },
        "settings": _settings_out(s),
        "prompt_versions": prompt_versions(),
        "period_days": days,
        "requests": total,
        "failed": failed,
        "failure_rate": round(100 * failed / total, 1) if total else None,
        "latency_ms": {"p50": round(p50) if p50 is not None else None, "p95": round(p95) if p95 is not None else None},
        "tokens": {"input": int(tokens_in), "output": int(tokens_out)},
        "estimated_cost": _cost(s, int(tokens_in), int(tokens_out)),
        "quota": {
            "monthly_token_quota": s.monthly_token_quota,
            "used_this_month": used,
            "remaining": max(0, s.monthly_token_quota - used) if s.monthly_token_quota else None,
        },
        "by_outcome": [{"kind": k, "status": st, "requests": n} for k, st, n in by_outcome],
        "by_model": [
            {
                "provider": p,
                "model": m,
                "prompt_version": pv,
                "requests": n,
                "input_tokens": int(i or 0),
                "output_tokens": int(o or 0),
                "estimated_cost": _cost(s, int(i or 0), int(o or 0)),
            }
            for p, m, pv, n, i, o in by_model
        ],
        "tool_calls": [{"tool": tool, "status": st, "count": n} for tool, st, n in tools],
    }
