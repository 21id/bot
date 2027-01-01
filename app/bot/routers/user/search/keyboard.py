from app.bot.i18n.core import I18nContext
from app.bot.routers.user.registration.keyboards import student_deeplink
from app.bot.routers.user.search.callback import DelegatedReply, PeerReply

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def notification(
    i18n: I18nContext, sender: str, action_id: str
) -> InlineKeyboardMarkup:
    """Buttons under a message from another student."""

    def reply(key: str, op: str) -> InlineKeyboardButton:
        data = PeerReply(op=op, action_id=action_id).pack()
        return InlineKeyboardButton(text=i18n.get(key), callback_data=data)

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [student_deeplink.button(i18n, sender)],
            [reply("btn-seen", "seen")],
            [reply("btn-share-contact", "share")],
            [reply("btn-report-mass", "report"), reply("btn-block", "block")],
        ]
    )


def delegated(i18n: I18nContext, sender: str, message_id: str) -> InlineKeyboardMarkup:
    """Buttons under a message an app sent in a student's name."""

    def reply(key: str, op: str) -> InlineKeyboardButton:
        data = DelegatedReply(op=op, message_id=message_id).pack()
        return InlineKeyboardButton(text=i18n.get(key), callback_data=data)

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [student_deeplink.button(i18n, sender)],
            [reply("btn-report", "report")],
            [reply("btn-block-app", "app"), reply("btn-block", "user")],
        ]
    )
