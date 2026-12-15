from app.bot.i18n.core import I18nContext
from app.bot.routers.user.web_account.callback import TestInviteAnswer

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def get(i18n: I18nContext, invite_id: str) -> InlineKeyboardMarkup:
    """Build the tester invitation's accept and decline buttons."""
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text=i18n.get("btn-web-test-invite-accept"),
                    callback_data=TestInviteAnswer(
                        invite_id=invite_id, decision="accepted"
                    ).pack(),
                ),
                InlineKeyboardButton(
                    text=i18n.get("btn-web-test-invite-decline"),
                    callback_data=TestInviteAnswer(
                        invite_id=invite_id, decision="declined"
                    ).pack(),
                ),
            ]
        ]
    )
