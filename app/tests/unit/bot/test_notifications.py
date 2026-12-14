from datetime import datetime, timedelta, UTC
from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.admin.handlers.notifications import pause_notifications
from app.bot.routers.user.search.callback import SendNotification
from app.bot.routers.user.search.handlers.notify import notify_user
from app.domain.user.user import User

from aiogram.filters import CommandObject
import pytest


@pytest.fixture
def users(campus):
    sender = User(
        _id="507f1f77bcf86cd799439011",
        login="sender",
        campus=campus,
        is_verified=True,
        telegram_id=42,
    )
    recipient = User(
        _id="507f1f77bcf86cd799439012",
        login="student",
        campus=campus,
        is_verified=True,
        telegram_id=43,
    )
    return sender, recipient


@pytest.fixture
def container(users):
    sender, recipient = users
    container = MagicMock()
    container.user_service.get_by_telegram_id = AsyncMock(return_value=sender)
    container.user_service.get_by_nickname = AsyncMock(return_value=recipient)
    container.user_service.pause_notifications = AsyncMock()
    container.notification_service.log_request = AsyncMock(return_value=True)
    container.notification_service.finish = AsyncMock()
    container.redis.set = AsyncMock(return_value=True)
    return container


@pytest.mark.parametrize(
    ("moderation", "outcome"),
    [
        ("sender", "sender_restricted"),
        ("recipient", "recipient_muted"),
        ("expired", "delivered"),
        ("none", "delivered"),
    ],
)
async def test_notification_request_outcomes(
    moderation, outcome, users, container, i18n
):
    sender, recipient = users
    now = datetime.now(UTC)
    if moderation == "sender":
        sender.notification_send_paused_until = now + timedelta(minutes=1)
    elif moderation == "recipient":
        recipient.notification_receive_paused_until = now + timedelta(minutes=1)
    elif moderation == "expired":
        sender.notification_send_paused_until = now - timedelta(minutes=1)

    bot = AsyncMock()
    bot.get_chat.return_value.has_private_forwards = True
    callback = MagicMock(id="request", from_user=MagicMock(id=42))
    callback.answer = AsyncMock()
    await notify_user(
        callback, SendNotification(nickname="student"), container, bot, i18n
    )

    container.notification_service.log_request.assert_awaited_once_with(
        "request", sender.id, "student", recipient.id
    )
    container.notification_service.finish.assert_awaited_once_with("request", outcome)
    if outcome == "delivered":
        bot.send_message.assert_awaited_once()
        assert bot.send_message.await_args.args[0] == recipient.telegram_id
    else:
        bot.send_message.assert_not_awaited()


@pytest.mark.parametrize(
    ("args", "direction"), [("STUDENT 5", "send"), ("student 0 receive", "receive")]
)
async def test_admin_sets_or_clears_pause(args, direction, users, container, i18n):
    message = AsyncMock()
    await pause_notifications(message, CommandObject(args=args), container, i18n)

    container.user_service.get_by_nickname.assert_awaited_once_with("student")
    user_id, chosen_direction, until = (
        container.user_service.pause_notifications.await_args.args
    )
    assert (user_id, chosen_direction) == (users[1].id, direction)
    if direction == "receive":
        assert until is None
    else:
        assert timedelta(minutes=4) < until - datetime.now(UTC) <= timedelta(minutes=5)
