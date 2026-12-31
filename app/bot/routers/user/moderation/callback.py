from typing import Literal

from aiogram.filters.callback_data import CallbackData


class ModerationDecision(CallbackData, prefix="mod"):
    """The moderator's answer to one queued message."""

    message_id: str
    decision: Literal["approved", "rejected"]
