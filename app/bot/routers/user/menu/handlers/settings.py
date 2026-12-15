from app.bootstrap import Container
from app.bot.routers.user.menu.router import router
from app.bot.routers.user.menu.callback import Settings
from app.bot.routers.user.menu.keyboard import settings as settings_kb
from app.bot.utilities import reply_edit
from app.bot.i18n.core import I18nContext

from aiogram import F
from aiogram.types import Message, CallbackQuery
from app.domain.user.user import User

from aiogram.filters import Command, CommandObject


@router.message(Command(commands=["settings"]), F.chat.type.in_({"private"}))
@router.callback_query(Settings.filter())
async def settings(request: Message | CallbackQuery, i18n: I18nContext) -> None:
    """Opening settings page."""
    text = i18n.get("settings-text")
    keyboard = settings_kb.get(i18n)
    await reply_edit.answer(request, text=text, reply_markup=keyboard)


@router.message(Command("community_announcements"), F.chat.type == "private")
async def stop_community_announcements(
    message: Message,
    command: CommandObject,
    container: Container,
    i18n: I18nContext,
    db_user: User | None,
) -> None:
    """Let students revoke former-member consent even after leaving a group."""
    if not db_user:
        return
    if command.args != "off":
        await message.reply(i18n.get("community-announcements-private-usage"))
        return
    await container.communities.revoke_announcement_consent(db_user.id)
    await message.reply(i18n.get("community-announcements-private-off"))
