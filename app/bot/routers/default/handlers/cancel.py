from app.bootstrap import Container
from app.bot.utilities.email_otp import cancel_registration_email_otp
from app.domain.verification.method import VerificationMethod
from app.bot.routers.default.router import router
from app.bot.i18n.core import I18nContext

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import StateFilter, Command
from aiogram.types import Message
from aiogram.fsm.context import FSMContext
from aiogram.methods import DeclineChatJoinRequest


@router.message(StateFilter(None), Command(commands=["cancel"]))
async def cancel_nothing(message: Message, i18n: I18nContext) -> None:
    """Handle requests, that should cancel state info, but there is none."""
    text = i18n.get("cancel-nothing")

    await message.reply(text)


@router.message(StateFilter("*"), Command(commands=["cancel"]))
async def cancel(  # noqa: C901
    message: Message,
    state: FSMContext,
    bot: Bot,
    i18n: I18nContext,
    container: Container,
) -> None:
    """Handle requests, that should cancel state info."""
    text = i18n.get("cancel-success")

    current_state = await state.get_state() or ""
    if message.from_user and current_state.startswith("RegistrationStates:"):
        telegram_id = message.from_user.id
        subject = await state.get_value("migration_original_user_id")
        if subject and current_state == "RegistrationStates:migration_otp":
            await container.verification_service.cancel(
                VerificationMethod.MIGRATION_OTP, f"{subject}:{telegram_id}"
            )
            await container.communities.log_student_event(
                subject, "migration", "cancelled"
            )
        else:
            await cancel_registration_email_otp(container, state, telegram_id)
    elif current_state.startswith("MigrationStates:") and message.from_user:
        user = await container.user_service.get_by_telegram_id(message.from_user.id)
        if user:
            key = await state.get_value("migration_subject")
            if key:
                await container.communities.migration_finished(key, "cancelled")
            await container.communities.log_student_event(
                user.id, "migration", "cancelled"
            )

    # Checking if user has been joining a chat, when canceling his state
    if await state.get_value("is_joining_chat"):
        chat_id = await state.get_value("chat_id")
        user_id = message.from_user.id
        try:
            await bot(DeclineChatJoinRequest(chat_id=chat_id, user_id=user_id))
        except TelegramAPIError:
            # Join request may be already processed or expired
            pass

        text += i18n.get("cancel-join-extra")

    # Clearing FSM data
    await state.clear()

    await message.reply(text)
