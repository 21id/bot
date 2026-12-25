import re
from datetime import datetime, timedelta, UTC

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.admin.callback import LiftPause, NotificationPause
from app.bot.routers.admin.router import router
from app.domain.notification.service import NotificationDirection

from aiogram.filters import Command, CommandObject
from aiogram.types import CallbackQuery, Message


@router.callback_query(NotificationPause.filter())
async def show_notification_pause(callback: CallbackQuery, i18n: I18nContext) -> None:
    """Show the private notification moderation command."""
    await callback.answer()
    if isinstance(callback.message, Message):
        await callback.message.answer(i18n.get("admin-notification-pause-usage"))


@router.callback_query(LiftPause.filter())
async def lift_report_pause(
    callback: CallbackQuery,
    callback_data: LiftPause,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Let a reported sender notify again."""
    await container.notification_service.resolve(
        callback_data.sender_id, str(callback.from_user.id)
    )
    await callback.answer(i18n.get("admin-pause-lifted"), show_alert=True)


@router.message(Command("notification_pause"))
async def pause_notifications(
    message: Message, command: CommandObject, container: Container, i18n: I18nContext
) -> None:
    """Pause a student from sending or receiving notifications by nickname."""
    arguments = re.fullmatch(
        r"([A-Za-z]{1,8})\s+([0-9]+)(?:\s+(send|receive))?",
        (command.args or "").strip(),
    )
    if arguments is None:
        await message.answer(i18n.get("admin-notification-pause-usage"))
        return

    nickname = arguments[1].lower()
    direction: NotificationDirection = (
        "receive" if arguments[3] == "receive" else "send"
    )
    try:
        minutes = int(arguments[2])
        until = datetime.now(UTC) + timedelta(minutes=minutes) if minutes else None
    except ValueError, OverflowError:
        await message.answer(i18n.get("admin-notification-pause-usage"))
        return

    user = await container.user_service.get_by_nickname(nickname)
    if not user or not user.is_verified:
        await message.answer(i18n.get("peer-result-not-found"))
        return

    await container.user_service.pause_notifications(user.id, direction, until)
    if not minutes and direction == "send" and message.from_user:
        await container.notification_service.resolve(
            str(user.id), str(message.from_user.id)
        )
    text = i18n.get(
        (
            "admin-notification-pause-set"
            if minutes
            else "admin-notification-pause-cleared"
        ),
        nickname=nickname,
        direction=i18n.get(f"admin-notification-{direction}"),
        minutes=minutes,
    )
    await message.answer(text)
