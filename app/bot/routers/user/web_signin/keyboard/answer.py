from app.bot.i18n.core import I18nContext
from app.bot.routers.user.web_signin.callback import (
    WebSignInAnswer,
    WebSignInDeny,
)

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def get(i18n: I18nContext, key: str, choices: list[int]) -> InlineKeyboardMarkup:
    """Three numbers, one of which the sign-in page shows, and a way out."""
    numbers = [
        InlineKeyboardButton(
            text=str(number),
            callback_data=WebSignInAnswer(key=key, pick=number).pack(),
        )
        for number in choices
    ]
    cancel = InlineKeyboardButton(
        text=i18n.get("btn-web-signin-cancel"),
        callback_data=WebSignInAnswer(key=key, pick=0).pack(),
    )
    return InlineKeyboardMarkup(inline_keyboard=[numbers, [cancel]])


def deny(i18n: I18nContext, key: str) -> InlineKeyboardMarkup:
    """Stays under the confirmation, to end what it allowed."""
    button = InlineKeyboardButton(
        text=i18n.get("btn-web-signin-not-me"),
        callback_data=WebSignInDeny(key=key).pack(),
    )
    return InlineKeyboardMarkup(inline_keyboard=[[button]])


def deny_sure(i18n: I18nContext, key: str) -> InlineKeyboardMarkup:
    """The one confirmation, because it signs the student out everywhere."""
    buttons = [
        [
            InlineKeyboardButton(
                text=i18n.get(text),
                callback_data=WebSignInDeny(key=key, sure=sure).pack(),
            )
        ]
        for text, sure in (
            ("btn-web-signin-not-me-sure", 1),
            ("btn-web-signin-keep", 2),
        )
    ]
    return InlineKeyboardMarkup(inline_keyboard=buttons)
