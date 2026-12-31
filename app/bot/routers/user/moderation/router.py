"""Approve and Reject under a queued message."""

from datetime import UTC, datetime

import sentry_sdk

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.moderation.callback import (
    ModerationDecision,
    RevisionDecision,
)

from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import or_f
from aiogram.types import CallbackQuery, Message

router = Router(name="moderation")


@router.callback_query(
    F.message.chat.type == "private",
    or_f(RevisionDecision.filter(), ModerationDecision.filter()),
)
async def decide(
    callback: CallbackQuery,
    callback_data: RevisionDecision | ModerationDecision,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Record the decision once; only the moderator is listened to."""
    if callback.from_user.id != container.moderation_admin_id:
        await callback.answer()
        return
    messages = container.mongo.db["moderated_messages"]
    pending = {"_id": callback_data.message_id, "status": "pending"}
    shown = getattr(callback_data, "revision", 0)
    result = await messages.update_one(
        # A message nobody has edited may carry no revision at all
        {**pending, "revision": shown or {"$in": [0, None]}},
        {
            "$set": {
                "status": callback_data.decision,
                "decided_at": datetime.now(UTC),
                "decided_by": callback.from_user.id,
            }
        },
    )
    if not result.modified_count:
        key = "changed" if await messages.find_one(pending) else "already-decided"
        await callback.answer(i18n.get(f"moderation-{key}"), show_alert=True)
        return
    outcome = i18n.get(f"moderation-{callback_data.decision}")
    await callback.answer(outcome)
    if isinstance(callback.message, Message):
        try:
            text = f"{callback.message.html_text}\n\n{outcome}"
            # A card with an image carries its text as the photo's caption
            if callback.message.photo:
                await callback.message.edit_caption(caption=text, parse_mode="HTML")
            else:
                await callback.message.edit_text(text, parse_mode="HTML")
        except TelegramAPIError as e:
            sentry_sdk.capture_exception(e)
