import html

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.registration.keyboards import student_deeplink
from app.domain.user.user import User

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup


async def render_id_post(
    container: Container,
    bot: Bot,
    user: User,
    i18n: I18nContext,
    *,
    linkable: bool = True,
) -> tuple[str, InlineKeyboardMarkup]:
    """Build an ID card for a group.

    The Telegram account is linked unless its owner hid it from other students.
    """
    name = html.escape(user.nickname)
    telegram_id = None
    if linkable and user.telegram_id:
        sharing = await container.notification_service.sharing(str(user.id))
        if sharing["telegram"]:
            telegram_id = user.telegram_id
    if telegram_id:
        name = f'<a href="tg://user?id={telegram_id}">{name}</a>'
        # A tg:// button is rejected for accounts that restrict forwarding
        try:
            if (await bot.get_chat(telegram_id)).has_private_forwards:
                telegram_id = None
        except TelegramAPIError:
            telegram_id = None
    if user.is_staff:
        details = f"21ID, {i18n.get(f'staff-{user.account_type}')}"
    else:
        campus = user.campus.short_name if user.campus else "-"
        details = f"{user.wave_name or '-'}, {campus}"
    text = f"🪪 {name} ({html.escape(details)})"
    bot_username = (await bot.me()).username
    keyboard = student_deeplink.get(i18n, user.nickname, bot_username, telegram_id)
    return text, keyboard
