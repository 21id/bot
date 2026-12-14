from aiogram.filters.callback_data import CallbackData
from pydantic import Field


class AdminMenu(CallbackData, prefix="adm"):
    """Open the private administration menu."""


class AddChat(CallbackData, prefix="adm_add"):
    """Show Telegram's group picker."""


class ChatPage(CallbackData, prefix="adm_chats"):
    """Browse registered groups."""

    page: int = Field(default=0, ge=0, le=214748364)


class SelectChat(CallbackData, prefix="adm_chat"):
    """Select a group to remove."""

    chat_id: int
    page: int = Field(ge=0, le=214748364)


class RemoveChat(CallbackData, prefix="adm_del"):
    """Confirm removal of the selected database record."""

    chat_id: int
    record_id: str = Field(pattern=r"^[0-9a-f]{24}$")


class NotificationPause(CallbackData, prefix="adm_notify_pause"):
    """Show notification moderation controls."""
