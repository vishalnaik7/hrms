"""Give the restricted application role a login password (run after migrations).

    APP_DB_PASSWORD=... python -m app.scripts.db_roles

Connects with DATABASE_URL (the owner/migration role). Migration 0011 creates ``hrms_app`` without
login; this sets ``LOGIN PASSWORD`` from APP_DB_PASSWORD so the API and workers can connect with
APP_DATABASE_URL. The password is never printed or logged. Re-running it rotates the password.
"""

import os
import sys

from sqlalchemy import create_engine, text

from app.core.config import get_settings

ROLE = "hrms_app"


def set_password(database_url: str, password: str) -> None:
    engine = create_engine(database_url)
    with engine.begin() as conn:
        # Role names cannot be bound parameters; the password is passed as a quoted literal
        # produced by the server (quote_literal), never interpolated by us.
        quoted = conn.execute(text("select quote_literal(:p)"), {"p": password}).scalar_one()
        conn.execute(text(f"ALTER ROLE {ROLE} WITH LOGIN PASSWORD {quoted}"))
    engine.dispose()


def main() -> None:
    password = os.environ.get("APP_DB_PASSWORD", "")
    # Phase 16: Docker / Kubernetes secret file, like the settings' NAME_FILE convention.
    if not password and os.environ.get("APP_DB_PASSWORD_FILE"):
        with open(os.environ["APP_DB_PASSWORD_FILE"], encoding="utf-8") as fh:
            password = fh.read().strip()
    if len(password) < 8:
        sys.exit("APP_DB_PASSWORD must be set (at least 8 characters)")
    if get_settings().production_like and password in ("hrms_app", "hrms_app_dev"):
        sys.exit("APP_DB_PASSWORD must not be the development default in production")
    set_password(get_settings().database_url, password)
    print(f"{ROLE}: login enabled")


if __name__ == "__main__":
    main()
