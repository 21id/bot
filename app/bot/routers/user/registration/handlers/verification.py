import sentry_sdk

from app.bootstrap import Container
from app.bot.routers.chat.community.join_links import (
    allows_link,
    claim_use,
    mark_passed,
)
from app.domain.user.user import User
from app.domain.verification.method import VerificationMethod
from app.infrastructure.s21.v1.models.responses.student import ParticipantV1DTO
from app.bot.routers.user.registration.router import router
from app.bot.routers.user.registration.states import RegistrationStates
from app.bot.routers.user.registration.keyboards import (
    nickname_back as nickname_back_kb,
)
from app.bot.routers.user.menu.keyboard import menu as menu_kb
from app.bot.i18n.core import I18nContext
from app.bot.utilities.email_otp import registration_subject
from app.bot.workers import broadcasts

from aiogram import F, Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import Message
from aiogram.methods import ApproveChatJoinRequest, DeclineChatJoinRequest


@router.message(
    StateFilter(RegistrationStates.verification), ~F.text.regexp(r"^\d{6}\Z")
)
async def invalid_code(message: Message, i18n: I18nContext) -> None:
    """Notify that sent OTP code is invalid format."""
    await message.reply(i18n.get("verification-invalid-format"))


@router.message(StateFilter(RegistrationStates.verification))
async def code_verification(  # noqa: C901
    message: Message,
    state: FSMContext,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
) -> None:
    """Validation of OTP code stored in State context."""
    if message.from_user is None or message.text is None:
        return
    student = ParticipantV1DTO.model_validate(await state.get_value("student"))
    response_otp_code = message.text

    user_tg_id = message.from_user.id
    keyboard = None
    registered = False

    result = await container.verification_service.check(
        VerificationMethod.EMAIL_OTP,
        registration_subject(user_tg_id, student.login),
        response_otp_code,
    )

    if not result or not result.passed:
        student_account = await container.user_service.get_by_nickname(student.login)
        await container.communities.log_student_event(
            student_account.id if student_account else None,
            "registration_verification",
            "expired" if result is None else "failed",
        )
        # Missing challenge (expired) is treated as exhausted
        if not result or result.remaining < 0:
            text = i18n.get("verification-exhausted", nickname=student.login)

            chat_id = None
            if await state.get_value("is_joining_chat"):
                text += i18n.get("verification-exhausted-join-extra")
                chat_id = await state.get_value("chat_id")

            await state.set_state(RegistrationStates.nickname)
            await state.set_data({})

            keyboard = nickname_back_kb.get(i18n, set_change_bt_flag=True)

            await message.reply(text, reply_markup=keyboard)

            if chat_id is not None:
                try:
                    await bot(
                        DeclineChatJoinRequest(chat_id=int(chat_id), user_id=user_tg_id)
                    )
                except TelegramAPIError as e:
                    sentry_sdk.capture_exception(e)

            return
        else:
            text = i18n.get(
                "verification-wrong-code",
                code=response_otp_code,
                remaining=result.remaining,
            )
    else:
        verified_owner = await container.user_service.get_by_nickname(student.login)
        if await container.user_service.telegram_id_taken(
            user_tg_id,
            exclude_user_id=verified_owner.id if verified_owner else None,
        ):
            await state.clear()
            await message.reply(i18n.get("join-invite-already-registered"))
            return

        if (
            verified_owner
            and verified_owner.is_verified
            and verified_owner.telegram_id != user_tg_id
        ):
            if verified_owner.telegram_id is None:
                await state.set_state(RegistrationStates.nickname)
                await message.reply(i18n.get("web-link-use-profile"))
                return
            await state.clear()
            await message.reply(
                i18n.get("verification-nickname-taken", nickname=student.login)
            )
            return

        user = verified_owner or User(
            **student.model_dump(), is_verified=True, telegram_id=user_tg_id
        )

        # DuplicateUserError propagates to ErrorMiddleware (shows client_message)
        await container.verification_service.complete(
            user, VerificationMethod.EMAIL_OTP, user_tg_id
        )

        stored = await container.user_service.get_by_telegram_id(user_tg_id)
        if stored:
            await container.user_service.update_telegram_username(
                stored, message.from_user.username
            )
            if not user.id:
                await container.communities.log_student_event(
                    stored.id, "registration_otp", "delivered_email"
                )
            await container.communities.log_student_event(
                stored.id, "registration_verification", "verified"
            )

        joined_chat = False
        if await state.get_value("is_joining_chat"):
            joined_chat = await approve_pending_join(
                message, bot, state, container, stored or user, i18n
            )
        try:
            campus = user.campus.short_name if user.campus else "-"
            local_text = f"NEW {user.nickname} ({user.wave_name}, {campus})"
            if joined_chat:
                chat_title = await state.get_value("chat_title")
                local_text += f" && joins {chat_title}"
            await bot.send_message(container.admin_id, local_text)
        except TelegramAPIError as e:
            sentry_sdk.capture_exception(e)

        text = i18n.get("verification-success", nickname=student.login)
        keyboard = menu_kb.registered(i18n)
        registered = not (verified_owner and verified_owner.is_verified)
        await state.clear()

    await message.reply(text, reply_markup=keyboard)
    if registered:
        await broadcasts.enqueue_welcome(container, {"telegram_id": user_tg_id})


async def approve_pending_join(
    message: Message,
    bot: Bot,
    state: FSMContext,
    container: Container,
    user: User,
    i18n: I18nContext,
) -> bool:
    """Approve the pending group request against the linked student's policy."""
    # Verify first so the membership update can find the persisted student.
    pending_chat_id = await state.get_value("chat_id")
    user_tg_id = user.telegram_id
    if pending_chat_id is None or user_tg_id is None:
        return False
    chat_id = int(pending_chat_id)
    chat = await container.chat_service.get_by_telegram_id(chat_id)
    user = await container.student_sync.refresh(user)
    pending = await container.mongo.db["web_community_join_requests"].find_one(
        {"chat_id": chat_id, "telegram_id": user_tg_id}
    )
    invite_link = pending.get("invite_link") if pending else None
    if (
        not chat
        or not chat.is_configured
        or not await allows_link(container, chat, user, invite_link)
        or not await claim_use(container, chat, invite_link, user)
    ):
        try:
            await bot(DeclineChatJoinRequest(chat_id=chat_id, user_id=user_tg_id))
        except TelegramAPIError as e:
            sentry_sdk.capture_exception(e)
        await message.answer(i18n.get("verification-join-error"))
        return False

    # The e-mail code just proved a person, so no captcha on top
    await mark_passed(container, chat_id, user_tg_id)
    try:
        return await bot(ApproveChatJoinRequest(chat_id=chat_id, user_id=user_tg_id))
    except TelegramAPIError as e:
        sentry_sdk.capture_exception(e)
        await message.answer(i18n.get("verification-join-error"))
        return False
