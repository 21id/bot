"""Approve and Reject under a queued message."""

from datetime import UTC, datetime

import sentry_sdk

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.moderation.callback import ModerationDecision

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message

router = Router(name="moderation")


@router.callback_query(F.message.chat.type == "private", ModerationDecision.filter())
async def decide(
    callback: CallbackQuery,
    callback_data: ModerationDecision,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Record the decision once; only the moderator is listened to."""
    if callback.from_user.id != container.moderation_admin_id:
        await callback.answer()
        return
    result = await container.mongo.db["moderated_messages"].update_one(
        {"_id": callback_data.message_id, "status": "pending"},
        {
            "$set": {
                "status": callback_data.decision,
                "decided_at": datetime.now(UTC),
                "decided_by": callback.from_user.id,
            }
        },
    )
    if not result.modified_count:
        await callback.answer(i18n.get("moderation-already-decided"), show_alert=True)
        return
    outcome = i18n.get(f"moderation-{callback_data.decision}")
    await callback.answer(outcome)
    if isinstance(callback.message, Message):
        try:
            await callback.message.edit_text(
                f"{callback.message.html_text}\n\n{outcome}", parse_mode="HTML"
            )
        except TelegramAPIError as e:
            sentry_sdk.capture_exception(e)
