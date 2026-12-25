from typing import Any


class AppError(Exception):
    status_code = 400
    code = "bad_request"

    def __init__(self, message: str, *, details: Any = None, code: str | None = None):
        super().__init__(message)
        self.message = message
        self.details = details
        if code:
            self.code = code


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"


class AuthenticationError(AppError):
    status_code = 401
    code = "unauthenticated"


class PermissionDeniedError(AppError):
    status_code = 403
    code = "forbidden"


class ConflictError(AppError):
    status_code = 409
    code = "conflict"


class ValidationFailedError(AppError):
    status_code = 422
    code = "validation_failed"


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"

    def __init__(self, message: str, *, retry_after: int):
        super().__init__(message)
        self.retry_after = retry_after


class UnknownTenantError(AppError):
    """The request host is malformed, unknown, or not a host this endpoint serves."""

    status_code = 404
    code = "unknown_tenant"


class TenantInactiveError(AppError):
    status_code = 403
    code = "tenant_inactive"


class EmailNotVerifiedError(AppError):
    status_code = 403
    code = "email_not_verified"


class PayloadTooLargeError(AppError):
    status_code = 413
    code = "payload_too_large"


class EntitlementDeniedError(AppError):
    """The company's subscription does not allow this (see details.reason for the code)."""

    status_code = 403
    code = "entitlement_denied"


class AccountLockedError(AppError):
    """Too many failed sign-ins. Only reported when the correct password was given."""

    status_code = 423
    code = "account_locked"


class StepUpRequiredError(AppError):
    """Phase 20: a sensitive platform action needs a recent second factor. The console asks for a
    fresh code (``POST /platform/me/mfa/step-up``) and repeats the request."""

    status_code = 403
    code = "mfa_step_up_required"
