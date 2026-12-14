import re
from datetime import datetime, UTC

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.registration.keyboards import (
    student_deeplink as student_deeplink_kb,
)
from app.bot.routers.user.search.callback import SendNotification
from app.bot.routers.user.search.router import router
from app.domain.notification.service import NotificationOutcome
from app.domain.user.user import User

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery


@router.callback_query(SendNotification.filter())
async def notify_user(
    callback: CallbackQuery,
    callback_data: SendNotification,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
) -> None:
    """Record and send a verified student's notification request."""
    sender = await container.user_service.get_by_telegram_id(callback.from_user.id)
    if not sender or not sender.is_verified:
        await callback.answer(i18n.get("notify-not-registered"), show_alert=True)
        return

    nickname = callback_data.nickname.lower()
    if not re.fullmatch(r"[a-z]{1,8}", nickname):
        await callback.answer(i18n.get("notify-target-not-found"), show_alert=True)
        return

    recipient = await container.user_service.get_by_nickname(nickname)
    if not await container.notification_service.log_request(
        callback.id, sender.id, nickname, recipient.id if recipient else None
    ):
        await callback.answer()
        return

    outcome, text = await _process_notification(
        callback, container, bot, i18n, sender, recipient
    )
    await container.notification_service.finish(callback.id, outcome)
    await callback.answer(text, show_alert=True)


async def _process_notification(  # noqa: C901
    callback: CallbackQuery,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
    sender: User,
    recipient: User | None,
) -> tuple[NotificationOutcome, str]:
    if not recipient or not recipient.is_verified:
        return "target_unavailable", i18n.get("notify-target-not-found")
    if not recipient.telegram_id:
        return "target_unavailable", i18n.get("notify-no-telegram")
    if recipient.id == sender.id:
        return "self", i18n.get("notify-self", nickname=recipient.nickname)

    now = datetime.now(UTC)
    if (
        sender.notification_send_paused_until
        and sender.notification_send_paused_until > now
    ):
        return "sender_restricted", i18n.get("notify-sending-paused")
    if (
        recipient.notification_receive_paused_until
        and recipient.notification_receive_paused_until > now
    ):
        return "recipient_muted", i18n.get("notify-receiving-paused")

    rl_key = f"rl:notify:{sender.id}:{recipient.id}"
    if not await container.redis.set(rl_key, 1, nx=True, ex=300):
        seconds = max(1, await container.redis.ttl(rl_key))
        return "rate_limited", i18n.get("rate-limited", seconds=seconds)

    try:
        chat_info = await bot.get_chat(callback.from_user.id)
        if chat_info.has_private_forwards:
            keyboard = student_deeplink_kb.get(nickname=sender.nickname)
        else:
            keyboard = student_deeplink_kb.get(chat_id=callback.from_user.id)

        notify_text = i18n.get(
            "notify-message",
            nickname=recipient.nickname,
            sender=sender.nickname,
            wave=sender.wave_name,
            campus=sender.campus.short_name if sender.campus else "-",
        )
        await bot.send_message(
            recipient.telegram_id, notify_text, reply_markup=keyboard
        )
    except TelegramAPIError:
        return "delivery_failed", i18n.get(
            "notify-blocked", nickname=recipient.nickname
        )

    return "delivered", i18n.get("notify-success", nickname=recipient.nickname)
