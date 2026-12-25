from collections.abc import Iterator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings

_settings = get_settings()

engine = create_engine(
    _settings.app_database_url or _settings.database_url,
    pool_size=_settings.db_pool_size,
    max_overflow=_settings.db_max_overflow,
    pool_timeout=_settings.db_pool_timeout,
    pool_pre_ping=True,
    pool_recycle=_settings.db_pool_recycle_seconds or -1,
)


def _install_slow_query_log(threshold_ms: int) -> None:
    """Phase 15: log statements slower than ``threshold_ms`` (statement text only, truncated; never
    the bound parameters, which can hold personal data)."""
    import logging  # noqa: PLC0415
    import time  # noqa: PLC0415

    from sqlalchemy import event  # noqa: PLC0415

    slow_log = logging.getLogger("db.slow")

    @event.listens_for(engine, "before_cursor_execute")
    def _start(conn, cursor, statement, parameters, context, executemany):
        conn.info.setdefault("query_start", []).append(time.perf_counter())

    @event.listens_for(engine, "after_cursor_execute")
    def _end(conn, cursor, statement, parameters, context, executemany):
        started = conn.info.get("query_start")
        if not started:
            return
        elapsed = (time.perf_counter() - started.pop()) * 1000
        if elapsed >= threshold_ms:
            slow_log.warning(
                "slow query", extra={"duration_ms": round(elapsed, 1), "statement": " ".join(statement.split())[:500]}
            )


if _settings.db_slow_query_ms > 0:
    _install_slow_query_log(_settings.db_slow_query_ms)

SessionLocal = sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def get_db() -> Iterator[Session]:
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


# Registers the row-level security hook on every session (see app.db.rls).
from app.db import rls  # noqa: E402, F401
