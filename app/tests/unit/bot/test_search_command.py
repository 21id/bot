from datetime import datetime, UTC
from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.user.search.handlers.search_command import search
from app.domain.user.user import User

import pytest
from aiogram.filters import CommandObject
from aiogram.methods import SendMessage
from aiogram.types import Chat, ForumTopicCreated, Message, User as TelegramUser

TOPIC_ID = 10
ROOT_AUTHOR_ID = 1
PEER_ID = 2
CHAT = Chat(id=-100123, type="supergroup", is_forum=True)


def _message(author_id: int, message_id: int, **fields) -> Message:
    return Message(
        message_id=message_id,
        date=datetime.now(UTC),
        chat=CHAT,
        from_user=TelegramUser(id=author_id, is_bot=False, first_name="Peer"),
        **fields,
    )


ROOT = _message(
    ROOT_AUTHOR_ID,
    TOPIC_ID,
    message_thread_id=TOPIC_ID,
    is_topic_message=True,
    forum_topic_created=ForumTopicCreated(name="ID", icon_color=0),
)
PEER_MESSAGE = _message(
    PEER_ID, 20, message_thread_id=TOPIC_ID, is_topic_message=True, text="hi"
)
GENERAL_MESSAGE = _message(PEER_ID, 21, text="hi")


@pytest.fixture
def container(campus):
    users = [
        User(nickname=nickname, campus=campus, is_verified=True, telegram_id=tg_id)
        for nickname, tg_id in (("creator", ROOT_AUTHOR_ID), ("peer", PEER_ID))
    ]
    users.append(
        User(nickname="dababien", campus=campus, is_verified=True, telegram_id=3)
    )
    container = MagicMock()
    container.user_service.get_by_telegram_id = AsyncMock(
        side_effect=lambda id_: next((u for u in users if u.telegram_id == id_), None)
    )
    container.user_service.get_by_nickname = AsyncMock(
        side_effect=lambda name: next((u for u in users if u.nickname == name), None)
    )
    return container


async def _search(container, i18n, args, reply, in_topic=True) -> SendMessage:
    """Run /search and return the message sent by the bot."""
    bot = AsyncMock()
    bot.get_chat.return_value = MagicMock(has_private_forwards=True)
    topic = {"message_thread_id": TOPIC_ID, "is_topic_message": True}
    message = _message(
        99, 30, text="/search", reply_to_message=reply, **(topic if in_topic else {})
    ).as_(bot)
    await search(
        message=message,
        command=CommandObject(command="search", args=args),
        container=container,
        bot=bot,
        i18n=i18n,
    )
    bot.assert_awaited_once()
    return bot.await_args.args[0]


@pytest.mark.parametrize("reply", [ROOT, PEER_MESSAGE, None])
async def test_argument_wins_over_reply(container, i18n, reply):
    sent = await _search(container, i18n, "Dababien", reply)
    assert "dababien" in sent.text
    assert sent.message_thread_id == TOPIC_ID


async def test_unknown_nickname_in_topic_is_not_found(container, i18n):
    sent = await _search(container, i18n, "nobody", ROOT)
    assert sent.text == i18n.get("search-not-found")


async def test_topic_root_is_not_a_reply(container, i18n):
    sent = await _search(container, i18n, None, ROOT)
    assert sent.text == i18n.get("search-usage")


@pytest.mark.parametrize(
    ("reply", "in_topic"), [(PEER_MESSAGE, True), (GENERAL_MESSAGE, False)]
)
async def test_reply_without_argument(container, i18n, reply, in_topic):
    sent = await _search(container, i18n, None, reply, in_topic)
    assert "peer" in sent.text


async def test_reply_in_thread_outside_topics(container, i18n):
    """Outside topics, a reply to the thread's first message is a real reply."""
    bot = AsyncMock()
    bot.get_chat.return_value = MagicMock(has_private_forwards=True)
    message = _message(
        99,
        30,
        text="/search",
        message_thread_id=GENERAL_MESSAGE.message_id,
        reply_to_message=GENERAL_MESSAGE,
    ).as_(bot)
    await search(message, CommandObject(command="search"), container, bot, i18n)
    assert "peer" in bot.await_args.args[0].text


@pytest.mark.parametrize("args", ["²", "9" * 24])
async def test_malformed_telegram_id_is_not_found(container, i18n, args):
    sent = await _search(container, i18n, args, None)
    assert sent.text == i18n.get("search-not-found")
    container.user_service.get_by_telegram_id.assert_not_awaited()
