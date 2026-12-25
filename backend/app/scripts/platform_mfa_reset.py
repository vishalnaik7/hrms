"""Break-glass reset of a platform administrator's two-step verification (Phase 20).

    python -m app.scripts.platform_mfa_reset --email owner@example.com --operator "A. Operator" \
        --reason "Lost phone and recovery codes; identity confirmed by video call"

For emergencies only: when the administrator has lost both the authenticator and the recovery codes
and no other platform administrator can reset it in the console. It needs shell access to the
server (or the deployment's job runner), which is already the highest level of access.

Effect: the administrator's second factor and recovery codes are removed and every platform session
of theirs ends. At the next sign-in they must enrol a new authenticator; there is no password-only
access. The reset is written to the audit log (``platform.mfa_reset`` with ``by: break_glass``, the
operator and the reason); audit rows cannot be changed or deleted by the application.
"""

import argparse
import sys

from app.core.errors import AppError
from app.db import rls
from app.services import platform_mfa_service


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--email", required=True, help="The platform administrator's e-mail")
    parser.add_argument("--operator", required=True, help="Who is running this (recorded in the audit log)")
    parser.add_argument("--reason", required=True, help="Why (at least 10 characters; recorded in the audit log)")
    args = parser.parse_args()

    with rls.system_session("platform_mfa_reset") as db:
        try:
            platform_mfa_service.break_glass_reset(db, email=args.email, reason=args.reason, operator=args.operator)
        except AppError as e:
            sys.exit(f"Error: {e}")
    print(f"Two-step verification reset for {args.email}. They must enrol again at their next sign-in.")


if __name__ == "__main__":
    main()
