from app.bootstrap import Container
from app.bot.routers.user.menu.router import router
from app.bot.routers.user.menu.callback import (
    SetAppNotices,
    SetSharing,
    Settings,
    ToggleAppNotices,
    ToggleSharing,
)
from app.bot.routers.user.menu.keyboard import settings as settings_kb
from app.bot.utilities import reply_edit
from app.bot.i18n.core import I18nContext

from aiogram import F
from aiogram.types import Message, CallbackQuery
from app.domain.user.user import User

from aiogram.filters import Command, CommandObject


async def show(
    request: Message | CallbackQuery,
    container: Container,
    user_id: str,
    i18n: I18nContext,
) -> None:
    """Render the settings page from the values the web app shares."""
    service = container.notification_service
    keyboard = settings_kb.get(
        i18n, await service.sharing(user_id), await service.app_notices(user_id)
    )
    await reply_edit.answer(
        request, text=i18n.get("settings-text"), reply_markup=keyboard
    )


@router.message(Command(commands=["settings"]), F.chat.type.in_({"private"}))
@router.callback_query(Settings.filter())
async def settings(
    request: Message | CallbackQuery,
    container: Container,
    i18n: I18nContext,
    db_user: User,
) -> None:
    """Opening settings page."""
    await show(request, container, str(db_user.id), i18n)


@router.callback_query(SetSharing.filter())
async def set_sharing(
    callback: CallbackQuery,
    callback_data: SetSharing,
    container: Container,
    i18n: I18nContext,
    db_user: User,
) -> None:
    """Change who sees one contact kind."""
    await container.notification_service.set_sharing(
        str(db_user.id), callback_data.kind, callback_data.shared
    )
    await callback.answer()
    await show(callback, container, str(db_user.id), i18n)


@router.callback_query(SetAppNotices.filter())
async def set_app_notices(
    callback: CallbackQuery,
    callback_data: SetAppNotices,
    container: Container,
    i18n: I18nContext,
    db_user: User,
) -> None:
    """Turn notices from apps on or off."""
    await container.notification_service.set_app_notices(
        str(db_user.id), callback_data.enabled
    )
    await callback.answer()
    await show(callback, container, str(db_user.id), i18n)


@router.callback_query(ToggleSharing.filter())
@router.callback_query(ToggleAppNotices.filter())
async def refresh_settings(
    callback: CallbackQuery,
    container: Container,
    i18n: I18nContext,
    db_user: User,
) -> None:
    """Redraw an outdated settings message without changing anything."""
    await callback.answer()
    await show(callback, container, str(db_user.id), i18n)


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
