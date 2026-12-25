import html

from app.bot.i18n.core import I18nContext
from app.bot.routers.user.registration.keyboards import student_deeplink
from app.domain.user.user import User

from aiogram import Bot
from aiogram.types import InlineKeyboardMarkup


async def render_id_post(
    bot: Bot, user: User, i18n: I18nContext
) -> tuple[str, InlineKeyboardMarkup]:
    """Build an ID card for a group.

    The card never links the Telegram account: the profile page applies the
    owner's contact visibility.
    """
    campus = user.campus.short_name if user.campus else "-"
    text = (
        f"🪪 {html.escape(user.nickname)} "
        f"({html.escape(str(user.wave_name))}, {html.escape(campus)})"
    )
    bot_username = (await bot.me()).username
    return text, student_deeplink.get(i18n, user.nickname, bot_username)
