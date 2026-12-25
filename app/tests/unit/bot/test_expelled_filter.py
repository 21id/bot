from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.user.approve_join.handlers.join_request import join_request
from app.domain.campus.campus import Campus
from app.domain.chat.chat import Chat
from app.domain.user.user import User

from bson import ObjectId

import pytest


@pytest.mark.parametrize(
    ("block", "status", "decision"),
    [
        (False, "EXPELLED", "ApproveChatJoinRequest"),
        (True, "EXPELLED", "DeclineChatJoinRequest"),
        (True, "ACTIVE", "ApproveChatJoinRequest"),
    ],
)
async def test_expelled_students_are_declined_only_when_enabled(
    campus: Campus, block: bool, status: str, decision: str
) -> None:
    user = User(
        _id=str(ObjectId()),
        login="student",
        campus=campus,
        parallel="Core program",
        is_verified=True,
        telegram_id=42,
        school_status=status,
    )
    container = MagicMock()
    container.chat_service.get_by_telegram_id = AsyncMock(
        return_value=Chat(chat_id=-1, community_id="c", block_expelled=block)
    )
    container.user_service.get_by_telegram_id = AsyncMock(return_value=user)
    container.student_sync.refresh = AsyncMock(return_value=user)
    container.redis.set = AsyncMock(return_value=True)
    collection = AsyncMock()
    collection.find_one.return_value = None
    container.mongo.db.__getitem__.return_value = collection
    request = MagicMock()
    request.from_user.id = 42
    request.chat.id = -1
    request.invite_link = None
    bot = AsyncMock()
    i18n = MagicMock(get=lambda key, **kw: key)

    await join_request(request, bot, container, i18n)

    assert type(bot.await_args.args[0]).__name__ == decision
    if decision == "DeclineChatJoinRequest":
        bot.send_message.assert_awaited_once_with(42, text="join-expelled-denied")
    bot.ban_chat_member.assert_not_awaited()
