from datetime import datetime, UTC
from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.admin import register_filters
from app.bot.routers.admin.callback import (
    AddChat,
    AdminMenu,
    ChatPage,
    MassForwardStart,
    NotificationPause,
    RemoveChat,
    SelectChat,
)
from app.bot.routers.admin.states import AdminChatStates
from app.bot.routers.user.menu.keyboard.menu import get as menu_keyboard
from app.domain.chat.chat import Chat

import pytest
from aiogram import Bot, Dispatcher
from aiogram.types import CallbackQuery, ChatShared, Message, Update
from aiogram.types import Chat as TelegramChat
from aiogram.types import User as TelegramUser

ADMIN_ID = 123
CHAT_ID = -1001234567890
RECORD_ID = "0123456789abcdef01234567"


@pytest.fixture(scope="module")
def dispatcher():
    dispatcher_ = Dispatcher()
    dispatcher_.include_router(register_filters())
    return dispatcher_


@pytest.fixture
def bot():
    bot_ = Bot("111:token")
    bot_.session = AsyncMock(return_value=True)
    return bot_


@pytest.fixture
def container():
    container_ = MagicMock(admin_id=ADMIN_ID)
    container_.chat_service.get_by_telegram_id = AsyncMock(
        return_value=Chat(_id=RECORD_ID, chat_id=CHAT_ID, title="Student group")
    )
    container_.chat_service.register = AsyncMock(
        return_value=Chat(_id=RECORD_ID, chat_id=CHAT_ID, title="Student group")
    )
    container_.chat_service.remove = AsyncMock(return_value=True)
    return container_


def _user(user_id=ADMIN_ID):
    return TelegramUser(id=user_id, is_bot=False, first_name="Admin")


def _message(user_id=ADMIN_ID, chat=None, **fields):
    return Message(
        message_id=1,
        date=datetime.now(UTC),
        chat=chat or TelegramChat(id=user_id, type="private"),
        from_user=_user(user_id),
        **fields,
    )


def _callback(data, user_id=ADMIN_ID, chat=None):
    return Update(
        update_id=2,
        callback_query=CallbackQuery(
            id="callback",
            chat_instance="test-chat",
            from_user=_user(user_id),
            message=_message(user_id, chat),
            data=data.pack(),
        ),
    )


def _rendered_method(bot):
    return bot.session.await_args.args[1]


async def test_private_admin_opens_menu(dispatcher, bot, container, i18n):
    await dispatcher.feed_update(
        bot,
        Update(update_id=1, message=_message(text="/admin")),
        container=container,
        i18n=i18n,
    )

    method = _rendered_method(bot)
    assert method.text == i18n.get("admin-chat-menu")
    buttons = [row[0] for row in method.reply_markup.inline_keyboard]
    assert [button.callback_data for button in buttons] == [
        AddChat().pack(),
        ChatPage().pack(),
        NotificationPause().pack(),
        MassForwardStart().pack(),
        None,
        None,
    ]
    assert [button.web_app.url for button in buttons[4:]] == [
        "https://app.21id.uz/admin/messages",
        "https://app.21id.uz/admin/students",
    ]


def test_only_admin_gets_menu_button(i18n):
    def callbacks(keyboard):
        return [row[0].callback_data for row in keyboard.inline_keyboard]

    assert AdminMenu().pack() in callbacks(menu_keyboard(i18n, is_admin=True))
    assert AdminMenu().pack() not in callbacks(menu_keyboard(i18n))


@pytest.mark.parametrize(
    ("user_id", "chat"),
    [
        (ADMIN_ID + 1, None),
        (ADMIN_ID, TelegramChat(id=CHAT_ID, type="supergroup", title="Group")),
        (ADMIN_ID, TelegramChat(id=ADMIN_ID + 1, type="private")),
    ],
)
async def test_remove_callback_checks_admin_and_private_chat(
    dispatcher, bot, container, i18n, user_id, chat
):
    data = RemoveChat(chat_id=CHAT_ID, record_id=RECORD_ID)
    await dispatcher.feed_update(
        bot, _callback(data, user_id, chat), container=container, i18n=i18n
    )

    container.chat_service.remove.assert_not_awaited()
    bot.session.assert_not_awaited()


async def test_select_chat_requires_confirmation(dispatcher, bot, container, i18n):
    await dispatcher.feed_update(
        bot,
        _callback(SelectChat(chat_id=CHAT_ID, page=0)),
        container=container,
        i18n=i18n,
    )

    container.chat_service.remove.assert_not_awaited()
    method = _rendered_method(bot)
    callback = method.reply_markup.inline_keyboard[0][0].callback_data
    assert RemoveChat.unpack(callback).record_id == RECORD_ID


@pytest.mark.parametrize("removed", [True, False])
async def test_remove_uses_confirmed_record(dispatcher, bot, container, i18n, removed):
    container.chat_service.remove.return_value = removed

    await dispatcher.feed_update(
        bot,
        _callback(RemoveChat(chat_id=CHAT_ID, record_id=RECORD_ID)),
        container=container,
        i18n=i18n,
    )

    container.chat_service.remove.assert_awaited_once_with(
        CHAT_ID, expected_id=RECORD_ID
    )
    key = "admin-chat-removed" if removed else "admin-chat-missing"
    assert _rendered_method(bot).text == i18n.get(key)


@pytest.mark.parametrize(
    ("status", "valid_request", "registered"),
    [("administrator", True, True), ("left", True, False), ("member", False, False)],
)
async def test_add_checks_selection_and_bot_membership(
    dispatcher, bot, container, i18n, status, valid_request, registered, monkeypatch
):
    state = dispatcher.fsm.get_context(bot=bot, chat_id=ADMIN_ID, user_id=ADMIN_ID)
    await state.clear()
    await dispatcher.feed_update(
        bot, _callback(AddChat()), container=container, i18n=i18n
    )

    request = _rendered_method(bot).reply_markup.keyboard[0][0].request_chat
    assert request.bot_is_member and not request.chat_is_channel
    assert await state.get_state() == AdminChatStates.selecting.state

    monkeypatch.setattr(
        Bot,
        "get_chat",
        AsyncMock(
            return_value=TelegramChat(
                id=CHAT_ID, type="supergroup", title="Student group"
            )
        ),
    )
    monkeypatch.setattr(
        Bot, "get_chat_member", AsyncMock(return_value=MagicMock(status=status))
    )
    request_id = request.request_id if valid_request else request.request_id - 1
    selected = ChatShared(request_id=request_id, chat_id=CHAT_ID)
    await dispatcher.feed_update(
        bot,
        Update(update_id=3, message=_message(chat_shared=selected)),
        container=container,
        i18n=i18n,
    )

    if registered:
        container.chat_service.register.assert_awaited_once_with(
            CHAT_ID, "Student group"
        )
    else:
        container.chat_service.register.assert_not_awaited()

    if valid_request:
        assert await state.get_state() is None
        assert _rendered_method(bot).reply_markup.remove_keyboard
    else:
        assert _rendered_method(bot).text == i18n.get("admin-chat-picker-expired")
    await state.clear()
