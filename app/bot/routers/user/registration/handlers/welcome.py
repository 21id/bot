from app.bootstrap import Container
from app.bot.utilities.email_otp import cancel_registration_email_otp
from app.bot.routers.user.registration.router import router
from app.bot.routers.user.registration.callback import RegistrationMenu
from app.bot.routers.user.registration.keyboards import welcome as welcome_kb
from app.bot.routers.user.registration.states import RegistrationStates
from app.bot.utilities import reply_edit
from app.bot.i18n.core import I18nContext

from aiogram import F
from aiogram.types import Message, CallbackQuery
from aiogram.filters import CommandStart, StateFilter
from aiogram.fsm.context import FSMContext


@router.message(StateFilter(None), CommandStart(), F.chat.type == "private")
@router.callback_query(StateFilter(None), RegistrationMenu.filter())
@router.callback_query(
    StateFilter(RegistrationStates.verification, RegistrationStates.nickname),
    RegistrationMenu.filter(),
)
async def welcome(
    request: Message | CallbackQuery,
    state: FSMContext,
    i18n: I18nContext,
    container: Container,
) -> None:
    """Welcome message."""
    if await state.get_state() in [
        RegistrationStates.verification,
        RegistrationStates.nickname,
    ]:
        if request.from_user:
            await cancel_registration_email_otp(container, state, request.from_user.id)
        # Preserve language across state clear
        lang = await state.get_value("language")
        await state.clear()
        if lang:
            await state.update_data(language=lang)

    text = i18n.get("welcome-text")
    keyboard = welcome_kb.get(i18n)

    await reply_edit.answer(request, text=text, reply_markup=keyboard)


@router.message(StateFilter(None), CommandStart())
async def welcome_in_group(message: Message, i18n: I18nContext) -> None:
    """Reply to /start sent in a group chat."""
    await message.answer(i18n.get("welcome-in-group-text"))
