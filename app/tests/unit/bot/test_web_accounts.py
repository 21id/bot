from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

from app.bot.i18n.core import I18nCore
from app.bot.routers.user.web_account.callback import TestInviteAnswer as InviteAnswer
from app.bot.routers.user.web_account.worker import _notify_next
from app.domain.campus.campus import Campus
from app.domain.user.user import User

from bson import ObjectId
from fakeredis.aioredis import FakeRedis


async def test_tester_invite_uses_student_locale_and_throttles_delivery(
    i18n_core: I18nCore, campus: Campus
) -> None:
    """A second invitation cannot immediately DM the same linked student."""
    subject = ObjectId()
    student = User(
        _id=str(subject),
        login="student",
        is_verified=True,
        campus=campus,
        telegram_id=25,
        language="ru",
    )
    first = {"_id": str(uuid4()), "subject": subject, "name": "Demo App"}
    second = {"_id": str(uuid4()), "subject": subject, "name": "Other App"}
    bot = AsyncMock()
    container = MagicMock(i18n_core=i18n_core)
    container.user_service.get_by_id = AsyncMock(return_value=student)
    container.web_accounts.claim_test_invite = AsyncMock(side_effect=[first, second])
    container.web_accounts.mark_invite_notified = AsyncMock()

    async with FakeRedis(decode_responses=True) as redis:
        container.redis = redis
        await _notify_next(container, bot)
        await _notify_next(container, bot)

    bot.send_message.assert_awaited_once()
    call = bot.send_message.await_args
    assert call.args[0] == student.telegram_id
    assert call.kwargs["text"] == i18n_core.get_context("ru").get(
        "web-test-invite-text", app_name=first["name"]
    )
    accept, decline = call.kwargs["reply_markup"].inline_keyboard[0]
    assert InviteAnswer.unpack(accept.callback_data).decision == "accepted"
    assert InviteAnswer.unpack(decline.callback_data).decision == "declined"
    container.web_accounts.mark_invite_notified.assert_awaited_once_with(first["_id"])
