"""Report one message and tell the administrator when a sender gets paused."""

import sentry_sdk

from app.bootstrap import Container
from app.bot.routers.admin.callback import LiftPause
from app.domain.notification.service import REPORT_LIMIT

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


async def report(
    container: Container,
    bot: Bot,
    reporter_id: str,
    sender_id: str,
    action_id: str,
    app_id: str | None = None,
) -> str:
    """Record a report and return the locale key answering the reporter."""
    result = await container.notification_service.report(
        reporter_id, sender_id, action_id, app_id
    )
    if result == "duplicate":
        return "report-duplicate"
    if result == "paused":
        sender = await container.user_service.get_by_id(sender_id)
        admin = await container.user_service.get_by_telegram_id(container.admin_id)
        i18n = container.i18n_core.get_context((admin and admin.language) or "en")
        lift = InlineKeyboardButton(
            text=i18n.get("btn-admin-lift-pause"),
            callback_data=LiftPause(sender_id=sender_id).pack(),
        )
        try:
            await bot.send_message(
                container.admin_id,
                i18n.get(
                    "admin-report-paused",
                    nickname=sender.nickname if sender else sender_id,
                    count=REPORT_LIMIT,
                ),
                reply_markup=InlineKeyboardMarkup(inline_keyboard=[[lift]]),
            )
        except TelegramAPIError as e:
            sentry_sdk.capture_exception(e)
    return "report-sent"
