import sentry_sdk

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.mass_invite.router import router
from app.bot.routers.user.mass_invite.states import MassInviteStates
from app.bot.routers.user.menu.keyboard import menu as menu_kb
from app.bot.utilities.email_otp import email_otp_retry_after, mass_invite_subject
from app.domain.mass_invite.mass_invite import NICKNAME_RE
from app.domain.user.status import StudentStatus
from app.domain.user.user import User
from app.domain.verification.method import VerificationMethod
from app.infrastructure.s21.v1.models.responses.student import ParticipantV1DTO

from aiogram import F
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import CommandObject, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message


@router.message(CommandStart(deep_link=True, magic=F.args.startswith("mi_")))
async def redeem_link(
    message: Message,
    command: CommandObject,
    state: FSMContext,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Open a mass-invite link and ask for the nickname."""
    if message.from_user is None or command.args is None:
        return

    user = await container.user_service.get_by_telegram_id(message.from_user.id)
    if user and user.is_verified:
        await message.reply(
            i18n.get("join-invite-already-registered"), reply_markup=menu_kb.get(i18n)
        )
        return

    token = command.args.removeprefix("mi_")
    if not await container.mass_invite_service.get(token):
        await message.reply(i18n.get("mass-invite-not-found"))
        return

    # Preserve language across state clear
    lang = await state.get_value("language")
    await state.clear()
    if lang:
        await state.update_data(language=lang)
    await state.update_data(mi_token=token)
    await state.set_state(MassInviteStates.nickname)
    await message.reply(i18n.get("mass-invite-prompt"))


@router.message(StateFilter(MassInviteStates.nickname), F.text)
async def redeem_nickname(  # noqa: C901
    message: Message,
    state: FSMContext,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Send a school email challenge after checking invite eligibility."""
    if message.text is None or message.from_user is None:
        return

    nickname = message.text.strip().lower()
    if not NICKNAME_RE.fullmatch(nickname):
        await message.reply(i18n.get("mass-invite-invalid"))
        return

    telegram_id = message.from_user.id
    attempt_key = f"rl:mi:{telegram_id}"
    async with container.redis.pipeline() as pipeline:
        pipeline.incr(attempt_key)
        pipeline.expire(attempt_key, 3600, nx=True)
        count, _ = await pipeline.execute()
    if count > 5:
        seconds = max(1, await container.redis.ttl(attempt_key))
        await message.reply(i18n.get("rate-limited", seconds=seconds))
        return

    token = str(await state.get_value("mi_token"))
    link = await container.mass_invite_service.get(token)
    failed = i18n.get("mass-invite-failed", nickname=nickname)
    if not link or nickname not in link.nicknames or nickname in link.used_by:
        await message.reply(failed)
        return

    user = await container.user_service.get_by_nickname(nickname)
    if user and user.is_verified:
        await message.reply(failed)
        return

    student = await container.s21api_client.get_student_by_nickname(nickname)
    if (
        not isinstance(student, ParticipantV1DTO)
        or student.status == StudentStatus.BLOCKED
        or student.login != nickname
    ):
        await message.reply(failed)
        return

    retry_after = await email_otp_retry_after(container, telegram_id, nickname)
    if retry_after is not None:
        await message.reply(i18n.get("rate-limited", seconds=retry_after))
        return

    challenge = await container.verification_service.start(
        VerificationMethod.EMAIL_OTP,
        mass_invite_subject(telegram_id, token, nickname),
        nickname,
    )
    if challenge is None:
        await message.reply(i18n.get("nickname-email-unreachable", nickname=nickname))
        return

    await state.update_data(mi_student=student.model_dump(mode="json"))
    await state.set_state(MassInviteStates.verification)
    await message.reply(
        i18n.get(
            "nickname-otp-sent",
            nickname=nickname,
            email=f"{nickname}@student.21-school.ru",
        )
    )


@router.message(StateFilter(MassInviteStates.verification))
async def redeem_code(  # noqa: C901
    message: Message,
    state: FSMContext,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Redeem the invite only after the student proves email ownership."""
    if message.from_user is None:
        return
    if (
        message.text is None
        or len(message.text) != 6
        or not message.text.isascii()
        or not message.text.isdecimal()
    ):
        await message.reply(i18n.get("verification-invalid-format"))
        return

    student = ParticipantV1DTO.model_validate(await state.get_value("mi_student"))
    nickname = student.login
    telegram_id = message.from_user.id
    token = str(await state.get_value("mi_token"))
    result = await container.verification_service.check(
        VerificationMethod.EMAIL_OTP,
        mass_invite_subject(telegram_id, token, nickname),
        message.text,
    )
    if not result or result.remaining < 0:
        await state.set_state(MassInviteStates.nickname)
        await message.reply(i18n.get("verification-exhausted", nickname=nickname))
        return
    if not result.passed:
        await message.reply(
            i18n.get(
                "verification-wrong-code", code=message.text, remaining=result.remaining
            )
        )
        return

    link = await container.mass_invite_service.get(token)
    user = await container.user_service.get_by_nickname(nickname)
    failed = i18n.get("mass-invite-failed", nickname=nickname)
    if (
        not link
        or (user and user.is_verified)
        or await container.user_service.telegram_id_taken(
            telegram_id, exclude_user_id=user.id if user else None
        )
        or not await container.mass_invite_service.mark_used(
            token, nickname, telegram_id
        )
    ):
        await state.clear()
        await message.reply(failed)
        return

    if not user:
        user = User(**student.model_dump(), is_verified=True, telegram_id=telegram_id)

    try:
        await container.verification_service.complete(
            user, VerificationMethod.MASS_INVITE, telegram_id
        )
    except Exception as e:
        sentry_sdk.capture_exception(e)
        await container.mass_invite_service.unmark_used(token, nickname, telegram_id)
        await state.set_state(MassInviteStates.nickname)
        await message.reply(failed)
        return

    language = await state.get_value("language")
    stored = await container.user_service.get_by_telegram_id(telegram_id)
    if stored and language:
        await container.user_service.set_language(stored.id, language)

    await state.clear()
    await message.reply(
        i18n.get("mass-invite-success", nickname=nickname),
        reply_markup=menu_kb.get(i18n),
    )
    if link.welcome_message:
        try:
            await message.answer(link.welcome_message, parse_mode=ParseMode.HTML)
        except TelegramAPIError as e:
            sentry_sdk.capture_exception(e)
