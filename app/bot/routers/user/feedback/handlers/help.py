from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.feedback import keyboards as feedback_kb
from app.bot.routers.user.feedback.callback import CancelFeedback, HelpReply, StartHelp
from app.bot.routers.user.feedback.delivery import admin_i18n, send
from app.bot.routers.user.feedback.router import admin, student
from app.bot.routers.user.feedback.states import FeedbackAdminStates, HelpStates
from app.bot.utilities import reply_edit
from app.domain.user.user import User

import sentry_sdk
from aiogram import Bot, F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

QUESTIONS_PER_HOUR = 3
QUESTION_LIMIT = 3000
REPLY_LIMIT = 3500


@student.message(Command("help"))
@student.callback_query(StartHelp.filter())
async def start_help(
    request: Message | CallbackQuery, state: FSMContext, i18n: I18nContext
) -> None:
    """Ask for the question."""
    if isinstance(request, CallbackQuery):
        await request.answer()
    await state.set_state(HelpStates.question)
    await reply_edit.answer(
        request, text=i18n.get("help-prompt"), reply_markup=feedback_kb.cancel(i18n)
    )


@student.callback_query(CancelFeedback.filter())
async def cancel(callback: CallbackQuery, state: FSMContext, i18n: I18nContext) -> None:
    """Leave a form."""
    await callback.answer()
    await state.set_state(None)
    if isinstance(callback.message, Message):
        await callback.message.edit_text(
            i18n.get("feedback-cancelled"), reply_markup=feedback_kb.back(i18n)
        )


@student.message(StateFilter(HelpStates.question), F.text & ~F.text.startswith("/"))
async def question(
    message: Message,
    container: Container,
    state: FSMContext,
    bot: Bot,
    i18n: I18nContext,
    db_user: User | None = None,
) -> None:
    """Forward the question to the administrator."""
    if len(message.text) > QUESTION_LIMIT:
        await message.answer(i18n.get("help-too-long", limit=QUESTION_LIMIT))
        return

    sender = message.from_user
    if sender is None:
        return
    key = f"help:rate:{sender.id}"
    await container.redis.set(key, 0, ex=3600, nx=True)
    if await container.redis.incr(key) > QUESTIONS_PER_HOUR:
        await state.set_state(None)
        await message.answer(i18n.get("help-limit"))
        return

    who = [f"@{sender.username}" if sender.username else sender.full_name]
    if db_user:
        who.insert(0, db_user.nickname)
    admin_texts = await admin_i18n(container)
    try:
        await bot.send_message(
            container.admin_id,
            admin_texts.get(
                "admin-help-new", sender=" · ".join(who), text=message.text
            ),
            reply_markup=feedback_kb.reply(admin_texts, sender.id, i18n.locale),
        )
    except TelegramAPIError as e:
        sentry_sdk.capture_exception(e)
        await message.answer(i18n.get("help-failed"))
        return

    await state.set_state(None)
    await message.answer(i18n.get("help-sent"), reply_markup=feedback_kb.back(i18n))


@admin.callback_query(HelpReply.filter())
async def start_reply(
    callback: CallbackQuery,
    callback_data: HelpReply,
    state: FSMContext,
    i18n: I18nContext,
) -> None:
    """Ask the administrator for the answer."""
    await callback.answer()
    if callback.message is None:
        return
    await state.set_state(FeedbackAdminStates.help_reply)
    await state.update_data(
        help_user=callback_data.user_id, help_lang=callback_data.lang
    )
    await callback.message.answer(i18n.get("admin-help-reply-prompt"))


@admin.message(
    StateFilter(FeedbackAdminStates.help_reply), F.text & ~F.text.startswith("/")
)
async def deliver_reply(
    message: Message,
    container: Container,
    state: FSMContext,
    bot: Bot,
    i18n: I18nContext,
) -> None:
    """Send the answer to the student in their language."""
    if len(message.text) > REPLY_LIMIT:
        await message.answer(i18n.get("help-too-long", limit=REPLY_LIMIT))
        return

    data = await state.get_data()
    user = await container.user_service.get_by_telegram_id(data["help_user"])
    lang = (user and user.language) or data["help_lang"]
    text = container.i18n_core.get_context(lang).get("help-reply", text=message.text)
    outcome = await send(container, bot, data["help_user"], text)
    # A temporary failure keeps the state, so the admin can simply resend
    if outcome != "failed":
        await state.set_state(None)
    await message.answer(i18n.get(f"admin-help-{outcome}"))
