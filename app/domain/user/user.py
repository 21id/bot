from typing import Optional, Annotated
from datetime import datetime, UTC

from app.domain.campus.campus import Campus
from app.domain.utils.omit import BaseModel_, OmitIfNone
from app.domain.utils.object_id import PyObjectId
from app.domain.verification.record import VerificationRecord

from pydantic import AliasChoices, Field, ConfigDict


class User(BaseModel_):
    """User model."""

    model_config = ConfigDict(
        populate_by_name=True,  # Allows filling by alias, while using local name
        arbitrary_types_allowed=True,  # Allows Pydantic to accept ObjectId objects
    )

    # TODO: stop using aliases and move to separate DB model
    id: Annotated[str | PyObjectId, OmitIfNone()] = Field(alias="_id", default=None)

    # School 21 student information
    nickname: str = Field(alias="login")
    # YY_MM_CAMPUS, example: 24_03_SKD
    wave_name: str | None = Field(alias="className", default=None)
    # Core program or intensive (I_'CAMPUS'_'INTENSIVE-ID'_'DDMMYY')
    parallel: str | None = Field(alias="parallelName", default=None)
    campus: Campus

    # Derived from verifications, still stored for queries and compatibility
    is_verified: bool
    verifications: list[VerificationRecord] = Field(default_factory=list)

    # Linked Telegram account (identity is id, not telegram_id)
    telegram_id: int | None = None
    telegram_username: Annotated[str | None, OmitIfNone()] = None
    communities: list[str] = Field(default_factory=list)
    notification_send_paused_until: datetime | None = None
    notification_receive_paused_until: datetime | None = None

    # Optional fields for verified user
    name: Optional[str] = None
    surname: Optional[str] = None
    phone_number: Optional[str] = None
    personal_email: Optional[str] = None

    # Invite one-time-code
    invite_otp: Annotated[str | None, OmitIfNone()] = None
    invite_expires_at: Annotated[datetime | None, OmitIfNone()] = None
    migration_attempts: Annotated[dict | None, OmitIfNone()] = None
    language: Annotated[str | None, OmitIfNone()] = None

    # Platform snapshot, refreshed from School 21
    school_status: Annotated[str | None, OmitIfNone()] = Field(
        default=None, validation_alias=AliasChoices("school_status", "status")
    )
    school_synced_at: Annotated[datetime | None, OmitIfNone()] = None

    # Set when the student blocks the bot, cleared when they unblock it
    bot_blocked_at: Annotated[datetime | None, OmitIfNone()] = None

    # Student search: listed once search_enabled_at has passed
    search_notice_sent_at: Annotated[datetime | None, OmitIfNone()] = None
    search_enabled_at: Annotated[datetime | None, OmitIfNone()] = None

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    verified_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @property
    def is_invited(self) -> bool:
        """Check if user has a pending invite."""
        return bool(self.invite_otp) and not self.is_verified
