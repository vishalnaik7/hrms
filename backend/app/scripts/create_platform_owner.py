"""Provision a Platform Owner account (the only way to create one).

    python -m app.scripts.create_platform_owner --email owner@example.com --name "Ada Owner"

The password is read interactively, or from PLATFORM_OWNER_PASSWORD for automation.
If the user already exists (e.g. they are also a company user), the platform role is
added to that account and the password is left unchanged. The account is marked as
verified because an operator with server access created it.
"""

import argparse
import getpass
import os
import sys
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.permissions import RoleCode
from app.core.security import hash_password
from app.db import rls
from app.models import PlatformMembership, User
from app.schemas.auth import normalize_email, validate_password_strength
from app.services import audit_service, role_service


def create_platform_owner(db: Session, *, email: str, full_name: str, password: str | None) -> tuple[User, bool]:
    """Returns (user, created). Idempotent: an existing platform membership is left as is."""
    normalized = normalize_email(email)
    user = db.scalar(select(User).where(User.normalized_email == normalized))
    created = user is None
    if user is None:
        if password is None:
            raise ValueError("a password is required for a new account")
        user = User(
            email=email.strip(),
            normalized_email=normalized,
            password_hash=hash_password(validate_password_strength(password)),
            full_name=full_name,
            email_verified_at=datetime.now(UTC),
        )
        db.add(user)
        db.flush()
    if db.scalar(select(PlatformMembership.id).where(PlatformMembership.user_id == user.id)) is None:
        db.add(PlatformMembership(user_id=user.id, role_id=role_service.system_role_id(db, RoleCode.PLATFORM_OWNER)))
        audit_service.record(
            db,
            action="platform.owner_provisioned",
            resource_type="user",
            resource_id=user.id,
            metadata={"via": "cli"},
        )
    db.commit()
    return user, created


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--email", required=True)
    parser.add_argument("--name", required=True, help="Full name")
    args = parser.parse_args()

    with rls.system_session("create_platform_owner") as db:
        exists = db.scalar(select(User.id).where(User.normalized_email == normalize_email(args.email)))
        password = None
        if not exists:
            password = os.environ.get("PLATFORM_OWNER_PASSWORD") or getpass.getpass("Password: ")
            if not os.environ.get("PLATFORM_OWNER_PASSWORD") and getpass.getpass("Repeat password: ") != password:
                sys.exit("Passwords do not match")
        try:
            user, created = create_platform_owner(db, email=args.email, full_name=args.name, password=password)
        except ValueError as e:
            sys.exit(f"Error: password {e}")
    print(f"{'Created' if created else 'Updated'} platform owner {user.email}")


if __name__ == "__main__":
    main()
