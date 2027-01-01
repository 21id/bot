from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.user.feedback import router
from app.bot.routers.user.feedback.callback import HelpReply, ReviewSuggestion
from app.bot.routers.user.feedback.handlers import help as help_handlers
from app.bot.routers.user.feedback.handlers import suggest
from app.domain.community.suggestions import parse_link

import pytest
from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage
from aiogram.types import CallbackQuery, Chat, Message, Update
from aiogram.types import User as TelegramUser

ADMIN_ID = 123


@pytest.fixture(scope="module")
def dispatcher():
    dispatcher_ = Dispatcher()
    dispatcher_.include_router(router)
    return dispatcher_


@pytest.mark.parametrize(
    "text",
    [
        "https://example.com/group",
        "http://t.me/public_name",
        "https://t.me/ab",
        "https://t.me/joinchat",
        "https://t.me/public_name/42",
        "https://t.me/public_name?start=x",
    ],
)
def test_bad_link(text):
    assert parse_link(text) is None


def test_link_is_canonical():
    assert parse_link(" t.me/Public_Name/ ") == "https://t.me/public_name"
    assert parse_link("https://t.me/+AbCdEf12345") == "https://t.me/+AbCdEf12345"


async def test_duplicate_suggestion_is_not_accepted(i18n):
    container = MagicMock()
    collection = container.mongo.db.__getitem__.return_value
    collection.find_one = AsyncMock(return_value={"_id": "old"})
    message = AsyncMock(text="https://t.me/public_name")
    state = AsyncMock()

    await suggest.link(message, container, state, i18n)

    message.answer.assert_awaited_once_with(i18n.get("suggest-duplicate"))
    state.set_state.assert_not_awaited()


@pytest.mark.parametrize(
    "data",
    [
        HelpReply(user_id=5, lang="en"),
        ReviewSuggestion(approve=True, id="suggestion"),
    ],
)
async def test_non_admin_is_denied(dispatcher, data):
    bot = Bot("111:token")
    bot.session = AsyncMock()
    container = MagicMock(admin_id=ADMIN_ID)
    user = TelegramUser(id=999, is_bot=False, first_name="Student")
    message = Message(
        message_id=1, date=datetime.now(UTC), chat=Chat(id=999, type="private")
    )
    callback = CallbackQuery(
        id="c", chat_instance="i", from_user=user, message=message, data=data.pack()
    )

    await dispatcher.feed_update(
        bot, Update(update_id=1, callback_query=callback), container=container
    )

    bot.session.assert_not_awaited()
    container.mongo.db.__getitem__.assert_not_called()


async def test_reply_to_a_user_who_blocked_the_bot(i18n, i18n_core):
    container = MagicMock(admin_id=ADMIN_ID, i18n_core=i18n_core)
    container.user_service.get_by_telegram_id = AsyncMock(return_value=None)
    container.notification_service.repo.set_bot_blocked = AsyncMock()
    bot = AsyncMock()
    bot.send_message.side_effect = TelegramForbiddenError(
        method=SendMessage(chat_id=5, text="x"), message="bot was blocked"
    )
    state = AsyncMock()
    state.get_data.return_value = {"help_user": 5, "help_lang": "ru"}
    message = AsyncMock(text="Hello")

    await help_handlers.deliver_reply(message, container, state, bot, i18n)

    container.notification_service.repo.set_bot_blocked.assert_awaited_once_with(
        5, True
    )
    state.set_state.assert_awaited_once_with(None)
    message.answer.assert_awaited_once_with(i18n.get("admin-help-blocked"))
