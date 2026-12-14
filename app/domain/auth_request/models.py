from enum import StrEnum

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


class AuthRequest(BaseModel):
    """Message from stream 21id:auth:requests (contract v1)."""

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
