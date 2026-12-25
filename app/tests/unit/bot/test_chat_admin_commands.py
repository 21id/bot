from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.chat.admins.handlers.manual_mention import manual_mention
from app.bot.routers.chat.admins.handlers.set_id_topic import set_id_topic
from app.bot.routers.chat.admins.handlers.set_join_rules import (
    allow_core,
    allow_intensive,
)
from app.domain.user.user import User

import pytest
from aiogram.filters import CommandObject


@pytest.fixture
def message():
    message = MagicMock()
    message.chat.id = -100123
    message.reply = AsyncMock()
    message.answer = AsyncMock()
    message.bot.get_chat = AsyncMock()
    return message


@pytest.fixture
def container():
    container = MagicMock()
    container.chat_service = AsyncMock()
    container.user_service = AsyncMock()
    return container


@pytest.mark.parametrize(
    ("action", "allowed"),
    [("true", True), ("yes", True), ("false", False), ("deny", False), ("no", False)],
)
async def test_join_rules_actions(message, container, action, allowed):
    command = CommandObject(args=action)
    await allow_intensive(message, command, container)
    await allow_core(message, command, container)
    service = container.chat_service
    service.set_allow_intensive.assert_awaited_once_with(-100123, allowed)
    service.set_allow_core.assert_awaited_once_with(-100123, allowed)


async def test_set_id_topic_in_unregistered_chat(message, container):
    container.chat_service.get_by_telegram_id.return_value = None
    await set_id_topic(message, container)
    message.reply.assert_awaited_once_with("Chat isn't created!")
    container.chat_service.update_topic_id.assert_not_awaited()


async def test_manual_mention_without_nickname(message, container, i18n):
    await manual_mention(message, CommandObject(args=None), container, i18n)
    message.reply.assert_awaited_once_with(i18n.get("manual-mention-usage"))
    container.user_service.get_by_nickname.assert_not_awaited()


async def test_manual_mention_lowercases_nickname(message, container, i18n, campus):
    container.user_service.get_by_nickname.return_value = User(
        nickname="jdoe", campus=campus, is_verified=True
    )
    container.chat_service.get_by_telegram_id.return_value = None
    await manual_mention(message, CommandObject(args="JDoe"), container, i18n)
    container.user_service.get_by_nickname.assert_awaited_once_with("jdoe")
    message.answer.assert_awaited_once()
