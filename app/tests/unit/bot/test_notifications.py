from datetime import datetime, timedelta, UTC
from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.admin.handlers.notifications import pause_notifications
from app.domain.user.user import User

from aiogram.filters import CommandObject
import pytest


@pytest.mark.parametrize(
    ("args", "direction"), [("STUDENT 5", "send"), ("student 0 receive", "receive")]
)
async def test_admin_sets_or_clears_pause(args, direction, campus, i18n):
    student = User(
        _id="507f1f77bcf86cd799439012",
        login="student",
        campus=campus,
        is_verified=True,
    )
    container = MagicMock()
    container.user_service.get_by_nickname = AsyncMock(return_value=student)
    container.user_service.pause_notifications = AsyncMock()
    message = AsyncMock()

    await pause_notifications(message, CommandObject(args=args), container, i18n)

    container.user_service.get_by_nickname.assert_awaited_once_with("student")
    user_id, chosen_direction, until = (
        container.user_service.pause_notifications.await_args.args
    )
    assert (user_id, chosen_direction) == (student.id, direction)
    if direction == "receive":
        assert until is None
    else:
        assert timedelta(minutes=4) < until - datetime.now(UTC) <= timedelta(minutes=5)
