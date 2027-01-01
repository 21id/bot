from app.bootstrap import Container
from app.bot.routers.user.menu.callback import Menu
from app.bot.routers.user.menu.router import router
from app.bot.routers.user.menu.keyboard import menu as menu_kb
from app.bot.utilities import reply_edit
from app.bot.i18n.core import I18nContext

from aiogram import F
from aiogram.types import Message, CallbackQuery
from aiogram.filters import Command


@router.message(
    Command(commands=["start", "menu", "main"]), F.chat.type.in_({"private"})
)
@router.callback_query(Menu.filter())
async def menu(
    request: Message | CallbackQuery, container: Container, i18n: I18nContext
) -> None:
    """Show main menu."""
    sender = request.from_user
    if sender is None:
        return

    user = await container.user_service.get_by_telegram_id(sender.id)
    if user is None:
        return

    text = i18n.get("menu-greeting", nickname=user.nickname)
    keyboard = menu_kb.get(i18n, is_admin=sender.id == container.admin_id)

    await reply_edit.answer(request, text=text, reply_markup=keyboard)
