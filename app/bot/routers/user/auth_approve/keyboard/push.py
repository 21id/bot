import random

from app.bot.i18n.core import I18nContext
from app.bot.routers.user.auth_approve.callback import AuthApprove

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder


def get(i18n: I18nContext, attempt_id: str, numbers: list[int]) -> InlineKeyboardMarkup:
    """Creating shuffled number buttons plus "Not me"."""
    builder = InlineKeyboardBuilder()
    shuffled = random.sample(numbers, k=len(numbers))

    builder.row(
        *[
            InlineKeyboardButton(
                text=str(n),
                callback_data=AuthApprove(attempt_id=attempt_id, choice=str(n)).pack(),
            )
            for n in shuffled
        ]
    )
    builder.row(
        InlineKeyboardButton(
            text=i18n.get("btn-auth-not-me"),
            callback_data=AuthApprove(attempt_id=attempt_id, choice="x").pack(),
        )
    )

    return builder.as_markup()
