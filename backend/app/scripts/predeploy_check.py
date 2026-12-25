"""Phase 16: pre-deployment validation against the *target* database.

    python -m app.scripts.predeploy_check                 # before migrating: report pending revisions
    python -m app.scripts.predeploy_check --require-head  # after migrating: fail unless at head
    python -m app.scripts.predeploy_check --json          # machine-readable result

It connects with DATABASE_URL (the owner role; it only reads catalogue tables and alembic_version)
and checks:

1. **settings**: the environment's settings pass validation. In staging and production this
   includes every production check: real secrets, https, restricted role, scanner, S3.
2. **database**: the database answers.
3. **migrations**: the current revision vs the code's head, with the pending revisions listed.
   An unknown revision (the database is ahead of the code, i.e. a rollback to older code) fails.
4. **app_role**: the role in APP_DATABASE_URL exists and is not a superuser, has no BYPASSRLS and
   owns no table (an owner would skip non-forced policies).
5. **rls**: every table with a ``tenant_id`` column has row-level security enabled.

Exit status 0 = all checks passed (pending migrations are only a warning unless --require-head);
1 = a check failed. Prints no secret: URLs are reduced to host and database names.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import create_engine, text


def _where(url: str) -> str:
    parts = urlsplit(url.replace("postgresql+psycopg", "postgresql"))
    return f"{parts.hostname}:{parts.port or 5432}/{parts.path.lstrip('/')}"


def _role(url: str) -> str | None:
    return urlsplit(url.replace("postgresql+psycopg", "postgresql")).username


def run(require_head: bool = False) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, warning: bool = False) -> None:
        checks.append({"check": name, "ok": ok, "warning": warning, "detail": detail})

    try:
        from app.core.config import get_settings  # noqa: PLC0415

        settings = get_settings()
        add("settings", True, f"environment={settings.environment}, version={settings.app_version}")
    except Exception as exc:  # noqa: BLE001 - reported
        # Only the rule messages: str(ValidationError) echoes the input values, which can hold secrets.
        errors = getattr(exc, "errors", None)
        if callable(errors):
            detail = "; ".join(str(e.get("msg", "")) for e in errors(include_input=False, include_url=False))
        else:
            detail = type(exc).__name__
        add("settings", False, detail[:400])
        return {"ok": False, "checks": checks}

    engine = create_engine(settings.database_url, pool_pre_ping=True)
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
            add("database", True, f"reachable at {_where(settings.database_url)}")

            from alembic.config import Config  # noqa: PLC0415
            from alembic.script import ScriptDirectory  # noqa: PLC0415

            ini = Path(__file__).resolve().parents[2] / "alembic.ini"
            script = ScriptDirectory.from_config(Config(str(ini)))
            heads = set(script.get_heads())
            try:
                current = {r[0] for r in conn.execute(text("SELECT version_num FROM alembic_version"))}
            except Exception:  # noqa: BLE001 - empty database
                conn.rollback()
                current = set()
            known = {rev.revision for rev in script.walk_revisions()}
            unknown = current - known
            if unknown:
                add(
                    "migrations",
                    False,
                    f"database revision {sorted(unknown)} is not in this code (database is newer than the code)",
                )
            elif current == heads:
                add("migrations", True, f"at head {sorted(heads)}")
            else:
                pending = []
                for rev in script.iterate_revisions(tuple(heads), tuple(current) or "base"):
                    if rev is not None and rev.revision not in current:
                        pending.append(rev.revision)
                pending.reverse()
                add(
                    "migrations",
                    not require_head,
                    f"current {sorted(current) or 'empty'}, head {sorted(heads)}, pending {pending}",
                    warning=not require_head,
                )

            role = _role(settings.app_database_url or settings.database_url)
            row = conn.execute(
                text("SELECT rolsuper, rolbypassrls FROM pg_roles WHERE rolname = :r"), {"r": role}
            ).first()
            owned = conn.scalar(
                text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner = :r"),
                {"r": role},
            )
            if row is None:
                # A new database: migration 0011 creates the role, so before migrating this is expected.
                add(
                    "app_role",
                    not require_head,
                    f"role {role!r} does not exist yet (created by the migrations; then run app.scripts.db_roles)",
                    warning=not require_head,
                )
            elif row[0] or row[1] or owned:
                add(
                    "app_role",
                    False,
                    f"role {role!r}: superuser={row[0]}, bypassrls={row[1]}, owns {owned} tables",
                )
            else:
                add("app_role", True, f"role {role!r}: no superuser, no BYPASSRLS, owns no tables")

            missing = [
                r[0]
                for r in conn.execute(
                    text(
                        "SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                        "WHERE n.nspname = 'public' AND c.relkind = 'r' AND NOT c.relrowsecurity "
                        "AND EXISTS (SELECT 1 FROM information_schema.columns col WHERE col.table_schema = 'public' "
                        "AND col.table_name = c.relname AND col.column_name = 'tenant_id') ORDER BY 1"
                    )
                )
            ]
            if current:
                add(
                    "rls",
                    not missing,
                    "every tenant table has row-level security" if not missing else f"no RLS on {missing}",
                )
    except Exception as exc:  # noqa: BLE001 - reported
        add("database", False, f"{type(exc).__name__} connecting to {_where(settings.database_url)}")
    finally:
        engine.dispose()

    return {"ok": all(c["ok"] for c in checks), "checks": checks}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--require-head", action="store_true", help="fail unless the database is at head")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args()
    result = run(require_head=args.require_head)
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for c in result["checks"]:
            mark = "WARN" if c["warning"] else ("PASS" if c["ok"] else "FAIL")
            print(f"[{mark}] {c['check']}: {c['detail']}")
        print("RESULT:", "PASS" if result["ok"] else "FAIL")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
