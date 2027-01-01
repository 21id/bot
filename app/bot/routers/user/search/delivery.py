"""Delivery of peer actions created by bot buttons and by the web."""

from datetime import datetime, UTC
from typing import Any
import uuid

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.search import keyboard as peer_kb
from app.bot.routers.user.search.card import contact_lines
from app.domain.notification.service import ActionKind
from app.domain.user.user import User

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramForbiddenError,
    TelegramRetryAfter,
)

# Stored as ``error_code``; blocks and mutes share one so blocking stays private
RESULT_KEYS = {
    "delivered": "peer-result-delivered",
    "self": "peer-result-self",
    "target_unavailable": "peer-result-not-found",
    "sender_paused": "peer-result-sender-paused",
    "unavailable": "peer-result-unavailable",
    "rate_limited": "rate-limited",
    "unreachable": "peer-result-unreachable",
    "daily_limit": "peer-result-daily-limit",
    "queued": "peer-result-queued",
}
# One queued send per second; a flood wait holds the key for its full length
PACE_KEY = "rl:peer-delivery:global"
FLOOD = "flood"


async def _refusal(
    container: Container, sender: User | None, recipient: User | None
) -> str | None:
    """Return why this pair may not exchange a message right now."""
    service = container.notification_service
    if not sender or not sender.is_verified:
        return "sender_paused"
    if not recipient or not recipient.is_verified:
        return "target_unavailable"
    if recipient.id == sender.id:
        return "self"

    now = datetime.now(UTC)
    paused_until = sender.notification_send_paused_until
    if (paused_until and paused_until > now) or await service.is_paused(str(sender.id)):
        return "sender_paused"
    muted_until = recipient.notification_receive_paused_until
    if (muted_until and muted_until > now) or await service.is_blocked(
        str(recipient.id), str(sender.id)
    ):
        return "unavailable"
    if not recipient.telegram_id or await service.bot_blocked(str(recipient.id)):
        return "unreachable"
    return None


async def _compose(
    container: Container,
    action: dict[str, Any],
    sender: User,
    recipient: User,
    i18n: I18nContext,
) -> str:
    """Write the message, with only the contacts the recipient may see."""
    service = container.notification_service
    kind = action["kind"]
    if sender.is_staff:
        # Staff have neither: the same places name the team and the role
        wave, campus = "21ID", i18n.get(f"staff-{sender.account_type}")
    else:
        wave = sender.wave_name or "-"
        campus = sender.campus.short_name if sender.campus else "-"
    lines = [
        i18n.get(
            f"peer-{kind.replace('_', '-')}",
            sender=sender.nickname,
            wave=wave,
            campus=campus,
        )
    ]
    community_id = action.get("community_id")
    if community_id and community_id in sender.communities:
        title = await service.community_title(community_id)
        if title:
            lines.append(i18n.get("peer-community", community=title))
    visibility = await service.visibility(
        str(recipient.id), sender, explicit_share=kind == "share_contact"
    )
    lines.extend(contact_lines(visibility.contacts) or [i18n.get("peer-no-contacts")])
    return "\n".join(lines)


async def _send(
    container: Container, bot: Bot, action: dict[str, Any]
) -> tuple[str, int]:
    """Check the rules and send; return the outcome and seconds to wait."""
    service = container.notification_service
    users = container.user_service
    sender = await users.get_by_id(str(action["from_user_id"]))
    recipient = await users.get_by_id(str(action["to_user_id"]))
    refusal = await _refusal(container, sender, recipient)
    if refusal:
        return refusal, 0
    assert sender and recipient and recipient.telegram_id

    if await container.redis.get(PACE_KEY) == FLOOD:
        return "queued", max(1, await container.redis.ttl(PACE_KEY))

    kind = action["kind"]
    rl_key = f"rl:{kind}:{sender.id}:{recipient.id}"
    if not await container.redis.set(rl_key, 1, nx=True, ex=300):
        return "rate_limited", max(1, await container.redis.ttl(rl_key))

    i18n = container.i18n_core.get_context(recipient.language or "en")
    text = await _compose(container, action, sender, recipient, i18n)

    try:
        await bot.send_message(
            recipient.telegram_id,
            text,
            reply_markup=peer_kb.notification(i18n, sender.nickname, action["_id"]),
        )
    except TelegramRetryAfter as e:
        await container.redis.delete(rl_key)
        delay = max(1, e.retry_after)
        await container.redis.set(PACE_KEY, FLOOD, ex=delay)
        return "queued", delay
    except TelegramForbiddenError:
        await service.set_bot_blocked(recipient.telegram_id, True)
        return "unreachable", 0
    except TelegramAPIError:
        return "unreachable", 0
    return "delivered", 0


async def deliver(
    container: Container, bot: Bot, action: dict[str, Any]
) -> tuple[str, int]:
    """Deliver one claimed action and record how it went."""
    service = container.notification_service
    try:
        outcome, seconds = await _send(container, bot, action)
    except Exception:
        await service.finish(action["_id"], "failed", "internal")
        raise
    if outcome == "queued":
        await service.requeue(action["_id"])
    elif outcome == "delivered":
        await service.finish(action["_id"], "done", None)
    else:
        await service.finish(action["_id"], "failed", outcome)
    return outcome, seconds


async def ask(
    container: Container,
    bot: Bot,
    kind: ActionKind,
    sender: User,
    recipient: User,
    community_id: str | None = None,
    action_id: str | None = None,
) -> tuple[str, int] | None:
    """Record and deliver an action from a bot button; None for a repeat."""
    # Reserve before counting, so concurrent presses cannot share the last slot.
    # The row itself is counted once inserted, together with the web's rows.
    quota_key = f"rl:peer-quota:{sender.id}"
    async with container.redis.pipeline() as pipe:
        reserved, _ = await pipe.incr(quota_key).expire(quota_key, 60).execute()
    try:
        if await container.notification_service.over_daily_limit(
            str(sender.id), reserved
        ):
            return "daily_limit", 0
        action = await container.notification_service.create(
            action_id or str(uuid.uuid4()),
            kind,
            str(sender.id),
            str(recipient.id),
            community_id,
        )
    finally:
        await container.redis.decr(quota_key)
    if action is None:
        return None
    return await deliver(container, bot, action)


async def deliver_pending(container: Container, bot: Bot) -> None:
    """Send the next action queued by the web or by a flood wait."""
    if not await container.redis.set(PACE_KEY, 1, nx=True, ex=1):
        return
    action = await container.notification_service.claim()
    if action is not None:
        await deliver(container, bot, action)
