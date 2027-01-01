from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.user.mass_invite.handlers.redeem import (
    redeem_code,
    redeem_nickname,
)
from app.bot.routers.user.mass_invite.states import MassInviteStates
from app.domain.mass_invite.mass_invite import MassInvite
from app.domain.verification.method import VerificationMethod
from app.domain.verification.service import VerificationService
from app.infrastructure.verification.email_otp import EmailOtpProvider
from app.tests.integration.test_registration_flow import STUDENT, _message

from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.redis import RedisStorage
from fakeredis.aioredis import FakeRedis


async def test_email_challenge_precedes_redemption(i18n):
    async with FakeRedis(decode_responses=True) as redis:
        state = FSMContext(
            storage=RedisStorage(redis=redis),
            key=StorageKey(bot_id=42, chat_id=123, user_id=123),
        )
        await state.update_data(mi_token="token")
        await state.set_state(MassInviteStates.nickname)

        mailer = AsyncMock()
        mailer.send_from_template.return_value = True
        user_service = AsyncMock()
        user_service.get_by_nickname.return_value = None
        user_service.telegram_id_taken.return_value = False
        service = VerificationService(
            providers=[EmailOtpProvider(mail_client=mailer)],
            redis=redis,
            user_service=user_service,
        )
        mass_invites = AsyncMock()
        mass_invites.get.return_value = MassInvite(
            _id="token", nicknames=["jdoe"], created_by=1
        )
        mass_invites.mark_used.return_value = True
        container = MagicMock(
            redis=redis,
            user_service=user_service,
            verification_service=service,
            mass_invite_service=mass_invites,
        )
        container.s21api_client.get_student_by_nickname = AsyncMock(
            return_value=STUDENT
        )

        await redeem_nickname(_message(" JDOE ", 123), state, container, i18n)
        assert await state.get_state() == MassInviteStates.verification.state
        sent_email = mailer.send_from_template.await_args.kwargs
        assert sent_email["to"] == "jdoe@student.21-school.ru"
        code = sent_email["context"]["code"]
        mass_invites.mark_used.assert_not_awaited()
        user_service.upsert.assert_not_awaited()

        wrong = "123456" if code != "123456" else "654321"
        await redeem_code(_message(wrong, 123), state, container, i18n)
        other_state = FSMContext(
            storage=state.storage,
            key=StorageKey(bot_id=42, chat_id=999, user_id=999),
        )
        await other_state.set_data(await state.get_data())
        await other_state.set_state(MassInviteStates.verification)
        await redeem_code(_message(code, 999), other_state, container, i18n)
        mass_invites.mark_used.assert_not_awaited()
        user_service.upsert.assert_not_awaited()

        # The valid challenge is still available to its original Telegram user.
        await redeem_code(_message(code, 123), state, container, i18n)
        mass_invites.mark_used.assert_awaited_once_with("token", "jdoe", 123)
        user_service.upsert.assert_awaited_once()
        verified = user_service.upsert.await_args.args[0]
        assert verified.verifications[0].method == VerificationMethod.MASS_INVITE
        assert await state.get_state() is None
