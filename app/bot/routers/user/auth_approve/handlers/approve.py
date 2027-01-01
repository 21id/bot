import json
from typing import Any, Literal

import sentry_sdk

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.auth_approve.callback import AuthApprove
from app.bot.routers.user.auth_approve.keyboard import push as push_kb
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
    """Handling a number, "Not me" or consent tap on a sign-in push."""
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

    choice = callback_data.choice
    version = state.get("v", 1)
    chosen: int | None = None
    consent: Literal["granted", "denied", "page"] | None = None
    granted: list[str] = []
    if choice in ("a", "d"):
        chosen = state.get("chosen")
        if chosen is None:
            await callback.answer()
            return
        consent = "granted" if choice == "a" else "denied"
        if choice == "a":
            granted = [scope["id"] for scope in state["scopes"]]
    elif choice != "x":
        chosen = int(choice) if choice.isdigit() else None
        if chosen not in state["numbers"]:
            await callback.answer()
            return
        if state.get("mode") == "chat":
            await _ask_consent(callback, callback_data, container, i18n, state, chosen)
            return
        if state.get("mode") == "page":
            consent = "page"

    # Second taps are ignored
    ttl = await redis.ttl(push_key(callback_data.attempt_id))
    first = await redis.set(
        done_key(callback_data.attempt_id), "tapped", nx=True, ex=max(1, ttl)
    )
    if not first:
        await callback.answer()
        return

    try:
        await container.auth_channel.emit(
            callback_data.attempt_id,
            AuthOutcome.NOT_ME if choice == "x" else AuthOutcome.CHOSEN,
            chosen,
            version=version,
            consent=consent,
            granted_scopes=granted,
        )
    except Exception:
        # Release the single-tap lock so the student can tap again
        await redis.delete(done_key(callback_data.attempt_id))
        raise

    if choice == "x":
        key = "auth-push-rejected"
    else:
        key = {
            "granted": "auth-push-granted",
            "denied": "auth-push-denied",
            "page": "auth-push-page",
            None: "auth-push-answered",
        }[consent]
    if subject:
        await container.communities.log_student_event(
            subject, "auth_push", "rejected" if choice == "x" else "answered"
        )
    if state.get("action"):
        # An action of their own in the portal or CLI, not a sign-in to an app
        key = "auth-confirm-rejected" if choice == "x" else "auth-confirm-answered"
        text = i18n.get(key, action=i18n.get(state["action"]))
    else:
        text = i18n.get(key, client_name=state["client"])
    await _finish(callback, text)


async def _ask_consent(
    callback: CallbackQuery,
    callback_data: AuthApprove,
    container: Container,
    i18n: I18nContext,
    state: dict[str, Any],
    chosen: int,
) -> None:
    """Keep the tapped number and ask for permission before publishing anything."""
    redis = container.redis
    attempt_id = callback_data.attempt_id
    ttl = await redis.ttl(push_key(attempt_id))
    pick = f"aa:pick:{attempt_id}"
    if not await redis.set(pick, chosen, nx=True, ex=max(1, ttl)):
        await callback.answer()
        return
    await redis.set(
        push_key(attempt_id), json.dumps({**state, "chosen": chosen}), keepttl=True
    )
    if not isinstance(callback.message, Message):
        await callback.answer()
        return
    text = i18n.get(
        "auth-push-confirm",
        client_name=state["client"],
        list="\n".join(f"• {scope['title']}" for scope in state["scopes"]),
    )
    try:
        await callback.message.edit_text(
            text=text, reply_markup=push_kb.consent(i18n, attempt_id)
        )
        await callback.answer()
    except TelegramAPIError as e:
        sentry_sdk.capture_exception(e)
        # The buttons are unchanged: let the student tap the number again
        await redis.delete(pick)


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
