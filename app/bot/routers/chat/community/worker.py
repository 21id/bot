import asyncio
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any, Awaitable, Callable

import sentry_sdk

from app.bootstrap import Container
from app.bot.routers.chat.community.identity import render_id_post
from app.bot.routers.chat.community import captcha
from app.bot.routers.chat.community.join_links import poll_links, revoke_links
from app.bot.routers.chat.community.warnings import add_warning
from app.bot.routers.chat.community.router import (
    moderation_permission,
    sync_telegram_managers,
)
from app.bot.workers import broadcasts, student_sync
from app.domain.chat.chat import Chat
from app.domain.user.user import User

from bson import ObjectId

from aiogram import Bot
from aiogram.enums import ChatMemberStatus, ParseMode
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import ChatMemberAdministrator, ChatMemberOwner, ChatPermissions

ADMIN_PERMISSIONS = {
    "can_manage_chat",
    "can_delete_messages",
    "can_manage_video_chats",
    "can_restrict_members",
    "can_promote_members",
    "can_change_info",
    "can_invite_users",
    "can_pin_messages",
    "can_manage_topics",
    "can_post_stories",
    "can_edit_stories",
    "can_delete_stories",
    "is_anonymous",
}


class JobRejected(ValueError):
    """A queued request failed validation before its external side effect."""


async def run(container: Container, bot: Bot) -> None:
    """Run independent queue consumers alongside Telegram polling."""
    await asyncio.gather(
        _poll(container, bot, "community_moderation", _moderate),
        _poll(container, bot, "community_announcement", _announce),
        _poll(container, bot, "community_id_refresh", _refresh),
        _poll(container, bot, "student_cancellations", _cancel),
        poll_links(container, bot),
        revoke_links(container, bot),
        captcha.sweep(container, bot),
        _sync_history(container),
        _sync_managers(container, bot),
        student_sync.run(container),
        broadcasts.run(container, bot),
    )


async def _sync_history(container: Container) -> None:
    while True:
        try:
            await container.communities.sync_membership_events()
        except Exception as e:
            sentry_sdk.capture_exception(e)
        await asyncio.sleep(3)


async def _sync_managers(container: Container, bot: Bot) -> None:
    while True:
        try:
            async for chat in container.chat_service.get_all():
                if chat.is_configured and chat.telegram_active:
                    await sync_telegram_managers(container, bot, chat.chat_id)
                    await asyncio.sleep(1)
        except Exception as e:
            sentry_sdk.capture_exception(e)
        await asyncio.sleep(1800)


async def _poll(  # noqa: C901
    container: Container,
    bot: Bot,
    queue: str,
    execute: Callable[[Container, Bot, dict[str, Any]], Awaitable[dict[str, Any]]],
) -> None:
    while True:
        try:
            job = await container.communities.claim(queue)
            if job is None:
                await asyncio.sleep(3)
                continue
            try:
                result = await execute(container, bot, job)
            except JobRejected as e:
                await container.communities.finish(queue, job, "failed", error=str(e))
            except TelegramAPIError:
                await container.communities.finish(
                    queue, job, "failed", error="telegram_rejected"
                )
            except Exception:
                sentry_sdk.add_breadcrumb(
                    message=f"{queue} job failed", level="warning"
                )
                await container.communities.finish(
                    queue, job, "failed", error="processing_failed"
                )
            else:
                await container.communities.finish(queue, job, "done", **result)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            await asyncio.sleep(3)


async def _authorized_chat(  # noqa: C901
    container: Container, bot: Bot, job: dict[str, Any], action: str
) -> Chat:
    chat = await container.chat_service.get_by_community_id(job["community_id"])
    if (
        not chat
        or not chat.is_configured
        or not chat.telegram_active
        or not chat.community_id
    ):
        raise JobRejected("community_unavailable")
    if job.get("actor_is_admin") is True:
        return chat

    actor_id = str(job.get("actor_id"))
    actor = await container.user_service.get_by_id(actor_id)
    if not actor or not actor.is_verified:
        raise JobRejected("manager_required")
    # Ownership can move in Telegram, so it is only ever taken from a live check
    if actor_id in {str(uid) for uid in chat.manager_ids}:
        return chat
    if actor.telegram_id is not None:
        member = await bot.get_chat_member(chat.chat_id, actor.telegram_id)
        if isinstance(member, ChatMemberOwner):
            return chat
        if isinstance(member, ChatMemberAdministrator) and moderation_permission(
            member, action
        ):
            if action != "promote" or all(
                getattr(member, permission, False)
                for permission in (job.get("permissions") or [])
            ):
                return chat
    raise JobRejected("manager_required")


async def _moderate(
    container: Container, bot: Bot, job: dict[str, Any]
) -> dict[str, Any]:
    action = job.get("action")
    if action not in {"warn", "ban", "mute", "unban", "unmute", "promote", "demote"}:
        raise JobRejected("unsupported_action")
    chat = await _authorized_chat(container, bot, job, action)
    user = await container.user_service.get_by_id(str(job["user_id"]))
    if not user or not user.is_verified or user.telegram_id is None:
        raise JobRejected("target_unavailable")
    if str(user.id) == str(chat.owner_id) or str(user.id) == str(job.get("actor_id")):
        raise JobRejected("target_protected")

    member = await bot.get_chat_member(chat.chat_id, user.telegram_id)
    if isinstance(member, ChatMemberOwner) or (
        isinstance(member, ChatMemberAdministrator)
        and (action not in {"promote", "demote"} or not member.can_be_edited)
    ):
        raise JobRejected("target_protected")

    if action == "warn":
        await _warn(container, bot, chat, member.status, user, job)
    else:
        await _apply_moderation(bot, chat.chat_id, user.telegram_id, action, job)
    return {}


async def _warn(
    container: Container,
    bot: Bot,
    chat: Chat,
    status: str,
    user: User,
    job: dict[str, Any],
) -> None:
    """Tell the student, then count the warning against the chat's limit."""
    if status not in (ChatMemberStatus.MEMBER, ChatMemberStatus.RESTRICTED):
        raise JobRejected("target_unavailable")
    if user.telegram_id is None:
        raise JobRejected("target_unavailable")
    if not await container.redis.set(
        f"rl:community-warn:{chat.chat_id}:{user.telegram_id}", 1, nx=True, ex=60
    ):
        raise JobRejected("rate_limited")
    _, _, applied = await add_warning(
        container,
        bot,
        chat,
        user.telegram_id,
        str(job.get("actor_id")),
        None,
        job.get("reason") or "",
    )
    i18n = container.i18n_core.get_context(user.language or "en")
    # Blocking the bot must not avoid the warning
    with suppress(TelegramForbiddenError):
        await bot.send_message(
            user.telegram_id,
            i18n.get(
                "community-warn",
                title=chat.title or "-",
                reason=job.get("reason") or "—",
            ),
        )
    if not applied:
        raise JobRejected("telegram_rejected")


async def _apply_moderation(
    bot: Bot, chat_id: int, telegram_id: int, action: str, job: dict[str, Any]
) -> None:
    duration = job.get("duration_seconds")
    until = None
    if action in {"ban", "mute"} and duration is not None:
        if type(duration) is not int or not 35 <= duration <= 365 * 86400:
            raise JobRejected("invalid_duration")
        until = job["created_at"] + timedelta(seconds=duration)
        if until < datetime.now(UTC) + timedelta(seconds=30):
            raise JobRejected("duration_elapsed")

    match action:
        case "ban":
            await bot.ban_chat_member(chat_id, telegram_id, until_date=until)
        case "unban":
            await bot.unban_chat_member(chat_id, telegram_id, only_if_banned=True)
        case "mute" | "unmute":
            permissions = ChatPermissions.model_validate(
                {field: action == "unmute" for field in ChatPermissions.model_fields}
            )
            await bot.restrict_chat_member(
                chat_id,
                telegram_id,
                permissions,
                use_independent_chat_permissions=True,
                until_date=until,
            )
        case "promote" | "demote":
            selected = job.get("permissions") if action == "promote" else []
            if (
                not isinstance(selected, list)
                or any(
                    not isinstance(right, str) or right not in ADMIN_PERMISSIONS
                    for right in selected
                )
                or (action == "promote" and not selected)
            ):
                raise JobRejected("invalid_permissions")
            await bot.promote_chat_member(
                chat_id,
                telegram_id,
                **{field: field in selected for field in ADMIN_PERMISSIONS},
            )


async def _announce(  # noqa: C901
    container: Container, bot: Bot, job: dict[str, Any]
) -> dict[str, Any]:
    queue = "community_announcement"
    await _authorized_chat(container, bot, job, "announce")
    audience = job.get("audience")
    text = job.get("text")
    if (
        audience not in {"current", "former"}
        or not isinstance(text, str)
        or not 0 < len(text) <= 4096
    ):
        raise JobRejected("invalid_announcement")
    former = audience == "former"
    recipients = []
    async for row in container.communities.audience(job["community_id"], former):
        user = await container.user_service.get_by_id(str(row["user_id"]))
        if user and user.is_verified and user.telegram_id is not None:
            recipients.append(row["user_id"])
    if (
        type(job.get("confirmed_count")) is not int
        or len(recipients) != job["confirmed_count"]
    ):
        raise JobRejected("audience_changed")
    recorded = job.get("recipient_ids")
    if recorded is not None:
        if not isinstance(recorded, list) or set(recorded) != set(recipients):
            raise JobRejected("audience_changed")

    for user_id in recipients:
        if not await container.communities.renew(queue, job):
            raise JobRejected("claim_expired")
        await _authorized_chat(container, bot, job, "announce")
        if not await container.communities.eligible_recipient(
            job["community_id"], user_id, former
        ):
            continue
        user = await container.user_service.get_by_id(str(user_id))
        if not user or not user.is_verified or user.telegram_id is None:
            continue
        if not await container.communities.reserve_delivery(job["_id"], user_id):
            continue
        await _send_announcement(container, bot, job, user_id, user.telegram_id, text)
    sent, failed = await container.communities.announcement_counts(job["_id"])
    return {"sent_count": sent, "failed_count": failed}


async def _send_announcement(
    container: Container,
    bot: Bot,
    job: dict[str, Any],
    user_id: ObjectId,
    telegram_id: int,
    text: str,
) -> None:
    while not await container.redis.set(
        "rl:community-announcement-send", 1, nx=True, ex=1
    ):
        await asyncio.sleep(1)
    delivered = False
    try:
        await bot.send_message(telegram_id, text)
        delivered = True
    except TelegramRetryAfter as e:
        await asyncio.sleep(min(e.retry_after, 60))
        try:
            await bot.send_message(telegram_id, text)
            delivered = True
        except TelegramAPIError:
            pass
    except TelegramAPIError:
        pass
    await container.communities.finish_delivery(job["_id"], user_id, delivered)


async def _refresh(
    container: Container, bot: Bot, job: dict[str, Any]
) -> dict[str, Any]:
    user = await container.user_service.get_by_id(str(job["_id"]))
    if not user:
        raise JobRejected("target_unavailable")
    i18n = container.i18n_core.get_context(user.language or "en")
    text, keyboard = await render_id_post(container, bot, user, i18n)
    failed = 0
    async for post in container.communities.id_posts(job["_id"]):
        if not await container.communities.renew("community_id_refresh", job):
            raise JobRejected("claim_expired")
        try:
            await bot.edit_message_text(
                chat_id=post["chat_id"],
                message_id=post["message_id"],
                text=text,
                parse_mode=ParseMode.HTML,
                reply_markup=keyboard,
            )
        except TelegramBadRequest as e:
            if "message is not modified" not in e.message.lower():
                failed += 1
        except TelegramAPIError:
            failed += 1
    return {"failed_count": failed}


async def _cancel(
    container: Container, bot: Bot, job: dict[str, Any]
) -> dict[str, Any]:
    kind = job.get("kind")
    if kind not in {"auth", "migration"}:
        raise JobRejected("unsupported_cancellation")
    if kind == "migration":
        async for pending in container.communities.pending_migrations(
            job["subject"], job["created_at"]
        ):
            if ":menu:" not in pending["_id"]:
                await container.verification_service.cancel_migration_before(
                    str(pending["_id"]), job["created_at"]
                )
            await container.communities.migration_finished(
                pending["_id"], "cancelled", job["created_at"]
            )
    await container.communities.log_student_event(
        str(job["subject"]), kind, "cancelled"
    )
    return {}
