from typing import Literal

from aiogram.filters.callback_data import CallbackData


class TestInviteAnswer(CallbackData, prefix="wti"):
    """An answer to a student app testing invitation."""

    invite_id: str
    decision: Literal["accepted", "declined"]
