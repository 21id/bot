import re
from typing import Optional, Annotated, Literal, Self
from datetime import datetime, UTC

from app.domain.campus.campus import Campus
from app.domain.utils.omit import BaseModel_, OmitIfNone
from app.domain.utils.object_id import PyObjectId
from app.domain.verification.record import VerificationRecord

from pydantic import Field, ConfigDict, model_validator

# School 21 logins are letters only, so a staff handle never equals one
STAFF_HANDLE = re.compile(r"(?:adm|sup)_", re.IGNORECASE)


def is_staff_handle(nickname: str) -> bool:
    """Check if a nickname is a 21ID staff handle, which has no School 21 mailbox."""
    return STAFF_HANDLE.match(nickname) is not None


class User(BaseModel_):
    """User model."""

    model_config = ConfigDict(
        populate_by_name=True,  # Allows filling by alias, while using local name
        arbitrary_types_allowed=True,  # Allows Pydantic to accept ObjectId objects
    )

    # TODO: stop using aliases and move to separate DB model
    id: Annotated[str | PyObjectId, OmitIfNone()] = Field(alias="_id", default=None)

    # Set for staff without a School 21 login, absent for students. Grants no rights
    account_type: Annotated[Literal["adm", "sup"] | None, OmitIfNone()] = None

    # School 21 student information
    nickname: str = Field(alias="login")
    # YY_MM_CAMPUS, example: 24_03_SKD
    wave_name: str | None = Field(alias="className", default=None)
    # Core program or intensive (I_'CAMPUS'_'INTENSIVE-ID'_'DDMMYY')
    parallel: str | None = Field(alias="parallelName", default=None)
    # Only staff have none
    campus: Campus | None = None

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
    school_synced_at: Annotated[datetime | None, OmitIfNone()] = None

    # Set when the student blocks the bot, cleared when they unblock it
    bot_blocked_at: Annotated[datetime | None, OmitIfNone()] = None

    created_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    verified_at: datetime = Field(default_factory=lambda: datetime.now(UTC))

    @model_validator(mode="after")
    def _student_has_campus(self) -> Self:
        """Keep the campus required for students."""
        if self.campus is None and not self.is_staff:
            raise ValueError("a student must have a campus")
        return self

    @property
    def is_staff(self) -> bool:
        """Check if this is a staff account, unknown to School 21."""
        return self.account_type is not None

    @property
    def is_invited(self) -> bool:
        """Check if user has a pending invite."""
        return bool(self.invite_otp) and not self.is_verified

    @property
    def invite_expired(self) -> bool:
        """Check if the pending invite can no longer be used."""
        return bool(
            self.is_invited
            and self.invite_expires_at
            and self.invite_expires_at < datetime.now(UTC)
        )
