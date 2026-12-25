from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.feedback.callback import ReviewSuggestion
from app.bot.routers.user.feedback.delivery import send_result
from app.bot.routers.user.feedback.router import admin
from app.bot.routers.user.feedback.states import FeedbackAdminStates
from app.domain.community.suggestions import REASON_LIMIT, Suggestions
from app.domain.user.user import User

from aiogram import Bot, F
from aiogram.filters import StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message


@admin.callback_query(ReviewSuggestion.filter())
async def review(
    callback: CallbackQuery,
    callback_data: ReviewSuggestion,
    container: Container,
    state: FSMContext,
    bot: Bot,
    i18n: I18nContext,
    db_user: User | None = None,
) -> None:
    """Approve at once, or ask why the suggestion is rejected."""
    if callback.message is None:
        await callback.answer()
        return
    if not callback_data.approve:
        await callback.answer()
        await state.set_state(FeedbackAdminStates.reject_reason)
        await state.update_data(reject_id=callback_data.id)
        await callback.message.answer(i18n.get("admin-suggest-reason-prompt"))
        return

    reviewer = db_user.id if db_user else None
    suggestions = Suggestions(container.mongo.db)
    if not await suggestions.decide(callback_data.id, "approved", reviewer):
        await callback.answer(i18n.get("admin-suggest-reviewed"), show_alert=True)
        return

    await callback.answer()
    outcome = await send_result(container, bot, callback_data.id)
    key = "admin-suggest-unreachable" if outcome == "blocked" else "admin-suggest-saved"
    await callback.message.answer(i18n.get(key))


@admin.message(
    StateFilter(FeedbackAdminStates.reject_reason), F.text & ~F.text.startswith("/")
)
async def reject(
    message: Message,
    container: Container,
    state: FSMContext,
    bot: Bot,
    i18n: I18nContext,
    db_user: User | None = None,
) -> None:
    """Reject with the reason the author will see."""
    reason = message.text.strip()
    if not reason or len(reason) > REASON_LIMIT:
        await message.answer(i18n.get("help-too-long", limit=REASON_LIMIT))
        return

    suggestion_id = await state.get_value("reject_id")
    await state.set_state(None)
    reviewer = db_user.id if db_user else None
    suggestions = Suggestions(container.mongo.db)
    if not await suggestions.decide(suggestion_id, "rejected", reviewer, reason):
        await message.answer(i18n.get("admin-suggest-reviewed"))
        return

    outcome = await send_result(container, bot, suggestion_id)
    key = "admin-suggest-unreachable" if outcome == "blocked" else "admin-suggest-saved"
    await message.answer(i18n.get(key))
