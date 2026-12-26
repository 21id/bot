from app.bot.i18n.core import I18nContext

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo

WEB_URL = "https://app.21id.uz"


def button(
    i18n: I18nContext, nickname: str, bot_username: str | None = None
) -> InlineKeyboardButton:
    """Build the profile button.

    Mini App buttons work only in private chats, so elsewhere pass the bot's
    username: the link opens the bot, which answers with the student's card.
    """
    text = i18n.get("btn-open-profile")
    if bot_username:
        url = f"https://t.me/{bot_username}?start=student_{nickname}"
        return InlineKeyboardButton(text=text, url=url)
    return InlineKeyboardButton(
        text=text, web_app=WebAppInfo(url=f"{WEB_URL}/students/{nickname}")
    )


def get(
    i18n: I18nContext,
    nickname: str,
    bot_username: str | None = None,
    telegram_id: int | None = None,
) -> InlineKeyboardMarkup:
    """Keyboard with the Telegram account, when linkable, and the 21ID profile."""
    rows = [[button(i18n, nickname, bot_username)]]
    if telegram_id:
        url = f"tg://user?id={telegram_id}"
        text = i18n.get("btn-open-telegram")
        rows.insert(0, [InlineKeyboardButton(text=text, url=url)])
    return InlineKeyboardMarkup(inline_keyboard=rows)
