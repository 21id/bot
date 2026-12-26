from typing import Literal

from aiogram.filters.callback_data import CallbackData


class SendNotification(CallbackData, prefix="send_notification"):
    """Buttons on messages sent before profiles; they must keep working."""

    nickname: str


class AskStudent(CallbackData, prefix="peer"):
    """Notify a found student or ask for their contact."""

    kind: Literal["notify", "request_contact"]
    nickname: str


class PeerReply(CallbackData, prefix="pa"):
    """The recipient's answer to another student's notification."""

    op: Literal["seen", "share", "report", "block"]
    action_id: str


class DelegatedReply(CallbackData, prefix="dm"):
    """The recipient's answer to a message an app sent for a student."""

    op: Literal["report", "app", "user"]
    message_id: str
