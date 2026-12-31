import re
from typing import Annotated, Literal, Optional

from app.domain.utils.omit import BaseModel_, OmitIfNone
from app.domain.utils.object_id import PyObjectId

from pydantic import Field

# The same rules as web21/communities.py: usernames are public, invites are not
USERNAME_LINK = re.compile(
    r"https://t\.me/(?!(?i:joinchat)$)[A-Za-z][A-Za-z0-9_]{4,31}"
)
INVITE_LINK = re.compile(r"https://t\.me/(?:\+|joinchat/)[A-Za-z0-9_-]{16,64}")


class ModerationSettings(BaseModel_):
    """Optional Telegram message and membership protections."""

    anti_spam: bool = False
    anti_bots: bool = False
    delete_service_messages: bool = False
    captcha: bool = False
    captcha_timeout: int = Field(default=120, ge=30, le=600)
    warn_limit: int = Field(default=3, ge=1, le=20)
    warn_action: Literal["mute", "kick", "ban"] = "mute"


class Chat(BaseModel_):
    """Telegram chat model, for settings of join requests."""

    id: Annotated[PyObjectId | None, OmitIfNone()] = Field(alias="_id", default=None)

    chat_id: int
    community_id: str | None = None
    owner_id: PyObjectId | None = None
    manager_ids: list[PyObjectId] = Field(default_factory=list)
    telegram_manager_ids: list[PyObjectId] = Field(default_factory=list)
    telegram_active: bool = True
    moderation: ModerationSettings = Field(default_factory=ModerationSettings)

    # Base chat info
    title: Optional[str] = None
    description: Optional[str] = None

    # Status for chat join policy
    is_configured: bool = True
    intensive_allowed: bool = False
    core_allowed: bool = True

    # ID topic, where bot will send links to users
    id_topic_id: Optional[int] = None

    # Description, which user receives on join request approval
    desc_on_join: Optional[str] = None

    # Telegram link; for a private community only its members and staff get it
    telegram_link: Optional[str] = None

    # Public communities are listed for everyone
    visibility: Literal["public", "private"] = "private"

    def allows(self, parallel: str | None) -> bool:
        """Check whether the chat admits students from this track."""
        return self.is_configured and (
            self.core_allowed if parallel == "Core program" else self.intensive_allowed
        )
