from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, Field


class AuthRequestType(StrEnum):
    """Kinds of requests coming from auth-api."""

    PUSH_APPROVE = "push_approve"
    OTP = "otp"


class AuthOutcome(StrEnum):
    """Results reported back to auth-api."""

    CHOSEN = "chosen"
    NOT_ME = "not_me"
    DELIVERED = "delivered"
    DELIVERY_FAILED = "delivery_failed"


class AppInfo(BaseModel):
    """App asking the student to sign in."""

    name: str
    domain: str
    reviewed: bool


class ScopeInfo(BaseModel):
    """Requested permission, titled in the student's language."""

    id: str
    title: str
    sensitive: bool


class AuthRequest(BaseModel):
    """Message from stream 21id:auth:requests (contract v1, or v2 pushes)."""

    v: int
    type: AuthRequestType
    attempt_id: str = Field(pattern=r"^[0-9a-f]{32}$")
    user_id: str
    telegram_id: int | None = None
    login: str
    client_name: str
    client_domain: str
    numbers: list[int] = Field(default_factory=list)
    channel: str | None = None
    code: str | None = None
    device_hint: str = ""
    locale: str = ""
    expires_at: int
    # v2 push_approve only
    ip: str = ""
    city: str | None = None
    country: str | None = None
    device: str = ""
    app: AppInfo | None = None
    scopes: list[ScopeInfo] = Field(default_factory=list)
    # "chat": allow or decline here; "page": only on the web page
    consent_mode: Literal["none", "chat", "page"] = "none"
    # Set when the student approves an action of their own in the portal or CLI.
    action: str = Field(default="", pattern=r"^[a-z_]*$")
