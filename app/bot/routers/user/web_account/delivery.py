"""At-most-once Telegram attempts for the shared durable web outbox.

A process lost after claiming leaves `sending` for manual reconciliation: Telegram
has no idempotency key, so automatically reclaiming it could duplicate a message.
"""

from datetime import UTC, datetime, timedelta
import re
from typing import Any
from uuid import uuid4

from app.bootstrap import Container

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError, TelegramRetryAfter
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, WebAppInfo
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorCollection, AsyncIOMotorDatabase
from pymongo import ReturnDocument

KINDS = ("app_notice", "issuance_notice", "issuance_paid")
CARDS_URL = "https://app.21id.uz/cards"
PREVIEW_URL = "https://app.21id.uz/issuance-preview.png"


def _safe_text(value: object, limit: int = 3000) -> str | None:
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        return None
    # Never deliver credentials, even if a producer accidentally enqueues them.
    if re.search(
        r"(?i)(bearer\s+|-----BEGIN|"
        r"(?:password|secret|token|otp|api[_ -]?key)\s*[:=]|\b\d{12,19}\b)",
        value,
    ):
        return None
    return value


async def _finish(
    outbox: AsyncIOMotorCollection[dict[str, Any]],
    row: dict[str, Any],
    claim: str,
    status: str,
    **fields: object,
) -> None:
    await outbox.update_one(
        {"_id": row["_id"], "status": "sending", "claim_id": claim},
        {"$set": {"status": status, "updated_at": datetime.now(UTC), **fields}},
    )


async def _app_authorized(
    db: AsyncIOMotorDatabase[dict[str, Any]],
    row: dict[str, Any],
    student: dict[str, Any],
) -> bool:
    app_id, owner, template_id = (
        row.get(key) for key in ("app_id", "owner", "template_id")
    )
    if not isinstance(app_id, str) or not isinstance(owner, (str, ObjectId)):
        return False
    app = await db["web_apps"].find_one(
        {"_id": app_id, "owner": owner, "status": "approved"}
    )
    if not isinstance(template_id, str) or not app:
        return False
    template = await db["web_app_notice_templates"].find_one(
        {
            "_id": template_id,
            "app_id": app_id,
            "owner": owner,
            "status": "approved",
        }
    )
    return student.get("app_invites_opt_in") is True and bool(template)


def _issuance_notice(
    row: dict[str, Any], text: str | None
) -> tuple[str | None, InlineKeyboardMarkup | None]:
    payload = row.get("payload")
    series = row.get("series_id") or (
        payload.get("series_id") if isinstance(payload, dict) else None
    )
    valid_series = isinstance(series, str) and re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",
        series,
    )
    if (
        row.get("url") != CARDS_URL
        or row.get("preview_url") != PREVIEW_URL
        or not valid_series
    ):
        return None, None
    if not text:
        return text, None
    link = f"https://app.21id.uz/physical?series={series}"
    text += f"\n{link}\nSynthetic preview: {PREVIEW_URL}"
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(
                    text="Open application", web_app=WebAppInfo(url=link)
                )
            ]
        ]
    )
    return text, markup


async def _paid_notice(
    db: AsyncIOMotorDatabase[dict[str, Any]], row: dict[str, Any], recipient: object
) -> str | None:
    # Build from the narrow allowlist, never forward payload text or PII.
    order = row.get("order_id")
    name = _safe_text(row.get("student_name"), 200)
    receipt = row.get("receipt_url")
    valid_order = isinstance(order, str) and re.fullmatch(r"[A-Za-z0-9-]{1,80}", order)
    valid_receipt = isinstance(receipt, str) and re.fullmatch(
        r"https://checkout\.multicard\.uz/check/[A-Za-z0-9_-]{1,120}", receipt
    )
    owned = None
    if valid_order:
        owned = await db["web_card_orders"].find_one(
            {"_id": order, "owner": row.get("subject"), "payment_status": "paid"}
        )
    if not (
        name
        and valid_receipt
        and owned
        and isinstance(recipient, int)
        and recipient > 0
    ):
        return None
    return (
        f"Physical card payment confirmed: {' '.join(name.split())}. "
        f"Order {order}.\nhttps://app.21id.uz/admin/cards\n{receipt}"
    )


async def _prepare_delivery(
    container: Container, row: dict[str, Any]
) -> tuple[int, str, InlineKeyboardMarkup | None] | None:
    db = container.mongo.db
    subject = row.get("subject")
    if not isinstance(subject, (str, ObjectId)):
        return None
    student = await db["user"].find_one({"_id": subject, "is_verified": True})
    if not student:
        return None
    recipient = student.get("telegram_id")
    if not isinstance(recipient, int) or recipient <= 0:
        return None
    text = _safe_text(row.get("text"))
    markup = None
    if row["kind"] == "app_notice":
        if not await _app_authorized(db, row, student):
            return None
    elif row["kind"] == "issuance_notice":
        text, markup = _issuance_notice(row, text)
    else:
        recipient = container.admin_id
        text = await _paid_notice(db, row, recipient)
    if not text:
        return None
    return recipient, text, markup


async def _send_delivery(
    container: Container,
    bot: Bot,
    row: dict[str, Any],
    claim: str,
    recipient: int,
    text: str,
    markup: InlineKeyboardMarkup | None,
) -> None:
    outbox = container.mongo.db["web_delivery_outbox"]
    try:
        message = await bot.send_message(
            recipient,
            text=text,
            parse_mode=None,
            protect_content=True,
            reply_markup=markup,
        )
    except TelegramRetryAfter as exc:
        delay = max(1, exc.retry_after)
        await container.redis.set("rl:web-delivery:global", 1, ex=delay)
        await _finish(
            outbox,
            row,
            claim,
            "pending",
            available_at=datetime.now(UTC) + timedelta(seconds=delay),
        )
    except TelegramAPIError:
        # Even an HTTP failure can follow acceptance by Telegram. Do not replay.
        await _finish(outbox, row, claim, "ambiguous")
    except Exception:
        await _finish(outbox, row, claim, "ambiguous")
        raise
    else:
        await _finish(outbox, row, claim, "delivered", message_id=message.message_id)


async def deliver_next(container: Container, bot: Bot) -> None:
    """Claim one supported event atomically; never consume key provisioning jobs."""
    outbox = container.mongo.db["web_delivery_outbox"]
    now = datetime.now(UTC)
    # One global slot per second across all replicas; do not claim while capped.
    if not await container.redis.set("rl:web-delivery:global", 1, nx=True, ex=1):
        return
    claim = str(uuid4())
    row = await outbox.find_one_and_update(
        {
            "kind": {"$in": list(KINDS)},
            "status": "pending",
            "$or": [
                {"available_at": {"$exists": False}},
                {"available_at": {"$lte": now}},
            ],
        },
        {"$set": {"status": "sending", "claim_id": claim, "claimed_at": now}},
        sort=[("created_at", 1)],
        return_document=ReturnDocument.AFTER,
    )
    if not row:
        return
    delivery = await _prepare_delivery(container, row)
    if delivery is None:
        await _finish(outbox, row, claim, "suppressed")
        return
    recipient, text, markup = delivery
    if not await container.redis.set(
        f"rl:web-delivery:recipient:{recipient}", 1, nx=True, ex=20
    ):
        await _finish(
            outbox,
            row,
            claim,
            "pending",
            available_at=now + timedelta(seconds=20),
        )
        return
    await _send_delivery(container, bot, row, claim, recipient, text, markup)
