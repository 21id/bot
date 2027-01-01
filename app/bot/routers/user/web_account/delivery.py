"""At-most-once Telegram attempts for the shared durable web outbox.

A process lost after claiming leaves `sending` for manual reconciliation: Telegram
has no idempotency key, so automatically reclaiming it could duplicate a message.
"""

from datetime import UTC, datetime, timedelta
import re
from typing import Any, Literal
from uuid import uuid4

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.search import keyboard as peer_kb
from app.bot.routers.user.registration.keyboards.student_deeplink import WEB_URL
from app.bot.workers import broadcasts
from app.domain.notification.service import accepts_app_messages

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    WebAppInfo,
)
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument

KINDS = (
    "app_notice",
    "card_series",
    "issuance_notice",  # card_series rows queued by the previous release
    "issuance_paid",
    "card_order",
    "delegated_message",
    "signin_notice",
    "admin_change",
    "app_quota",
)
# Sent by apps, so the student can turn them off
APP_KINDS = ("app_notice", "delegated_message")
# Identity data and sign-in methods an administrator can change
ADMIN_CHANGES = (
    "name",
    "surname",
    "phone",
    "language",
    "photo",
    "sessions",
    "passkey",
    "id_card",
    "face",
)
SECURITY_URL = f"{WEB_URL}/security"
# Outbox status -> delegated_messages status
MESSAGE_STATUS = {
    "delivered": "done",
    "suppressed": "failed",
    "ambiguous": "failed",
    "pending": "pending",
}

Delivery = tuple[int, str, InlineKeyboardMarkup | None]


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


async def _message_status(
    db: AsyncIOMotorDatabase[dict[str, Any]], row: dict[str, Any], status: str
) -> None:
    if row["kind"] == "delegated_message":
        await db["delegated_messages"].update_one(
            {"_id": row.get("message_id")}, {"$set": {"status": status}}
        )


async def _finish(
    db: AsyncIOMotorDatabase[dict[str, Any]],
    row: dict[str, Any],
    claim: str,
    status: str,
    *,
    message_status: str | None = None,
    **fields: object,
) -> None:
    await db["web_delivery_outbox"].update_one(
        {"_id": row["_id"], "status": "sending", "claim_id": claim},
        {"$set": {"status": status, "updated_at": datetime.now(UTC), **fields}},
    )
    await _message_status(db, row, message_status or MESSAGE_STATUS[status])


async def _app_authorized(
    db: AsyncIOMotorDatabase[dict[str, Any]], row: dict[str, Any]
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
    return bool(template)


def _one_line(value: object) -> str | None:
    """Make typed text plain: no line breaks and no hidden or reordering characters."""
    text = "".join(c if c.isprintable() else " " for c in str(value or ""))
    return _safe_text(" ".join(text.split()), 240)


async def _card_series(
    db: AsyncIOMotorDatabase[dict[str, Any]], row: dict[str, Any], i18n: I18nContext
) -> tuple[str, InlineKeyboardMarkup] | None:
    """Announce a card series, unless ordering has closed in the meantime."""
    key = row.get("series_id") or (row.get("payload") or {}).get("series_id")
    series = await db["web_issuance_series"].find_one({"_id": key})
    if (
        not series
        or series.get("closed_at")
        or series["details_deadline"] <= datetime.now(UTC)
    ):
        return None
    text = i18n.get("card-series-open", name=_one_line(series["name"]) or "21ID")
    link = f"{WEB_URL}/physical?series={key}"
    button = InlineKeyboardButton(
        text=i18n.get("btn-open-application"), web_app=WebAppInfo(url=link)
    )
    return f"{text}\n{link}", InlineKeyboardMarkup(inline_keyboard=[[button]])


async def _card_order(
    db: AsyncIOMotorDatabase[dict[str, Any]], row: dict[str, Any], i18n: I18nContext
) -> tuple[str, InlineKeyboardMarkup] | None:
    """Tell a student about their own card order, if it still is in that state."""
    order = await db["web_card_orders"].find_one(
        {"_id": row.get("order_id"), "owner": row.get("subject")}
    )
    if not order:
        return None
    event, status = row.get("event"), order.get("status")
    if event == "photo_rejected":
        if status not in ("paid", "bought") or order.get("photo_status") != "rejected":
            return None
        # A reason that cannot be sent must not hide the rejection itself
        reason = _one_line(order.get("photo_reason"))
        text = (
            i18n.get("card-photo-rejected", reason=reason)
            if reason
            else i18n.get("card-photo-rejected-plain")
        )
    elif event == "printed" and status in ("printed", "delivered"):
        text = i18n.get("card-printed", campus=order.get("pickup_campus") or "-")
    else:
        return None
    link = f"{WEB_URL}/physical?series={order['series_id']}&order={order['_id']}"
    button = InlineKeyboardButton(
        text=i18n.get("btn-open-order"), web_app=WebAppInfo(url=link)
    )
    return f"{text}\n{link}", InlineKeyboardMarkup(inline_keyboard=[[button]])


async def _paid_notice(
    db: AsyncIOMotorDatabase[dict[str, Any]],
    row: dict[str, Any],
    recipient: object,
    i18n: I18nContext,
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
    heading = i18n.get("payment-confirmed", name=" ".join(name.split()), order=order)
    return f"{heading}\n{WEB_URL}/admin/cards\n{receipt}"


async def _delegated(
    container: Container,
    row: dict[str, Any],
    student: dict[str, Any],
    i18n: I18nContext,
) -> tuple[str, InlineKeyboardMarkup] | Literal["blocked"] | None:
    """Recheck approval, blocks and pauses at the moment of delivery."""
    db = container.mongo.db
    app_id, template_id = row.get("app_id"), row.get("template_id")
    sender_id, message_id = row.get("from_user_id"), row.get("message_id")
    text = _safe_text(row.get("text"), 4000)
    if not (
        text
        and isinstance(app_id, str)
        and isinstance(template_id, str)
        and isinstance(message_id, str)
        and sender_id
    ):
        return None
    app = await db["web_apps"].find_one({"_id": app_id, "status": "approved"})
    template = await db["web_app_notice_templates"].find_one(
        {"_id": template_id, "app_id": app_id, "status": "approved"}
    )
    sender = await container.user_service.get_by_id(str(sender_id))
    if not app or not template or not sender or not sender.is_verified:
        return None
    service = container.notification_service
    now = datetime.now(UTC)
    paused = sender.notification_send_paused_until
    muted = student.get("notification_receive_paused_until")
    if (
        (paused and paused > now)
        or (muted and muted > now)
        or await service.is_paused(str(sender.id))
        or await service.is_blocked(str(student["_id"]), str(sender.id), app_id)
    ):
        return "blocked"
    header = i18n.get(
        "delegated-header",
        sender=sender.nickname,
        app=" ".join(str(row.get("app_name") or app.get("name", "")).split()),
    )
    markup = peer_kb.delegated(i18n, sender.nickname, message_id)
    return f"{header}\n\n{text}", markup


def _signin_notice(
    row: dict[str, Any], i18n: I18nContext
) -> tuple[str, InlineKeyboardMarkup]:
    def value(key: str) -> str:
        return " ".join(str(row.get(key) or "").split())[:120]

    place = ", ".join(part for part in (value("city"), value("country")) if part)
    # An unknown place is not shown as one: the address says more.
    key = "signin-notice-ip" if value("ip") and not place else "signin-notice"
    text = i18n.get(
        key,
        app=value("app_name") or "21ID Web",
        device=value("device") or "-",
        place=place or "-",
        ip=value("ip"),
    )
    button = InlineKeyboardButton(
        text=i18n.get("btn-open-security"), web_app=WebAppInfo(url=SECURITY_URL)
    )
    return text, InlineKeyboardMarkup(inline_keyboard=[[button]])


def _admin_change(
    row: dict[str, Any], i18n: I18nContext
) -> tuple[str, InlineKeyboardMarkup] | None:
    changes = row.get("changes")
    lines = [
        f"• {i18n.get(f'admin-change-{code}')}"
        for code in ADMIN_CHANGES
        if isinstance(changes, list) and code in changes
    ]
    if not lines:
        return None
    button = InlineKeyboardButton(
        text=i18n.get("btn-open-security"), web_app=WebAppInfo(url=SECURITY_URL)
    )
    text = i18n.get("admin-change-notice", changes="\n".join(lines))
    return text, InlineKeyboardMarkup(inline_keyboard=[[button]])


def _app_quota(row: dict[str, Any], i18n: I18nContext) -> tuple[str, None] | None:
    """An app's database is nearly full: its owner hears before saving stops."""
    name = _one_line(row.get("app_name"))
    percent, limit = row.get("percent"), row.get("limit_mb")
    if not name or not isinstance(percent, int) or not isinstance(limit, int):
        return None
    return i18n.get("app-quota-warning", app=name, percent=percent, limit=limit), None


async def _recipient(
    container: Container, row: dict[str, Any]
) -> tuple[dict[str, Any], int, str] | None:
    """Return the student, the chat to write to and the language to use."""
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
    if row["kind"] == "issuance_paid":
        admin = await db["user"].find_one({"telegram_id": container.admin_id})
        language = (admin or {}).get("language")
        return student, container.admin_id, language or "en"
    if student.get("bot_blocked_at"):
        return None
    return student, recipient, student.get("language") or "en"


async def _prepare_delivery(
    container: Container, row: dict[str, Any]
) -> Delivery | Literal["blocked"] | None:
    found = await _recipient(container, row)
    if not found:
        return None
    student, recipient, language = found
    i18n = container.i18n_core.get_context(language)
    content: tuple[str, InlineKeyboardMarkup | None] | Literal["blocked"] | None
    if row["kind"] == "admin_change":
        content = _admin_change(row, i18n)
    elif row["kind"] == "app_quota":
        content = _app_quota(row, i18n)
    elif row["kind"] in ("card_series", "issuance_notice"):
        content = await _card_series(container.mongo.db, row, i18n)
    elif row["kind"] == "card_order":
        content = await _card_order(container.mongo.db, row, i18n)
    else:
        content = await _content(container, row, student, recipient, i18n)
    if content is None or content == "blocked":
        return content
    return recipient, *content


async def _content(
    container: Container,
    row: dict[str, Any],
    student: dict[str, Any],
    recipient: int,
    i18n: I18nContext,
) -> tuple[str, InlineKeyboardMarkup | None] | Literal["blocked"] | None:
    """Build the message for one outbox kind; None suppresses it."""
    db = container.mongo.db
    kind = row["kind"]
    text = _safe_text(row.get("text"))
    markup = None
    if kind == "app_notice":
        if not await _app_authorized(db, row):
            return None
    elif kind == "issuance_paid":
        text = await _paid_notice(db, row, recipient, i18n)
    elif kind == "signin_notice":
        text, markup = _signin_notice(row, i18n)
    else:
        delegated = await _delegated(container, row, student, i18n)
        if delegated is None or delegated == "blocked":
            return delegated
        text, markup = delegated
    if not text:
        return None
    return text, markup


async def _picture(
    container: Container, row: dict[str, Any]
) -> tuple[dict[str, Any] | None, str | BufferedInputFile | None, str | None]:
    """Return an app message, its photo and, for an upload, the photo's hash."""
    if row["kind"] != "delegated_message":
        return None, None, None
    sent_as = await container.mongo.db["delegated_messages"].find_one(
        {"_id": row.get("message_id")}
    )
    if not sent_as:
        return None, None, None
    photo, upload = await broadcasts.photo_of(container, sent_as, "message_images")
    return sent_as, photo, upload


async def _send_delivery(
    container: Container,
    bot: Bot,
    row: dict[str, Any],
    claim: str,
    recipient: int,
    text: str,
    markup: InlineKeyboardMarkup | None,
) -> None:
    db = container.mongo.db
    sent_as, photo, upload = await _picture(container, row)
    if photo is None and sent_as and sent_as.get("image"):
        await _finish(db, row, claim, "suppressed", error_code="image_missing")
        return
    try:
        message = await broadcasts.post_message(
            bot,
            recipient,
            text,
            photo,
            protect_content=True,
            reply_markup=markup,
        )
    except TelegramRetryAfter as exc:
        delay = max(1, exc.retry_after)
        await container.redis.set("rl:web-delivery:global", 1, ex=delay)
        await _finish(
            db,
            row,
            claim,
            "pending",
            available_at=datetime.now(UTC) + timedelta(seconds=delay),
        )
    except TelegramForbiddenError:
        # Telegram refused outright, so nothing was delivered
        await container.notification_service.set_bot_blocked(recipient, True)
        await _finish(db, row, claim, "suppressed")
    except TelegramAPIError:
        # Even an HTTP failure can follow acceptance by Telegram. Do not replay.
        await _finish(db, row, claim, "ambiguous")
    except Exception:
        await _finish(db, row, claim, "ambiguous")
        raise
    else:
        await _finish(
            db, row, claim, "delivered", telegram_message_id=message.message_id
        )
        if sent_as:
            await broadcasts.remember_photo(
                container, sent_as, message, upload, "delegated_messages"
            )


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
    db = container.mongo.db
    await _message_status(db, row, "processing")
    delivery = await _prepare_delivery(container, row)
    if delivery is None or delivery == "blocked":
        message_status = "blocked" if delivery == "blocked" else None
        await _finish(db, row, claim, "suppressed", message_status=message_status)
        return
    recipient, text, markup = delivery
    if not await container.redis.set(
        f"rl:web-delivery:recipient:{recipient}", 1, nx=True, ex=20
    ):
        await _finish(
            db,
            row,
            claim,
            "pending",
            available_at=now + timedelta(seconds=20),
        )
        return
    # Read last: the student may have turned app messages off a moment ago
    if row["kind"] in APP_KINDS:
        student = await db["user"].find_one(
            {"_id": row["subject"]}, {"app_messages": 1, "app_invites_opt_in": 1}
        )
        if not student or not accepts_app_messages(student):
            await _finish(db, row, claim, "suppressed", message_status="blocked")
            return
    await _send_delivery(container, bot, row, claim, recipient, text, markup)
