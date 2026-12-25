from typing import Optional, Annotated

from app.domain.user.status import StudentStatus
from app.domain.utils.omit import BaseModel_, OmitIfNone
from app.domain.utils.object_id import PyObjectId

from pydantic import Field


class ModerationSettings(BaseModel_):
    """Optional Telegram message and membership protections."""

    anti_spam: bool = False
    anti_bots: bool = False
    delete_service_messages: bool = False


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

    # Decline join requests of expelled students; off by default
    block_expelled: bool = False

    # ID topic, where bot will send links to users
    id_topic_id: Optional[int] = None

    # Description, which user receives on join request approval
    desc_on_join: Optional[str] = None

    # Join link, which is used in all communities lists
    join_link: Optional[str] = None

    # Boolean value, which when set to True - marks that chat is a public community
    is_public: Optional[bool] = False

    def blocks(self, school_status: str | None) -> bool:
        """Check whether the expelled filter rejects this student."""
        return self.block_expelled and school_status == StudentStatus.EXPELLED.value

    def allows(self, parallel: str | None) -> bool:
        """Check whether the chat admits students from this track."""
        return self.is_configured and (
            self.core_allowed if parallel == "Core program" else self.intensive_allowed
        )
