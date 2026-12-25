"""AI provider adapter (Phase 10) using the official Anthropic SDK.

Only text generation is used: no tools, no web access, no files are sent to the provider. The
caller decides what data may be sent (authorization and redaction happen before this module).

- Off unless ``AI_PROVIDER=anthropic`` and ``ANTHROPIC_API_KEY`` are set (``configured()``).
- Bounded: ``AI_TIMEOUT_SECONDS``, ``AI_MAX_RETRIES`` (the SDK retries 408/409/429/5xx and
  connection errors with backoff), ``AI_MAX_OUTPUT_TOKENS``.
- Refusals are reported (``stop_reason == "refusal"``), never treated as answers; server-side
  refusal fallbacks are enabled.
- Errors are mapped to ``AiError(code)`` with safe codes; prompts are never logged.

Tests replace ``complete`` with a fake; no test calls the real provider.
"""

import logging
import time
from dataclasses import dataclass

from app.core.config import get_settings

log = logging.getLogger(__name__)


class AiError(Exception):
    """``code``: not_configured, rate_limited, unavailable, timeout, bad_request, auth."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass
class AiResult:
    text: str
    stop_reason: str | None
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int


def configured() -> bool:
    s = get_settings()
    return s.ai_provider == "anthropic" and bool(s.anthropic_api_key)


def describe() -> dict:
    s = get_settings()
    return {"provider": s.ai_provider if configured() else "none", "model": s.ai_model if configured() else None}


def complete(system: str, user: str, *, max_tokens: int | None = None) -> AiResult:
    if not configured():
        raise AiError("not_configured")
    import anthropic

    s = get_settings()
    client = anthropic.Anthropic(
        api_key=s.anthropic_api_key, timeout=s.ai_timeout_seconds, max_retries=s.ai_max_retries
    )
    started = time.monotonic()
    try:
        response = client.beta.messages.create(
            model=s.ai_model,
            max_tokens=max_tokens or s.ai_max_output_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            output_config={"effort": s.ai_effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.RateLimitError:
        raise AiError("rate_limited") from None
    except anthropic.AuthenticationError:
        log.error("AI provider rejected the API key")
        raise AiError("auth") from None
    except anthropic.BadRequestError as exc:
        log.warning("AI provider rejected the request: %s", type(exc).__name__)
        raise AiError("bad_request") from None
    except anthropic.APITimeoutError:
        raise AiError("timeout") from None
    except (anthropic.APIStatusError, anthropic.APIConnectionError):
        raise AiError("unavailable") from None
    text = "".join(block.text for block in response.content if block.type == "text")
    return AiResult(
        text=text,
        stop_reason=response.stop_reason,
        model=response.model,
        input_tokens=response.usage.input_tokens,
        output_tokens=response.usage.output_tokens,
        latency_ms=int((time.monotonic() - started) * 1000),
    )


@dataclass
class ToolUse:
    name: str
    input: dict


def complete_with_tools(system: str, user: str, tools: list[dict]) -> tuple[AiResult, list[ToolUse]]:
    """One model turn that may propose tool calls. Tools are strict JSON-schema definitions; the
    caller validates and authorises every proposed call — nothing runs here."""
    if not configured():
        raise AiError("not_configured")
    import anthropic

    s = get_settings()
    client = anthropic.Anthropic(
        api_key=s.anthropic_api_key, timeout=s.ai_timeout_seconds, max_retries=s.ai_max_retries
    )
    started = time.monotonic()
    try:
        response = client.beta.messages.create(  # type: ignore[call-overload]  # tool dicts are not the SDK's TypedDicts
            model=s.ai_model,
            max_tokens=s.ai_max_output_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
            tools=tools,
            tool_choice={"type": "auto"},
            output_config={"effort": s.ai_effort},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
    except anthropic.RateLimitError:
        raise AiError("rate_limited") from None
    except anthropic.AuthenticationError:
        raise AiError("auth") from None
    except anthropic.BadRequestError:
        raise AiError("bad_request") from None
    except anthropic.APITimeoutError:
        raise AiError("timeout") from None
    except (anthropic.APIStatusError, anthropic.APIConnectionError):
        raise AiError("unavailable") from None
    text = "".join(block.text for block in response.content if block.type == "text")
    uses = [ToolUse(block.name, dict(block.input)) for block in response.content if block.type == "tool_use"]
    result = AiResult(
        text,
        response.stop_reason,
        response.model,
        response.usage.input_tokens,
        response.usage.output_tokens,
        int((time.monotonic() - started) * 1000),
    )
    return result, uses
