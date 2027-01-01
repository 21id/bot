from datetime import UTC, datetime
from typing import AsyncIterator, Any
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.bot.routers.chat.community.router import attach_group
from app.bot.routers.chat.community.worker import JobRejected, _announce, _refresh
from app.domain.chat.chat import Chat
from app.domain.user.user import User

from aiogram.enums import ChatMemberStatus
from aiogram.filters import CommandObject
from bson import ObjectId


def _student(subject: ObjectId, telegram_id: int | None = 42) -> User:
    return User.model_validate(
        {
            "_id": subject,
            "login": "student",
            "campus": {"id": "1", "short_name": "TAS", "full_name": "Tashkent"},
            "is_verified": True,
            "telegram_id": telegram_id,
        }
    )


async def test_attachment_requires_live_group_owner() -> None:
    """A verified Telegram administrator cannot consume a group-owner token."""
    person = _student(ObjectId())
    message = MagicMock()
    message.answer = AsyncMock()
    message.from_user.id = person.telegram_id
    message.sender_chat = None
    bot = AsyncMock()
    bot.get_chat_member.return_value.status = ChatMemberStatus.ADMINISTRATOR
    container = MagicMock()
    container.communities.attach = AsyncMock(return_value=True)
    i18n = MagicMock(get=lambda key: key)
    await attach_group(
        message, CommandObject(args="c_" + "x" * 32), bot, container, i18n, person
    )
    container.communities.attach.assert_not_awaited()
    message.answer.assert_awaited_once_with("community-attach-failed")


async def _rows(*subjects: ObjectId) -> AsyncIterator[dict[str, Any]]:
    for subject in subjects:
        yield {"user_id": subject}


async def test_announcement_checks_confirmed_recipient_count() -> None:
    """Queue processing refuses a changed set before any recipient is contacted."""
    subject = ObjectId()
    container = MagicMock()
    container.chat_service.get_by_community_id = AsyncMock(
        return_value=Chat(chat_id=-123, community_id="community")
    )
    container.communities.audience.return_value = _rows(subject)
    container.user_service.get_by_id = AsyncMock(return_value=_student(subject))
    bot = AsyncMock()
    with pytest.raises(JobRejected, match="audience_changed"):
        await _announce(
            container,
            bot,
            {
                "_id": ObjectId(),
                "community_id": "community",
                "actor_is_admin": True,
                "audience": "former",
                "text": "Announcement",
                "confirmed_count": 0,
            },
        )
    container.communities.audience.assert_called_once_with("community", True)
    bot.send_message.assert_not_awaited()


async def test_former_member_opt_out_is_rechecked_before_delivery() -> None:
    """An opt-out after confirmation prevents a former member from receiving the DM."""
    subject = ObjectId()
    container = MagicMock()
    container.chat_service.get_by_community_id = AsyncMock(
        return_value=Chat(chat_id=-123, community_id="community")
    )
    container.communities.audience.return_value = _rows(subject)
    container.communities.renew = AsyncMock(return_value=True)
    container.communities.eligible_recipient = AsyncMock(return_value=False)
    container.communities.announcement_counts = AsyncMock(return_value=(0, 0))
    container.user_service.get_by_id = AsyncMock(return_value=_student(subject))
    bot = AsyncMock()
    assert await _announce(
        container,
        bot,
        {
            "_id": ObjectId(),
            "community_id": "community",
            "actor_is_admin": True,
            "audience": "former",
            "text": "Announcement",
            "confirmed_count": 1,
        },
    ) == {"sent_count": 0, "failed_count": 0}
    container.communities.eligible_recipient.assert_awaited_once_with(
        "community", subject, True
    )
    bot.send_message.assert_not_awaited()


async def test_id_refresh_clears_link_after_unlink() -> None:
    """The worker edits prior messages and removes the obsolete Telegram link."""
    mix = ObjectId()

    async def posts() -> AsyncIterator[dict[str, int]]:
        yield {"chat_id": -123, "message_id": 200}
        yield {"chat_id": -789, "message_id": 456}

    container = MagicMock()
    container.user_service.get_by_id = AsyncMock(return_value=_student(mix, None))
    container.communities.id_posts.return_value = posts()
    container.communities.renew = AsyncMock(return_value=True)
    bot = AsyncMock()
    bot.me.return_value = MagicMock(username="test_bot")
    container.i18n_core.get_context.return_value.get.return_value = "Open profile"
    assert await _refresh(
        container, bot, {"_id": mix, "created_at": datetime.now(UTC)}
    ) == {"failed_count": 0}
    assert bot.edit_message_text.await_count == 2
    assert all(
        "tg://user" not in call.kwargs["text"]
        for call in bot.edit_message_text.await_args_list
    )
