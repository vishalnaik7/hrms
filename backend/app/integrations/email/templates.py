"""Plain-text e-mail templates. Links always point at a host the platform controls."""

from app.integrations.email import EmailMessage


def verify_email(*, to: str, name: str, company: str | None, link: str, ttl_hours: int) -> EmailMessage:
    where = f" for {company}" if company else ""
    return EmailMessage(
        to=to,
        kind="verify_email",
        subject="Verify your e-mail address",
        text=(
            f"Hello {name},\n\n"
            f"Please confirm your e-mail address{where} on ConnectHiveCRM by opening this link:\n\n"
            f"{link}\n\n"
            f"The link expires in {ttl_hours} hours and can be used once. "
            "If you did not create this account, you can ignore this message.\n"
        ),
    )


def reset_password(*, to: str, name: str, link: str, ttl_minutes: int) -> EmailMessage:
    return EmailMessage(
        to=to,
        kind="reset_password",
        subject="Reset your password",
        text=(
            f"Hello {name},\n\n"
            "Someone (hopefully you) asked to reset your ConnectHiveCRM password. "
            "Open this link to choose a new one:\n\n"
            f"{link}\n\n"
            f"The link expires in {ttl_minutes} minutes and can be used once. "
            "If you did not ask for this, ignore this message; your password is unchanged.\n"
        ),
    )


def password_changed(*, to: str, name: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        kind="password_changed",
        subject="Your password was changed",
        text=(
            f"Hello {name},\n\n"
            "The password for your ConnectHiveCRM account was just changed and all other sessions "
            "were signed out. If this was not you, reset your password immediately and contact "
            "your administrator.\n"
        ),
    )


def invitation(
    *, to: str, name: str | None, company: str, inviter: str | None, role: str, link: str, ttl_hours: int
) -> EmailMessage:
    who = f"{inviter} has invited you" if inviter else "You have been invited"
    return EmailMessage(
        to=to,
        kind="invitation",
        subject=f"You're invited to join {company} on ConnectHiveCRM",
        text=(
            f"Hello{' ' + name if name else ''},\n\n"
            f"{who} to join {company} on ConnectHiveCRM as {role}.\n\n"
            "Open this link to accept the invitation:\n\n"
            f"{link}\n\n"
            f"The link expires in {ttl_hours} hours and can be used once. "
            "If you were not expecting this invitation, you can ignore this message.\n"
        ),
    )


def preboarding_invitation(
    *, to: str, name: str, company: str, joining_date: str, link: str, ttl_days: int
) -> EmailMessage:
    return EmailMessage(
        to=to,
        kind="preboarding_invitation",
        subject=f"Your pre-joining checklist at {company}",
        text=(
            f"Hello {name},\n\n"
            f"Welcome to {company}! Before your joining date ({joining_date}) please complete a few "
            "steps in the pre-joining portal:\n\n"
            f"{link}\n\n"
            f"The link is personal and expires in {ttl_days} days. Do not forward it. "
            "If you were not expecting this message, you can ignore it.\n"
        ),
    )


def preboarding_reminder(*, to: str, name: str, company: str, link_hint: str) -> EmailMessage:
    # No task details: the portal shows them after opening the personal link.
    return EmailMessage(
        to=to,
        kind="preboarding_reminder",
        subject=f"Reminder: pre-joining steps for {company}",
        text=(f"Hello {name},\n\nSome of your pre-joining steps for {company} are due soon. {link_hint}\n"),
    )
