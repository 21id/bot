import json

import sentry_sdk

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.auth_approve.callback import AuthApprove
from app.bot.routers.user.auth_approve.router import router
from app.domain.auth_request.models import AuthOutcome
from app.infrastructure.auth_channel.channel import done_key, push_key

from aiogram.exceptions import TelegramAPIError
from aiogram.types import CallbackQuery, Message


@router.callback_query(AuthApprove.filter())
async def approve(  # noqa: C901
    callback: CallbackQuery,
    callback_data: AuthApprove,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Handling a number tap or "Not me" on a sign-in push."""
    redis = container.redis
    raw = await redis.get(push_key(callback_data.attempt_id))

    # State is gone with its TTL - request expired
    if raw is None:
        await _finish(callback, i18n.get("auth-push-expired-generic"))
        return

    state = json.loads(raw)
    if callback.from_user.id != state["tg"]:
        await callback.answer()
        return

    subject = state.get("subject")
    if subject:
        attempt = await container.communities.get_auth_attempt(callback_data.attempt_id)
        if attempt and (
            attempt.get("status") != "pending"
            or await container.communities.student_cancelled(
                subject, "auth", attempt["created_at"]
            )
        ):
            await _finish(callback, i18n.get("auth-push-expired-generic"))
            return

    is_not_me = callback_data.choice == "x"
    chosen = int(callback_data.choice) if callback_data.choice.isdigit() else None
    if not is_not_me and chosen not in state["numbers"]:
        await callback.answer()
        return

    # Second taps are ignored
    ttl = await redis.ttl(push_key(callback_data.attempt_id))
    first = await redis.set(
        done_key(callback_data.attempt_id), "tapped", nx=True, ex=max(1, ttl)
    )
    if not first:
        await callback.answer()
        return

    try:
        if is_not_me:
            await container.auth_channel.emit(
                callback_data.attempt_id, AuthOutcome.NOT_ME
            )
            text = i18n.get("auth-push-rejected", client_name=state["client"])
        else:
            await container.auth_channel.emit(
                callback_data.attempt_id, AuthOutcome.CHOSEN, chosen
            )
            text = i18n.get("auth-push-answered", client_name=state["client"])
    except Exception:
        # Release the single-tap lock so the student can tap again
        await redis.delete(done_key(callback_data.attempt_id))
        raise

    if subject:
        await container.communities.log_student_event(
            subject, "auth_push", "rejected" if is_not_me else "answered"
        )
    await _finish(callback, text)


async def _finish(callback: CallbackQuery, text: str) -> None:
    """Edit the push message to its final state without buttons."""
    if not isinstance(callback.message, Message):
        await callback.answer()
        return
    try:
        await callback.message.edit_text(text=text, reply_markup=None)
        await callback.answer()
    except TelegramAPIError as e:
        sentry_sdk.capture_exception(e)
