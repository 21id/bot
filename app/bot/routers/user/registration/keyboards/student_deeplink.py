from app.bot.i18n.core import I18nContext

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

WEB_URL = "https://app.21id.uz"


def button(
    i18n: I18nContext, nickname: str, bot_username: str | None = None
) -> InlineKeyboardButton:
    """Build the profile button.

    Mini App buttons work only in private chats, so elsewhere pass the bot's
    username to get a ``t.me`` link instead.
    """
    text = i18n.get("btn-open-profile")
    if bot_username:
        url = f"https://t.me/{bot_username}?startapp=student_{nickname}"
        return InlineKeyboardButton(text=text, url=url)
    return InlineKeyboardButton(
        text=text, web_app=WebAppInfo(url=f"{WEB_URL}/students/{nickname}")
    )


def get(
    i18n: I18nContext, nickname: str, bot_username: str | None = None
) -> InlineKeyboardMarkup:
    """Creating the keyboard with one 'Open student profile' button."""
    return InlineKeyboardMarkup(
        inline_keyboard=[[button(i18n, nickname, bot_username)]]
    )
