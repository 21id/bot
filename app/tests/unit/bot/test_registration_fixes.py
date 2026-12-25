from datetime import datetime, timedelta, UTC
from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.user.approve_join.keyboard import join_request as join_request_kb
from app.bot.routers.user.mass_invite.handlers.redeem import (
    redeem_link,
    redeem_code,
)
from app.bot.routers.user.mass_invite.states import MassInviteStates
from app.bot.routers.user.registration.callback import StartRegistration
from app.bot.routers.user.registration.handlers.migration_otp import migration_otp
from app.bot.routers.user.registration.handlers.start import start
from app.bot.routers.user.registration.handlers.verification import code_verification
from app.bot.routers.user.registration.states import RegistrationStates
from app.bot.routers.user.search.handlers.inline import inline_query
from app.domain.chat.chat import Chat
from app.domain.user.status import StudentStatus
from app.domain.user.user import User
from app.domain.verification.service import CheckResult
from app.infrastructure.s21.v1.models.responses.student import ParticipantV1DTO

import pytest
from aiogram.filters import CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import ApproveChatJoinRequest
from aiogram.types import Message

TG_ID = 1001
CHAT_ID = -1001234567890
USER_ID = "65f000000000000000000000"
STUDENT = ParticipantV1DTO(
    login="jdoe",
    className="24_03_TAS",
    parallelName="Core program",
    expValue=100,
    level=1,
    expToNextLevel=300,
    status=StudentStatus.ACTIVE,
    campus={"id": "c-uuid", "shortName": "TAS"},
)


@pytest.fixture
def state() -> FSMContext:
    key = StorageKey(bot_id=42, chat_id=TG_ID, user_id=TG_ID)
    return FSMContext(storage=MemoryStorage(), key=key)


@pytest.fixture
def container():
    container = MagicMock(admin_id=999)
    for service in (
        "user_service",
        "chat_service",
        "communities",
        "verification_service",
        "s21api_client",
    ):
        setattr(container, service, AsyncMock())
    return container


@pytest.fixture
def message():
    message = MagicMock(spec=Message)
    message.text = "123456"
    message.from_user = MagicMock(id=TG_ID, username=None)
    message.answer = AsyncMock()
    message.reply = AsyncMock()
    return message


async def test_join_button_uses_stored_chat_title(container, state, i18n):
    button = join_request_kb.get(chat_id=CHAT_ID).inline_keyboard[0][0]
    callback_data = StartRegistration.unpack(button.callback_data)
    title = "School 21: Tashkent, a title longer than callback data allows"
    container.chat_service.get_by_telegram_id.return_value = Chat(
        chat_id=CHAT_ID, title=title
    )
    await start(AsyncMock(), state, i18n, container, callback_data)
    data = await state.get_data()
    assert data["is_joining_chat"] is True
    assert data["chat_id"] == CHAT_ID and data["chat_title"] == title


async def test_migration_approves_pending_join(container, state, message, i18n, campus):
    await state.set_state(RegistrationStates.migration_otp)
    await state.update_data(
        migration_original_nickname="jdoe",
        migration_original_user_id=USER_ID,
        is_joining_chat=True,
        chat_id=CHAT_ID,
    )
    user = User(
        id=USER_ID,
        nickname="jdoe",
        parallel="Core program",
        campus=campus,
        is_verified=True,
        telegram_id=5,
    )

    async def complete(user, method, telegram_id):
        user.telegram_id = telegram_id

    container.verification_service.check.return_value = CheckResult(True, 3, 5)
    container.verification_service.complete.side_effect = complete
    container.user_service.telegram_id_taken.return_value = False
    container.user_service.get_by_nickname.return_value = user

    def load_chat(chat_id):
        # The migration must be fully recorded before the join is processed
        container.communities.migration_finished.assert_awaited_once()
        return Chat(chat_id=chat_id)

    container.chat_service.get_by_telegram_id.side_effect = load_chat
    bot = AsyncMock()

    await migration_otp(message, state, container, bot, i18n)

    bot.assert_awaited_once_with(ApproveChatJoinRequest(chat_id=CHAT_ID, user_id=TG_ID))
    assert await state.get_state() is None
    assert await state.get_data() == {}


async def test_language_survives_registration(container, state, message, i18n, campus):
    await state.set_state(RegistrationStates.verification)
    await state.update_data(student=STUDENT.model_dump(mode="json"), language="ru")
    container.verification_service.check.return_value = CheckResult(True, 10)
    container.user_service.get_by_nickname.return_value = None
    container.user_service.telegram_id_taken.return_value = False
    container.user_service.get_by_telegram_id.return_value = User(
        id=USER_ID, nickname="jdoe", campus=campus, is_verified=True, telegram_id=TG_ID
    )

    await code_verification(message, state, container, AsyncMock(), i18n)

    container.user_service.set_language.assert_awaited_once_with(USER_ID, "ru")


@pytest.mark.parametrize(("days", "can_invite"), [(-1, True), (1, False)])
async def test_only_expired_invite_can_be_renewed(
    container, i18n, campus, days, can_invite
):
    async def no_users(*args, **kwargs):
        for user in ():
            yield user

    container.user_service.search_by_nickname = no_users
    container.user_service.get_by_nickname.return_value = User(
        nickname="jdoe",
        campus=campus,
        is_verified=False,
        invite_otp="otp",
        invite_expires_at=datetime.now(UTC) + timedelta(days=days),
    )
    container.s21api_client.get_student_by_nickname.return_value = STUDENT
    container.s21api_client.get_student_workplace_by_nickname.return_value = None
    query = AsyncMock(query="jdoe")

    await inline_query(query, container, AsyncMock(), i18n)

    result = query.answer.await_args.args[0][0]
    assert (result.reply_markup is not None) is can_invite


async def test_language_survives_mass_invite(container, state, message, i18n, campus):
    container.mass_invite_service = AsyncMock()
    container.user_service.get_by_telegram_id.return_value = None
    await state.update_data(language="ru")
    command = CommandObject(command="start", args="mi_token")
    await redeem_link(
        message=message, command=command, state=state, container=container, i18n=i18n
    )

    await state.update_data(mi_student=STUDENT.model_dump(mode="json"))
    await state.set_state(MassInviteStates.verification)
    container.verification_service.check.return_value = CheckResult(True, 10)
    container.user_service.get_by_nickname.return_value = None
    container.user_service.telegram_id_taken.return_value = False
    container.user_service.get_by_telegram_id.return_value = User(
        id=USER_ID, nickname="jdoe", campus=campus, is_verified=True, telegram_id=TG_ID
    )
    container.mass_invite_service.get.return_value = MagicMock(welcome_message=None)
    await redeem_code(message, state, container, i18n)

    container.user_service.set_language.assert_awaited_once_with(USER_ID, "ru")
