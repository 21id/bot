from app.bot.i18n.core import I18nContext
from app.bot.routers.user.registration.callback import StartRegistration

from aiogram.utils.keyboard import (
    InlineKeyboardBuilder,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)


def get(i18n: I18nContext, chat_id: int) -> InlineKeyboardMarkup:
    """Creating inline keyboard for join request message."""
    builder = InlineKeyboardBuilder()

    builder.row(
        InlineKeyboardButton(
            text=i18n.get("btn-start-verification"),
            callback_data=StartRegistration(
                approve_join=True, join_chat_id=chat_id
            ).pack(),
        )
    )

    return builder.as_markup()
