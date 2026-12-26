from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.menu.keyboard import menu as menu_kb
from app.bot.routers.user.registration.handlers.verification import approve_pending_join
from app.bot.routers.user.web_account.router import router

from aiogram import Bot, F
from aiogram.filters import CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message


@router.message(
    F.chat.type == "private",
    CommandStart(deep_link=True, magic=F.args.startswith("link_")),
)
async def link_telegram(
    message: Message,
    command: CommandObject,
    container: Container,
    state: FSMContext,
    bot: Bot,
    i18n: I18nContext,
) -> None:
    """Redeem a Telegram link from a student's web profile."""
    if message.from_user is None or command.args is None:
        return

    telegram_id = message.from_user.id
    if not await container.web_accounts.redeem_link(command.args[5:], telegram_id):
        await message.reply(i18n.get("web-link-unavailable"))
        return

    user = await container.user_service.get_by_telegram_id(telegram_id)
    if user:
        await container.user_service.update_telegram_username(
            user, message.from_user.username
        )
        await container.communities.request_id_refresh(user.id)
        if await state.get_value("is_joining_chat"):
            await approve_pending_join(message, bot, state, container, user, i18n)
    await state.clear()
    # Name the profile so a student who opened someone else's link notices
    if user:
        i18n = container.i18n_core.get_context(user.language or i18n.locale)
    await message.reply(
        i18n.get("web-link-confirmed", nickname=user.nickname if user else "?"),
        reply_markup=menu_kb.get(i18n),
    )
