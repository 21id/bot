import html

from app.bot.routers.user.registration.keyboards import student_deeplink
from app.domain.user.user import User

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardMarkup


async def render_id_post(bot: Bot, user: User) -> tuple[str, InlineKeyboardMarkup]:
    """Build an ID card using the currently linked Telegram account."""
    nickname = html.escape(user.nickname)
    tg_id = user.telegram_id
    if tg_id:
        nickname = f'<a href="tg://user?id={tg_id}">{nickname}</a>'
    campus = user.campus.short_name if user.campus else "-"
    text = f"{nickname} ({html.escape(str(user.wave_name))}, {html.escape(campus)})"
    direct_link = None
    if tg_id:
        try:
            chat = await bot.get_chat(tg_id)
            if not chat.has_private_forwards:
                direct_link = tg_id
        except TelegramAPIError:
            pass
    keyboard = (
        student_deeplink.get(chat_id=direct_link, nickname=user.nickname)
        if direct_link is not None
        else student_deeplink.get(nickname=user.nickname)
    )
    return text, keyboard
