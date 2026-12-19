from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.chat.admins.handlers.members_status import members_status
from app.bot.routers.default.handlers.set_pincode import set_pincode
from app.bot.routers.user.registration.handlers.migration_otp import (
    pincode_migration,
)
from app.bot.routers.user.registration.states import RegistrationStates
from app.domain.chat.chat import Chat
from app.domain.chat.member import ChatMember
from app.domain.user.service import UserService
from app.domain.user.user import User
from app.domain.verification.method import VerificationMethod

import pytest
from aiogram.filters import CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.types import Message
from fakeredis import FakeAsyncRedis


def _message(text: str, tg_id: int = 2) -> MagicMock:
    """Message stub passing isinstance(..., Message) checks."""
    message = MagicMock(spec=Message)
    message.text = text
    message.from_user = MagicMock(id=tg_id)
    message.answer = AsyncMock()
    message.reply = AsyncMock()
    return message


def _sent_text(message: MagicMock) -> str:
    call = message.answer.await_args or message.reply.await_args
    return call.kwargs.get("text") or call.args[0]


@pytest.fixture
async def fsm():
    """FSM context backed by fake Redis."""
    redis = FakeAsyncRedis(decode_responses=True)
    storage = RedisStorage(redis=redis)
    ctx = FSMContext(storage=storage, key=StorageKey(bot_id=42, chat_id=2, user_id=2))
    yield ctx, redis
    await redis.aclose()


@pytest.fixture
def pincode_user(campus) -> User:
    """Verified user with a pincode set."""
    return User(
        id="65f000000000000000000000",
        nickname="jdoe",
        campus=campus,
        is_verified=True,
        telegram_id=1,
        pincode_hash=UserService.hash_pincode("1234"),
    )


async def _start_pincode_state(state: FSMContext, user: User) -> None:
    await state.set_state(RegistrationStates.pincode)
    await state.update_data(
        migration_original_nickname=user.nickname,
        migration_original_user_id=str(user.id),
    )


async def test_pincode_migration_success(fsm, pincode_user, i18n):
    state, redis = fsm
    await _start_pincode_state(state, pincode_user)

    container = MagicMock()
    container.redis = redis
    container.user_service.get_by_nickname = AsyncMock(return_value=pincode_user)
    container.user_service.pincode_matches = MagicMock(
        side_effect=UserService.pincode_matches
    )
    container.user_service.telegram_id_taken = AsyncMock(return_value=False)
    container.user_service.clear_pincode = AsyncMock()
    container.verification_service.complete = AsyncMock()
    bot = AsyncMock()

    msg = _message("1234")
    await pincode_migration(
        message=msg, state=state, container=container, bot=bot, i18n=i18n
    )

    assert await state.get_state() is None
    container.verification_service.complete.assert_awaited_once_with(
        pincode_user, VerificationMethod.PINCODE, 2
    )
    container.user_service.clear_pincode.assert_awaited_once_with(str(pincode_user.id))
    assert _sent_text(msg) == i18n.get("migration-otp-success")


async def test_pincode_migration_wrong_code(fsm, pincode_user, i18n):
    state, redis = fsm
    await _start_pincode_state(state, pincode_user)

    container = MagicMock()
    container.redis = redis
    container.user_service.get_by_nickname = AsyncMock(return_value=pincode_user)
    container.user_service.pincode_matches = MagicMock(return_value=False)
    container.verification_service.complete = AsyncMock()

    msg = _message("0000")
    await pincode_migration(
        message=msg, state=state, container=container, bot=AsyncMock(), i18n=i18n
    )

    assert await state.get_state() == RegistrationStates.pincode.state
    assert _sent_text(msg) == i18n.get("pincode-wrong", remaining=4)
    container.verification_service.complete.assert_not_awaited()


async def test_admin_set_pincode(campus):
    user = User(
        id="65f000000000000000000000",
        nickname="jdoe",
        campus=campus,
        is_verified=True,
        telegram_id=1,
    )
    msg = _message("", tg_id=999)
    container = MagicMock()
    container.admin_id = 999
    container.user_service.get_by_nickname = AsyncMock(return_value=user)
    container.user_service.set_pincode = AsyncMock()

    await set_pincode(
        message=msg,
        command=CommandObject(args="JDoe 1234"),
        container=container,
    )

    container.user_service.get_by_nickname.assert_awaited_once_with("jdoe")
    container.user_service.set_pincode.assert_awaited_once_with(str(user.id), "1234")

    container.user_service.set_pincode.reset_mock()
    non_admin_msg = _message("", tg_id=5)
    await set_pincode(
        message=non_admin_msg,
        command=CommandObject(args="JDoe 1234"),
        container=container,
    )
    container.user_service.set_pincode.assert_not_awaited()
    non_admin_msg.reply.assert_not_awaited()


async def test_members_status(campus):
    chat = Chat(chat_id=-100, title="Group")
    registered_user = User(
        id="65f000000000000000000000",
        nickname="jdoe",
        campus=campus,
        is_verified=True,
        telegram_id=11,
    )

    container = MagicMock()
    container.chat_service.get_by_telegram_id = AsyncMock(return_value=chat)
    container.chat_service.get_members = AsyncMock(
        return_value=[
            ChatMember(
                chat_id=-100,
                user_id=11,
                username="john",
                full_name="John Doe",
            ),
            ChatMember(chat_id=-100, user_id=22, full_name="Anon"),
        ]
    )
    container.user_service.get_by_telegram_id = AsyncMock(
        side_effect=lambda uid: registered_user if uid == 11 else None
    )
    bot = AsyncMock()
    bot.get_chat_administrators = AsyncMock(return_value=[])
    msg = _message("", tg_id=999)
    msg.chat = MagicMock(id=-100, title="Group")

    await members_status(message=msg, container=container, bot=bot)

    text = _sent_text(msg)
    assert "Registered in 21ID (1)" in text
    assert "Not registered (1)" in text
    assert "jdoe" in text and "Anon" in text
