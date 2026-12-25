import base64
import binascii
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_JWT_SECRET = "dev-only-insecure-secret-change-me-0123456789"
DEV_SECRETS_KEY = "dev-only-secrets-key-change-me-0123456789abcdef"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_name: str = "ConnectHiveCRM HRMS"
    # Phase 16: "staging" runs the production checks too (real secrets, https, restricted DB role,
    # S3, malware scanning), except that the payment simulator and console SMS stay allowed so a
    # staging stack can never take real money or text real phones.
    environment: Literal["development", "test", "staging", "production"] = "development"
    log_level: str = "INFO"
    # Phase 16: release identifier baked into the image (build arg APP_VERSION), shown by
    # /health/live and the metrics endpoint so a deployment can be verified.
    app_version: str = "dev"
    # Interactive API docs (/api/docs, /api/v1/openapi.json). Unset = on outside staging/production.
    api_docs_enabled: bool | None = None
    # Phase 16: bearer token for GET /health/metrics (Prometheus text format). Empty = endpoint off.
    metrics_token: str = ""
    # Phase 16: error tracking (Sentry-compatible DSN). Empty = off. Events carry no request
    # bodies, cookies, headers, user data or local variables (see app/core/error_tracking.py).
    error_tracking_dsn: str = ""
    error_tracking_sample_rate: float = 1.0

    database_url: str = "postgresql+psycopg://hrms:hrms@localhost:5433/hrms"
    # Phase 9: API and workers connect as this restricted role (no superuser, no BYPASSRLS, not
    # the table owner) so row-level security applies. DATABASE_URL stays the owner role used by
    # migrations and maintenance. Unset = DATABASE_URL (allowed outside production only).
    app_database_url: str | None = None
    db_pool_size: int = 10
    db_max_overflow: int = 20
    db_pool_timeout: int = 30
    # Phase 16: recycle pooled connections older than this (seconds) so a load balancer, PgBouncer or
    # a managed database's idle timeout never hands the app a dead connection. 0 = never.
    db_pool_recycle_seconds: int = 1800

    # Optional: when unset, rate limiting and caching fall back to in-process memory.
    redis_url: str | None = "redis://localhost:6379/0"

    jwt_secret: str = DEV_JWT_SECRET
    jwt_algorithm: str = "HS256"
    access_token_ttl_minutes: int = 15
    refresh_token_ttl_days: int = 7
    refresh_cookie_name: str = "hrms_refresh"
    cookie_secure: bool = False

    cors_origins: list[str] = ["http://localhost:5173"]

    login_rate_limit: int = 10
    login_rate_window_seconds: int = 300

    dashboard_cache_seconds: int = 60
    # Unified enterprise dashboard (Phase 11), per company, permission set and filter.
    enterprise_dashboard_cache_seconds: int = 60
    # Outbound integration deliveries (Phase 11): attempts before a delivery is marked failed.
    integration_max_attempts: int = 6
    # Phase 15: consecutive failed deliveries after which a connection is suspended (0 = never).
    integration_circuit_threshold: int = 20
    # Phase 15: per-minute request counts and latency per route (api_metrics).
    api_metrics_enabled: bool = True
    # Phase 15: requests per minute per signed-in user (bearer token) or, without a token, per IP
    # address, across the whole API. 0 turns the general limit off; specific endpoints keep theirs.
    api_rate_limit_per_minute: int = 1200
    # Phase 15: statements slower than this are logged (without parameters). 0 = off.
    db_slow_query_ms: int = 500

    # Tenancy. Tenants live at <slug>.<base domain>; the first base domain is used for new
    # tenants' primary hostname. "localhost" works in development without editing the hosts
    # file, because browsers resolve *.localhost to the loopback address.
    tenant_base_domains: list[str] = ["localhost"]
    # Hostnames that serve the platform-owner console.
    platform_hosts: list[str] = ["admin.localhost"]
    # Extra subdomains companies may not register (in addition to the built-in list).
    reserved_subdomains: list[str] = []
    # Accept verified custom domains from tenant_domains. Off until custom-domain
    # onboarding (DNS verification) is built.
    allow_custom_domains: bool = False
    # Shown to company admins as the CNAME target for their custom domain (e.g. "edge.connecthivecrm.com").
    custom_domain_cname_target: str = ""
    # Public URL scheme and port used in e-mailed links, e.g. "https" and "" in production,
    # "http" and ":5173" for the Vite dev server.
    public_url_scheme: Literal["http", "https"] = "http"
    public_url_port: str = ":5173"

    # Accounts
    require_email_verification: bool = True
    email_verification_ttl_hours: int = 24
    password_reset_ttl_minutes: int = 30
    forgot_password_rate_limit: int = 5
    registration_rate_limit: int = 10
    registration_rate_window_seconds: int = 3600

    # E-mail. "console" logs messages and keeps them in memory (tests, local without
    # Mailpit); "smtp" sends through SMTP_HOST (Mailpit in docker compose).
    email_backend: Literal["console", "smtp"] = "console"
    email_from: str = "ConnectHiveCRM <no-reply@connecthivecrm.local>"
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_starttls: bool = False
    smtp_timeout_seconds: int = 10

    # Billing. BILLING_PROVIDER "mock" is the development simulator (payments flagged as
    # simulated, never revenue); "" disables self-service checkout. No real provider is
    # implemented yet.
    billing_provider: Literal["", "mock", "razorpay"] = "mock"
    # Razorpay (Phase 9): API key id/secret and the webhook secret set in the Razorpay dashboard.
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    razorpay_webhook_secret: str = ""
    # Phase 12: only Razorpay TEST mode is enabled in this build. Live mode needs explicit approval.
    razorpay_mode: Literal["test", "live"] = "test"
    mock_webhook_secret: str = "dev-only-mock-webhook-secret-change-me"
    # Development simulator: outcome of simulated refunds ("succeeded" or "failed").
    mock_refund_outcome: Literal["succeeded", "failed"] = "succeeded"
    # Outcome of simulated off-session renewal charges ("succeeded" or "failed").
    mock_renewal_outcome: Literal["succeeded", "failed"] = "succeeded"
    webhook_tolerance_seconds: int = 300
    # Plan new companies start a trial on.
    default_trial_plan_code: str = "foundation"
    # Days a past-due subscription keeps full access while payment is retried, then days of
    # read-only grace before it expires.
    past_due_days: int = 7
    # Renewal invoices that must be paid through checkout (Razorpay Orders): days before dunning starts.
    renewal_payment_days: int = 3
    grace_period_days: int = 7
    # Tax added to invoices, in basis points (1800 = 18%). 0 until jurisdiction-specific
    # tax rules are configured and reviewed.
    billing_tax_rate_bp: int = 0
    # Seller identity printed on invoices and used to pick tax rules (Phase 9).
    billing_seller_name: str = "ConnectHiveCRM"
    billing_seller_address: str = ""
    billing_seller_country: str = "IN"
    billing_seller_region: str = ""
    billing_seller_tax_id: str = ""
    billing_invoice_due_days: int = 7

    # Largest accepted request body; upload routes have their own limits below.
    max_request_body_bytes: int = 1_048_576

    # File storage. "local" keeps files on disk under STORAGE_LOCAL_ROOT (development and
    # single-node use); "s3" uses an S3-compatible bucket (AWS S3, MinIO) shared by all replicas.
    storage_backend: Literal["local", "s3"] = "local"
    storage_local_root: str = "var/storage"
    storage_s3_bucket: str = ""
    # Internal endpoint (e.g. http://minio:9000); empty = AWS.
    storage_s3_endpoint: str = ""
    # Endpoint browsers can reach for presigned downloads; empty = always stream through the API.
    storage_s3_public_endpoint: str = ""
    storage_s3_region: str = "us-east-1"
    storage_s3_access_key: str = ""
    storage_s3_secret_key: str = ""
    storage_s3_path_style: bool = True
    # While migrating, also read files not yet copied from STORAGE_LOCAL_ROOT (read-only).
    storage_local_fallback: bool = False
    # Lifetime of presigned download URLs.
    storage_signed_url_seconds: int = 120
    logo_max_bytes: int = 512 * 1024

    # Invitations and bulk import.
    invitation_ttl_hours: int = 72
    invitation_resend_cooldown_seconds: int = 60
    invitations_per_tenant_per_hour: int = 200
    import_max_bytes: int = 5 * 1024 * 1024
    import_max_rows: int = 10_000
    import_batch_size: int = 200
    imports_per_tenant_per_hour: int = 10
    # Lock an account (in the database) after this many failed sign-ins within
    # LOGIN_RATE_WINDOW_SECONDS; it unlocks when the window passes or an admin unlocks it.
    account_lock_threshold: int = 10
    account_lock_minutes: int = 30
    # Phase 4: employee photos and documents.
    photo_max_bytes: int = 2 * 1024 * 1024
    document_max_bytes: int = 10 * 1024 * 1024
    # Lifetime of a signed document download link.
    download_link_ttl_seconds: int = 300
    # Malware scanning: "clamav" (clamd over TCP, required in production) or "none" (development
    # and tests only: files are labelled "not scanned", never clean).
    document_scanner: Literal["none", "clamav"] = "none"
    clamav_host: str = "localhost"
    clamav_port: int = 3310
    clamav_timeout_seconds: float = 30.0
    # Attempts before a file whose scan keeps failing is marked scan_failed (it stays blocked).
    scan_max_attempts: int = 6

    # Time, payroll and expenses (Phase 5).
    # Runs with at most this many employees are calculated in the request; larger runs are
    # calculated by the worker in batches.
    payroll_sync_limit: int = 300
    receipt_max_bytes: int = 5 * 1024 * 1024
    # Phase 19: OCR provider for photographed receipts. "none" (no provider contracted): image
    # receipts are stored and typed in by the employee; PDF text is read locally.
    receipt_ocr_provider: str = "none"

    # Strength plan (Phase 7).
    # Key that encrypts integration credentials stored in the database (SSO client secrets,
    # e-signature API keys and webhook secrets). Any random string of 32+ characters.
    secrets_encryption_key: str = DEV_SECRETS_KEY
    # Phase 20: versioned keys (AES-256-GCM). "id:base64-key" pairs, comma-separated, each key 32
    # random bytes (e.g. ``openssl rand -base64 32``); ids are short lowercase names such as
    # "k2026a". SECRETS_ACTIVE_KEY_ID names the key new values are written with; the others stay
    # readable until rotation has moved every value off them and they are retired. Left empty, one
    # key ("k0") is derived from SECRETS_ENCRYPTION_KEY. Values written before Phase 20 (Fernet,
    # key id "legacy") stay readable as long as SECRETS_ENCRYPTION_KEY is unchanged.
    # Both support the NAME_FILE convention (mounted secrets).
    secrets_encryption_keys: str = ""
    secrets_active_key_id: str = ""
    # Where the keys come from. "env": the settings above (from the environment or mounted files).
    # "kms": an external key-management service, which is not connected in this build (startup
    # fails rather than falling back silently).
    secrets_key_provider: Literal["env", "kms"] = "env"
    # SMS adapter for mobile OTP. "none": OTP is unavailable (setup required). "console" keeps
    # messages in memory for development and tests; it never sends or logs the code.
    sms_backend: Literal["none", "console", "twilio"] = "none"
    # Twilio (SMS_BACKEND=twilio): account SID + auth token, and a Messaging Service SID or a sender
    # number. The status callback URL (optional) receives delivery updates.
    twilio_account_sid: str = ""
    twilio_auth_token: str = ""
    twilio_messaging_service_sid: str = ""
    twilio_from_number: str = ""
    twilio_status_callback_url: str = ""
    # Web Push (VAPID). Off unless both keys are set. Generate a key pair once with
    # `python -m app.scripts.vapid_keys`; the subject is a mailto: or https: contact for push services.
    webpush_vapid_public_key: str = ""
    webpush_vapid_private_key: str = ""
    webpush_subject: str = ""
    # Outbound calls to customer-configured URLs (identity providers, workflow webhooks) refuse
    # private and reserved networks. True allows http:// and local addresses (development only, for
    # a local test IdP); refused in production.
    outbound_allow_private_networks: bool = False
    # AI assistant (Phase 10). Off unless a provider and key are configured; each company must also
    # opt in before any of its data is sent to the provider.
    ai_provider: Literal["none", "anthropic"] = "none"
    anthropic_api_key: str = ""
    ai_model: str = "claude-opus-5-5"
    ai_effort: Literal["low", "medium", "high"] = "medium"
    ai_timeout_seconds: float = 30.0
    ai_max_retries: int = 2
    ai_max_output_tokens: int = 2000
    ai_daily_requests_per_user: int = 50
    ai_daily_requests_per_tenant: int = 1000
    ai_retrieval_limit: int = 5
    otp_ttl_seconds: int = 300
    otp_max_attempts: int = 5
    otp_resend_cooldown_seconds: int = 60
    otp_requests_per_phone_per_hour: int = 5
    otp_requests_per_ip_per_hour: int = 30
    # E-signature adapters this installation offers. "simulated" is a development/test
    # stand-in (no legal effect) and is refused in production.
    esignature_providers: list[str] = ["simulated"]
    selfie_max_bytes: int = 3 * 1024 * 1024
    travel_attachment_max_bytes: int = 5 * 1024 * 1024
    # Scheduled/queued report runs are stored as CSV for this many days.
    report_file_retention_days: int = 14
    report_max_rows: int = 200_000
    # Notification e-mails are retried with backoff up to this many attempts.
    email_max_attempts: int = 5
    # OIDC: timeout for calls to the identity provider; login state lifetime.
    sso_http_timeout_seconds: int = 10
    sso_state_ttl_seconds: int = 600

    # Growth plan (Phase 8).
    # Workflows: attempts of a failing run, concurrent runs per company, chain depth, steps.
    workflow_max_attempts: int = 5
    workflow_max_running_per_tenant: int = 5
    workflow_max_depth: int = 3
    workflow_step_timeout_seconds: int = 60
    # Report builder: rows in a preview / synchronous result, and in an export.
    report_builder_preview_rows: int = 200
    # Candidate portal invitations and sessions.
    preboarding_invitation_ttl_days: int = 14
    preboarding_session_minutes: int = 60
    preboarding_upload_max_bytes: int = 10 * 1024 * 1024

    @property
    def production_like(self) -> bool:
        return self.environment in ("staging", "production")

    @property
    def docs_enabled(self) -> bool:
        return (not self.production_like) if self.api_docs_enabled is None else self.api_docs_enabled

    @model_validator(mode="after")
    def _check_encryption_keys(self) -> "Settings":
        # Everywhere, not only in production: a malformed keyring must never start.
        if self.secrets_key_provider == "kms":
            raise ValueError("SECRETS_KEY_PROVIDER=kms: no key-management service is connected in this build; use env")
        keys = parse_encryption_keys(self.secrets_encryption_keys)
        if keys and self.secrets_active_key_id not in keys:
            raise ValueError("SECRETS_ACTIVE_KEY_ID must name one of the keys in SECRETS_ENCRYPTION_KEYS")
        if not keys and self.secrets_active_key_id not in ("", DERIVED_KEY_ID):
            raise ValueError("SECRETS_ACTIVE_KEY_ID is set but SECRETS_ENCRYPTION_KEYS is empty")
        return self

    @model_validator(mode="after")
    def _check_production(self) -> "Settings":
        if self.production_like:
            if self.jwt_secret == DEV_JWT_SECRET or len(self.jwt_secret) < 32:
                raise ValueError("JWT_SECRET must be set to a random value of at least 32 characters")
            if not self.cookie_secure:
                raise ValueError("COOKIE_SECURE must be true in production")
            if self.public_url_scheme != "https":
                raise ValueError("PUBLIC_URL_SCHEME must be https in production")
            if any(d in ("localhost", "") for d in self.tenant_base_domains):
                raise ValueError("TENANT_BASE_DOMAINS must be real domains in production")
            if self.email_backend == "console":
                raise ValueError("EMAIL_BACKEND=console is for development only")
            if self.metrics_token and len(self.metrics_token) < 24:
                raise ValueError("METRICS_TOKEN must be at least 24 random characters")
            if self.billing_provider == "mock" and self.environment == "production":
                raise ValueError("BILLING_PROVIDER=mock simulates payments and is for development only")
            if self.secrets_encryption_key == DEV_SECRETS_KEY or len(self.secrets_encryption_key) < 32:
                raise ValueError("SECRETS_ENCRYPTION_KEY must be set to a random value of at least 32 characters")
            if self.sms_backend == "console" and self.environment == "production":
                raise ValueError("SMS_BACKEND=console is for development only")
            if "simulated" in self.esignature_providers:
                raise ValueError("The simulated e-signature provider is for development only")
            if self.document_scanner == "none":
                raise ValueError("DOCUMENT_SCANNER must be configured (clamav) in production")
            if self.outbound_allow_private_networks:
                raise ValueError("OUTBOUND_ALLOW_PRIVATE_NETWORKS is for development only")
            if self.storage_backend == "local":
                raise ValueError("STORAGE_BACKEND=local is for development and single-node use; use s3 in production")
            if not self.app_database_url or self.app_database_url == self.database_url:
                raise ValueError("APP_DATABASE_URL must use the restricted application role in production")
            # The development passwords from docker-compose.yml / .env.example (hrms, hrms_app_dev).
            if any(
                marker in url
                for url in (self.database_url, self.app_database_url)
                for marker in (":hrms@", ":hrms_app_dev@")
            ):
                raise ValueError("DATABASE_URL / APP_DATABASE_URL use a development password")
            if any(
                o == "*" or "localhost" in o or "127.0.0.1" in o or o.startswith("http://") for o in self.cors_origins
            ):
                raise ValueError("CORS_ORIGINS must list https origins only in production (no localhost or *)")
        if self.billing_provider == "razorpay" and not (
            self.razorpay_key_id and self.razorpay_key_secret and self.razorpay_webhook_secret
        ):
            raise ValueError("RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET and RAZORPAY_WEBHOOK_SECRET are required")
        if self.billing_provider == "razorpay":
            if self.razorpay_mode != "test":
                raise ValueError("RAZORPAY_MODE=live is not enabled: live payments need explicit approval")
            if not self.razorpay_key_id.startswith("rzp_test_"):
                raise ValueError("RAZORPAY_MODE=test needs a test key id (rzp_test_…); live keys are refused")
        if self.sms_backend == "twilio" and not (
            self.twilio_account_sid
            and self.twilio_auth_token
            and (self.twilio_messaging_service_sid or self.twilio_from_number)
        ):
            raise ValueError("SMS_BACKEND=twilio needs TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN and a sender")
        if self.ai_provider == "anthropic" and not self.anthropic_api_key:
            raise ValueError("AI_PROVIDER=anthropic needs ANTHROPIC_API_KEY")
        if bool(self.webpush_vapid_public_key) != bool(self.webpush_vapid_private_key):
            raise ValueError("WEBPUSH_VAPID_PUBLIC_KEY and WEBPUSH_VAPID_PRIVATE_KEY must be set together")
        if self.webpush_vapid_public_key and not self.webpush_subject.startswith(("mailto:", "https://")):
            raise ValueError("WEBPUSH_SUBJECT must be a mailto: or https:// contact when Web Push is enabled")
        if not self.tenant_base_domains:
            raise ValueError("TENANT_BASE_DOMAINS must contain at least one domain")
        return self

    @property
    def primary_base_domain(self) -> str:
        return self.tenant_base_domains[0]

    def public_url(self, hostname: str, path: str) -> str:
        return f"{self.public_url_scheme}://{hostname}{self.public_url_port}{path}"


DERIVED_KEY_ID = "k0"
LEGACY_KEY_ID = "legacy"
_KEY_ID = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")


def parse_encryption_keys(raw: str) -> dict[str, bytes]:
    """``SECRETS_ENCRYPTION_KEYS`` as {key id: 32-byte key}. Errors never include key material."""
    keys: dict[str, bytes] = {}
    for n, part in enumerate(p.strip() for p in (raw or "").split(",")):
        if not part:
            continue
        key_id, sep, material = part.partition(":")
        key_id = key_id.strip()
        if not sep or not _KEY_ID.fullmatch(key_id) or key_id in (LEGACY_KEY_ID, DERIVED_KEY_ID):
            raise ValueError(
                f"SECRETS_ENCRYPTION_KEYS entry {n + 1}: expected id:base64-key with a lowercase id "
                f"(not {LEGACY_KEY_ID!r} or {DERIVED_KEY_ID!r})"
            )
        if key_id in keys:
            raise ValueError(f"SECRETS_ENCRYPTION_KEYS: key id {key_id!r} appears twice")
        text = material.strip().replace("-", "+").replace("_", "/")
        try:
            value = base64.b64decode(text + "=" * (-len(text) % 4), validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"SECRETS_ENCRYPTION_KEYS: key {key_id!r} is not valid base64") from exc
        if len(value) != 32:
            raise ValueError(f"SECRETS_ENCRYPTION_KEYS: key {key_id!r} must be 32 bytes (256 bits)")
        keys[key_id] = value
    return keys


def load_secret_files(environ: "os._Environ[str] | dict[str, str] | None" = None) -> list[str]:
    """Phase 16: Docker / Kubernetes secrets. For every setting NAME, an environment variable
    NAME_FILE pointing to a readable file supplies NAME's value (surrounding whitespace removed), so
    secrets can be mounted from a secret manager instead of sitting in the environment. An explicit
    NAME wins over NAME_FILE. Returns the names that were loaded (never the values)."""
    env = os.environ if environ is None else environ
    loaded: list[str] = []
    fields = {name.upper() for name in Settings.model_fields}
    for key in list(env):
        if not key.endswith("_FILE"):
            continue
        name = key[: -len("_FILE")]
        if name not in fields or env.get(name):
            continue
        path = Path(env[key])
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ValueError(f"{key} points to a file that cannot be read") from exc
        env[name] = value
        loaded.append(name)
    return sorted(loaded)


@lru_cache
def get_settings() -> Settings:
    load_secret_files()
    return Settings()
