from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.web_account.callback import TestInviteAnswer
from app.bot.routers.user.web_account.router import router

from aiogram import F
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message
import sentry_sdk


@router.callback_query(F.message.chat.type == "private", TestInviteAnswer.filter())
async def answer_test_invite(
    callback: CallbackQuery,
    callback_data: TestInviteAnswer,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Record the intended student's decision on the app test invitation."""
    if not await container.web_accounts.answer_test_invite(
        callback_data.invite_id, callback.from_user.id, callback_data.decision
    ):
        await callback.answer(i18n.get("web-test-invite-unavailable"), show_alert=True)
        return

    text = i18n.get(f"web-test-invite-{callback_data.decision}")
    await callback.answer(text, show_alert=True)
    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_reply_markup(reply_markup=None)
        except TelegramAPIError:
            sentry_sdk.capture_message("Could not remove answered test invite buttons")
