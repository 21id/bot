from typing import Literal

from aiogram.filters.callback_data import CallbackData


class ModerationDecision(CallbackData, prefix="mod"):
    """A button under a prompt sent before revisions: it showed revision 0."""

    message_id: str
    decision: Literal["approved", "rejected"]


class RevisionDecision(CallbackData, prefix="modr"):
    """The moderator's answer to the revision of a message they were shown."""

    message_id: str
    decision: Literal["approved", "rejected"]
    revision: int
