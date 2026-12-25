from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class SsoConfigWrite(BaseModel):
    protocol: Literal["oidc", "saml"] = "oidc"
    display_name: str = Field(min_length=2, max_length=80)
    # OIDC: the issuer URL. SAML: the IdP entity ID (may be a URN or an http(s) identifier).
    issuer: str = Field(min_length=3, max_length=300)
    client_id: str | None = Field(default=None, max_length=300)
    # Omit to keep the stored secret; never returned.
    client_secret: str | None = Field(default=None, min_length=1, max_length=500)
    scopes: str = Field(default="openid email profile", max_length=200)
    link_by_verified_email: bool = False
    # SAML (Phase 9): the IdP's sign-in URL (HTTP-Redirect binding) and signing certificate (PEM).
    saml_sso_url: str | None = Field(default=None, max_length=500)
    saml_certificate: str | None = Field(default=None, max_length=10000)

    @model_validator(mode="after")
    def _by_protocol(self) -> "SsoConfigWrite":
        if self.protocol == "oidc" and not (self.client_id or "").strip():
            raise ValueError("client_id is required for OpenID Connect")
        if self.protocol == "oidc" and "openid" not in self.scopes.split():
            raise ValueError("Scopes must include openid")
        if self.protocol == "saml" and not (self.saml_sso_url and self.saml_certificate):
            raise ValueError("saml_sso_url and saml_certificate are required for SAML")
        return self

    @field_validator("issuer")
    @classmethod
    def _issuer(cls, v: str) -> str:
        return v.strip().rstrip("/")

    @field_validator("scopes")
    @classmethod
    def _scopes(cls, v: str) -> str:
        parts = v.split()
        if parts and "openid" not in parts:
            raise ValueError("Scopes must include openid")
        return " ".join(dict.fromkeys(parts))


class SsoConfigOut(BaseModel):
    configured: bool
    feature_available: bool
    protocol: str = "oidc"
    display_name: str | None = None
    issuer: str | None = None
    client_id: str | None = None
    client_secret_hint: str | None = None
    scopes: str | None = None
    link_by_verified_email: bool = False
    status: str = "unconfigured"
    redirect_uri: str
    last_test_at: datetime | None = None
    last_test_message: str | None = None
    linked_users: int = 0
    # SAML: what the IdP administrator needs (our entity ID / ACS / metadata) and the stored
    # certificate's fingerprint and expiry.
    saml_sso_url: str | None = None
    saml_sp_entity_id: str
    saml_acs_url: str
    saml_certificate_sha256: str | None = None
    saml_certificate_expires_at: datetime | None = None


class SsoStatusIn(BaseModel):
    status: Literal["active", "disabled"]


class SsoStartIn(BaseModel):
    mode: Literal["login", "test", "link"] = "login"


class SsoStartOut(BaseModel):
    authorization_url: str


class LoginMethods(BaseModel):
    password: bool = True
    sso: bool = False
    sso_name: str | None = None
    otp: bool = False


class OtpSettingsOut(BaseModel):
    otp_login_enabled: bool
    feature_available: bool
    sms_configured: bool
    verified_users: int


class OtpSettingsIn(BaseModel):
    otp_login_enabled: bool


class PhoneIn(BaseModel):
    phone: str = Field(min_length=6, max_length=24)


class OtpChallengeOut(BaseModel):
    challenge_id: str
    expires_in: int
    resend_after: int
    message: str


class OtpVerifyIn(BaseModel):
    challenge_id: str = Field(max_length=64)
    code: str = Field(pattern=r"^\d{6}$")


class PhoneStatus(BaseModel):
    phone: str | None
    verified: bool
    otp_available: bool
