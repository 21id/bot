"""Messages an administrator writes on the web for campuses and waves.

The web stores the broadcast; this worker expands the audience into one delivery
row per student and sends them. A row is claimed before the send and never sent
again when the outcome is unknown, so a restart cannot repeat a message.

An essential broadcast also reaches students Telegram cannot: their row moves to
the email queue, which sends one letter to the school address under a daily limit.
"""

import asyncio
from datetime import UTC, datetime, timedelta
import os
from typing import Any

import sentry_sdk

from app.bootstrap import Container
from app.bot.routers.admin.handlers import mass_forward
from app.domain.mass_forward.delivery import SEND_INTERVAL
from app.infrastructure.mailer.client import DeliveryUnknownError

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
    WebAppInfo,
)
from aiosmtplib import SMTPException
from pymongo import ReturnDocument
from pymongo.errors import BulkWriteError

SLOT = "rl:broadcast"
# One fallback letter every two seconds, so sign-in codes keep the mail server
EMAIL_SLOT = "rl:broadcast:email"
EMAIL_INTERVAL = 2
EMAIL_DAILY_LIMIT = 200
# Longer TTLs on these keys mean another queue was told by Telegram to wait
OTHER_SLOTS = ("rl:web-delivery:global", "rl:search-notice")
# Sign-in and security notices go before any broadcast
PRIORITY_KINDS = ["signin_notice", "admin_change"]
BATCH = 200
LEASE = timedelta(seconds=30)
STALE = timedelta(minutes=5)
UNLINKED_RETRY = timedelta(hours=1)
UNLINKED_LIMIT = timedelta(days=30)
MAX_DEFAULTS = 5
# The same chain as web21/broadcast_rules.py
FALLBACK = {"uz": "uz_new", "uz_new": "uz", "tg": "ru"}

Row = dict[str, Any]


def localized(texts: dict[str, str], language: str) -> str | None:
    """Pick the student's language, its closest one, English, then any."""
    for code in (language, FALLBACK.get(language, ""), "en", *texts):
        if texts.get(code):
            return texts[code]
    return None


def audience_query(audience: Row) -> Row:
    """Select the verified students of an audience; empty lists mean everyone."""
    query: Row = {"is_verified": True}
    if campuses := audience.get("campuses"):
        query["campus.short_name"] = {"$in": campuses}
    if waves := audience.get("waves"):
        query["wave_name"] = {"$in": waves}
    tracks = {
        "core": {"parallel": "Core program"},
        "intensive": {"parallel": {"$nin": [None, "", "Core program"]}},
    }
    if parallels := audience.get("parallels"):
        query["$or"] = [tracks[name] for name in parallels]
    return query


def _delivery(
    broadcast_id: str, user_id: object, reason: str, now: datetime, **extra: object
) -> Row:
    return {
        "_id": f"{broadcast_id}:{user_id}",
        "broadcast_id": broadcast_id,
        "user_id": user_id,
        "reason": reason,
        "status": "pending",
        "error_code": None,
        "created_at": now,
        "available_at": now,
        "finished_at": None,
        **extra,
    }


async def insert_new(
    container: Container, rows: list[Row], collection: str = "broadcast_deliveries"
) -> int:
    """Insert the rows that do not exist yet and return their number."""
    try:
        await container.mongo.db[collection].insert_many(rows, ordered=False)
    except BulkWriteError as e:
        if any(error["code"] != 11000 for error in e.details["writeErrors"]):
            raise
        return int(e.details["nInserted"])
    return len(rows)


async def enqueue_welcome(container: Container, student: Row) -> None:
    """Queue the default messages for a student who has just registered.

    `student` is a filter that finds them. A failure here never breaks the
    registration that calls it.
    """
    try:
        db = container.mongo.db
        user = await db["user"].find_one({**student, "is_verified": True})
        if not user or not user.get("verified_at"):
            return
        defaults = db["broadcasts"].find(
            {
                "is_default": True,
                "status": {"$ne": "archived"},
                "default_since": {"$lte": user["verified_at"]},
            },
            sort=[("position", 1), ("_id", 1)],
        )
        now = datetime.now(UTC)
        rows: list[Row] = []
        async for broadcast in defaults:
            query = audience_query(broadcast.get("audience") or {})
            if not await db["user"].count_documents({"_id": user["_id"], **query}):
                continue
            position = len(rows)
            row = _delivery(
                broadcast["_id"], user["_id"], "welcome", now, position=position
            )
            # One message per second per chat
            row["available_at"] = now + timedelta(seconds=position)
            rows.append(row)
            if len(rows) == MAX_DEFAULTS:
                break
        if rows:
            await insert_new(container, rows)
    except Exception as e:
        sentry_sdk.capture_exception(e)


async def expand_next(container: Container) -> bool:
    """Add one batch of the audience of a sending broadcast."""
    db = container.mongo.db
    now = datetime.now(UTC)
    broadcast = await db["broadcasts"].find_one_and_update(
        {
            "status": "sending",
            "expanded": {"$ne": True},
            "lease_until": {"$not": {"$gt": now}},
        },
        {"$set": {"lease_until": now + LEASE}},
        return_document=ReturnDocument.AFTER,
    )
    if broadcast is None:
        return False

    query = audience_query(broadcast.get("audience") or {})
    if broadcast.get("delivery_class") != "essential":
        query["telegram_id"] = {"$type": "number"}
    if after := broadcast.get("expanded_after"):
        query["_id"] = {"$gt": after}
    users = await (
        db["user"]
        .find(query, {"_id": 1, "telegram_id": 1, "account_type": 1})
        .sort("_id", 1)
        .limit(BATCH)
        .to_list(BATCH)
    )
    # Staff without Telegram have no school mailbox: the portal notice is all
    rows = [
        _delivery(broadcast["_id"], user["_id"], "send", now)
        for user in users
        if user.get("telegram_id") or not user.get("account_type")
    ]
    added = await insert_new(container, rows) if rows else 0
    update: Row = {"expanded": len(users) < BATCH}
    if users:
        update["expanded_after"] = users[-1]["_id"]
    result = await db["broadcasts"].update_one(
        {"_id": broadcast["_id"], "status": "sending"},
        {
            "$set": update,
            "$unset": {"lease_until": ""},
            "$inc": {"counts.total": added},
        },
    )
    if not result.matched_count:
        # Canceled while this batch was being added
        await db["broadcast_deliveries"].update_many(
            {"broadcast_id": broadcast["_id"], "reason": "send", "status": "pending"},
            {
                "$set": {
                    "status": "failed",
                    "error_code": "canceled",
                    "finished_at": now,
                }
            },
        )
    return True


async def _finish_broadcasts(container: Container) -> None:
    """Mark a broadcast sent once nothing of it is left, with exact counts."""
    db = container.mongo.db
    deliveries = db["broadcast_deliveries"]
    async for broadcast in db["broadcasts"].find(
        {"status": "sending", "expanded": True}, {"_id": 1, "delivery_class": 1}
    ):
        match = {"broadcast_id": broadcast["_id"], "reason": "send"}
        counted = {
            group["_id"]: group["count"]
            async for group in deliveries.aggregate(
                [
                    {"$match": match},
                    {"$group": {"_id": "$status", "count": {"$sum": 1}}},
                ]
            )
        }
        essential = broadcast.get("delivery_class") == "essential"
        if counted.get("pending") or counted.get("processing"):
            # Letters over the daily limit wait for days and must not hold up
            # the next message
            if essential and not await deliveries.find_one(
                {
                    **match,
                    "status": {"$in": ["pending", "processing"]},
                    "channel": {"$ne": "email"},
                },
                {"_id": 1},
            ):
                await db["broadcasts"].update_one(
                    {"_id": broadcast["_id"], "status": "sending"},
                    {"$unset": {"sending": ""}},
                )
            continue
        counts = {
            "total": sum(counted.values()),
            "delivered": counted.get("done", 0),
            "failed": counted.get("failed", 0),
            "blocked": counted.get("blocked", 0),
        }
        if essential:
            counts["emailed"] = counted.get("emailed", 0)
        await db["broadcasts"].update_one(
            {"_id": broadcast["_id"], "status": "sending"},
            {
                "$set": {
                    "status": "sent",
                    "finished_at": datetime.now(UTC),
                    "counts": counts,
                },
                # The web allows one document with this marker at a time
                "$unset": {"sending": ""},
            },
        )


async def _recover(container: Container) -> None:
    """Close claims of a stopped process without sending them again."""
    now = datetime.now(UTC)
    for name in ("broadcast_deliveries", "broadcast_tests"):
        async for row in container.mongo.db[name].find(
            {"status": "processing", "claimed_at": {"$lt": now - STALE}}
        ):
            await _finish(container, name, row, "failed", "unconfirmed")


async def _finish(
    container: Container,
    collection: str,
    row: Row,
    status: str,
    error_code: str | None = None,
) -> None:
    db = container.mongo.db
    result = await db[collection].update_one(
        {"_id": row["_id"], "status": "processing"},
        {
            "$set": {
                "status": status,
                "error_code": error_code,
                "finished_at": datetime.now(UTC),
            }
        },
    )
    if (
        result.modified_count
        and row.get("reason") == "send"
        and error_code != "canceled"
    ):
        counter = "delivered" if status == "done" else status
        await db["broadcasts"].update_one(
            {"_id": row["broadcast_id"]}, {"$inc": {f"counts.{counter}": 1}}
        )


async def _release(
    container: Container, collection: str, row: Row, available_at: datetime
) -> None:
    await container.mongo.db[collection].update_one(
        {"_id": row["_id"], "status": "processing"},
        {"$set": {"status": "pending", "available_at": available_at}},
    )


async def yields(container: Container) -> bool:
    """Whether another sender must go first."""
    if mass_forward.running():
        return True
    for key in OTHER_SLOTS:
        if await container.redis.ttl(key) > 1:
            return True
    now = datetime.now(UTC)
    return bool(
        await container.mongo.db["web_delivery_outbox"].find_one(
            {
                "status": "pending",
                "kind": {"$in": PRIORITY_KINDS},
                "available_at": {"$not": {"$gt": now}},
            },
            {"_id": 1},
        )
    )


async def _claim(container: Container) -> tuple[str, Row] | None:
    """Take a test message first, then welcomes, then the broadcast."""
    now = datetime.now(UTC)
    for name, order in (
        ("broadcast_tests", [("created_at", 1)]),
        (
            "broadcast_deliveries",
            [("reason", -1), ("available_at", 1), ("position", 1)],
        ),
    ):
        row = await container.mongo.db[name].find_one_and_update(
            {
                "status": "pending",
                "available_at": {"$not": {"$gt": now}},
                "channel": {"$ne": "email"},
            },
            {"$set": {"status": "processing", "claimed_at": now}},
            sort=order,
            return_document=ReturnDocument.AFTER,
        )
        if row:
            return name, row
    return None


async def send_next(container: Container, bot: Bot) -> bool:
    """Deliver one message; False when there is nothing to do right now."""
    if await yields(container):
        return False
    # 20 messages per second across replicas
    interval = int(SEND_INTERVAL * 1000)
    if not await container.redis.set(SLOT, 1, nx=True, px=interval):
        wait = await container.redis.pttl(SLOT)
        if wait > 1000:
            return False
        await asyncio.sleep(max(wait, 0) / 1000)
        return True
    claimed = await _claim(container)
    if claimed is None:
        await _finish_broadcasts(container)
        return False
    return await _deliver(container, bot, *claimed)


async def _deliver(container: Container, bot: Bot, collection: str, row: Row) -> bool:
    db = container.mongo.db
    now = datetime.now(UTC)
    reason = row.get("reason")
    broadcast = await db["broadcasts"].find_one({"_id": row["broadcast_id"]})
    # The state is read right before the send, so cancel takes effect at once
    if broadcast is None or (
        (reason == "send" and broadcast["status"] != "sending")
        or (
            reason == "welcome"
            and (not broadcast.get("is_default") or broadcast["status"] == "archived")
        )
    ):
        await _finish(container, collection, row, "failed", "canceled")
        return True
    if reason == "welcome" and await db["broadcast_deliveries"].find_one(
        {
            "user_id": row["user_id"],
            "reason": "welcome",
            "status": {"$in": ["pending", "processing"]},
            "position": {"$lt": row["position"]},
        }
    ):
        await _release(container, collection, row, now + timedelta(seconds=1))
        return True

    user = await db["user"].find_one({"_id": row["user_id"], "is_verified": True})
    if not user:
        await _finish(container, collection, row, "failed", "not_verified")
        return True
    chat_id = user.get("telegram_id")
    if not chat_id:
        # Registered on the web: the welcome waits until Telegram is linked
        if reason == "welcome" and now - row["created_at"] < UNLINKED_LIMIT:
            await _release(container, collection, row, now + UNLINKED_RETRY)
        else:
            await _unreachable(
                container, collection, row, broadcast, user, "failed", "no_telegram"
            )
        return True
    if user.get("bot_blocked_at"):
        await _unreachable(
            container, collection, row, broadcast, user, "blocked", "bot_blocked"
        )
        return True
    if reason == "welcome" and not await container.redis.set(
        f"rl:broadcast:chat:{chat_id}", 1, nx=True, ex=1
    ):
        await _release(container, collection, row, row["available_at"])
        return False

    await _send(container, bot, collection, row, broadcast, user)
    return True


def _button(button: Row, language: str, icons: bool) -> InlineKeyboardButton | None:
    if not (label := localized(button.get("labels") or {}, language)):
        return None
    options: Row = {"text": label}
    if button.get("type") == "web_app":
        options["web_app"] = WebAppInfo(url=button["url"])
    else:
        options["url"] = button["url"]
    if style := button.get("style"):
        options["style"] = style
    if icons and (icon := button.get("icon_custom_emoji_id")):
        options["icon_custom_emoji_id"] = icon
    return InlineKeyboardButton(**options)


def _keyboard(
    broadcast: Row, language: str, icons: bool = True
) -> InlineKeyboardMarkup | None:
    rows = broadcast.get("buttons")
    # Broadcasts saved before button rows carry one link button
    if not rows and (legacy := broadcast.get("button")):
        rows = [[legacy]]
    keyboard = [
        [made for button in row if (made := _button(button, language, icons))]
        for row in rows or []
    ]
    keyboard = [row for row in keyboard if row]
    return InlineKeyboardMarkup(inline_keyboard=keyboard) if keyboard else None


async def photo_of(
    container: Container, document: Row, images: str = "broadcast_images"
) -> tuple[str | BufferedInputFile | None, str | None]:
    """Return what to send and, for an upload, the hash to remember it by.

    The photo is None without an image or when the stored image is missing.
    """
    if not (image := document.get("image")):
        return None, None
    if document.get("image_file_sha256") == image["sha256"]:
        return document["image_file_id"], None
    stored = await container.mongo.db[images].find_one({"_id": document["_id"]})
    if stored is None:
        return None, None
    return BufferedInputFile(stored["data"], filename="image.jpg"), stored["sha256"]


async def remember_photo(
    container: Container,
    document: Row,
    message: Message,
    sha256: str | None,
    collection: str = "broadcasts",
) -> None:
    """Keep Telegram's id so later sends reuse the upload until the image changes."""
    if sha256 is None:
        return
    await container.mongo.db[collection].update_one(
        {"_id": document["_id"]},
        {
            "$set": {
                "image_file_id": message.photo[-1].file_id,
                "image_file_sha256": sha256,
            }
        },
    )


async def post_message(
    bot: Bot,
    chat_id: int,
    text: str,
    photo: str | BufferedInputFile | None,
    **options: bool | str | InlineKeyboardMarkup | None,
) -> Message:
    """Send plain text, or a photo with the text as its caption."""
    options.setdefault("parse_mode", None)
    if photo is None:
        return await bot.send_message(chat_id, text=text, **options)
    return await bot.send_photo(chat_id, photo=photo, caption=text, **options)


async def _post(
    bot: Bot,
    chat_id: int,
    text: str,
    broadcast: Row,
    language: str,
    photo: str | BufferedInputFile | None,
) -> Message:
    async def post(markup: InlineKeyboardMarkup | None) -> Message:
        return await post_message(bot, chat_id, text, photo, reply_markup=markup)

    markup = _keyboard(broadcast, language)
    try:
        return await post(markup)
    except TelegramBadRequest:
        plain = _keyboard(broadcast, language, icons=False)
        if plain == markup:
            raise
        # A custom emoji the bot may not use must not lose the message
        return await post(plain)


async def _send(
    container: Container,
    bot: Bot,
    collection: str,
    row: Row,
    broadcast: Row,
    user: Row,
) -> None:
    language = user.get("language") or "en"
    text = localized(broadcast.get("texts") or {}, language)
    if not text:
        await _finish(container, collection, row, "failed", "empty")
        return
    photo, upload = await photo_of(container, broadcast)
    if photo is None and broadcast.get("image"):
        await _finish(container, collection, row, "failed", "image_missing")
        return
    try:
        message = await _post(
            bot, user["telegram_id"], text, broadcast, language, photo
        )
    except TelegramRetryAfter as e:
        delay = max(1, e.retry_after)
        await container.redis.set(SLOT, 1, ex=delay)
        # Every replica is held by the slot; the row keeps its place in line
        await _release(
            container, collection, row, row.get("available_at") or row["created_at"]
        )
    except TelegramForbiddenError:
        await container.notification_service.set_bot_blocked(user["telegram_id"], True)
        await _unreachable(
            container, collection, row, broadcast, user, "blocked", "bot_blocked"
        )
    except TelegramBadRequest:
        await _finish(container, collection, row, "failed", "rejected")
    except TelegramAPIError as e:
        sentry_sdk.capture_exception(e)
        await _finish(container, collection, row, "failed", "unconfirmed")
    else:
        await _finish(container, collection, row, "done")
        await remember_photo(container, broadcast, message, upload)


async def _unreachable(
    container: Container,
    collection: str,
    row: Row,
    broadcast: Row,
    user: Row,
    status: str,
    error_code: str,
) -> None:
    """Telegram cannot reach this student: close the row or move it to email.

    Staff have no school address, so the portal notice is all they get.
    """
    if (
        row.get("reason") != "send"
        or broadcast.get("delivery_class") != "essential"
        or user.get("account_type")
        or not user.get("nickname")
    ):
        await _finish(container, collection, row, status, error_code)
        return
    await container.mongo.db[collection].update_one(
        {"_id": row["_id"], "status": "processing"},
        {
            "$set": {
                "status": "pending",
                "channel": "email",
                "available_at": datetime.now(UTC),
            }
        },
    )


def _email_limit() -> int:
    return int(os.getenv("ESSENTIAL_EMAIL_DAILY_LIMIT") or EMAIL_DAILY_LIMIT)


def _letter(container: Container, broadcast: Row, language: str, text: str) -> Row:
    """Build the fallback letter: title, text and the first link button."""
    title = " ".join(str(broadcast.get("title") or "21ID").split())
    rows = broadcast.get("buttons") or []
    if not rows and (legacy := broadcast.get("button")):
        rows = [[{"type": "url", **legacy}]]
    link = next((b for row in rows for b in row if b.get("type", "url") == "url"), None)
    label = localized(link.get("labels") or {}, language) if link else None
    footer = container.i18n_core.get_context(language).get("essential-email-footer")
    context = {
        "title": title,
        "text": text,
        "url": link["url"] if link else "",
        "label": label or (link["url"] if link else ""),
        "footer": footer,
    }
    plain = [title, text]
    if link:
        plain.append(f"{context['label']}: {link['url']}")
    return {
        "subject": title,
        "message_html": container.mail_client.render("essential.html", context),
        "message_text": "\n\n".join([*plain, footer]),
    }


async def _claim_letter(
    container: Container, counter: str, limit: int, now: datetime
) -> Row | None:
    """Take the oldest waiting letter, if one may be sent right now."""
    deliveries = container.mongo.db["broadcast_deliveries"]
    due = {
        "status": "pending",
        "channel": "email",
        "available_at": {"$not": {"$gt": now}},
    }
    if (
        int(await container.redis.get(counter) or 0) >= limit
        or not await deliveries.find_one(due, {"_id": 1})
        or not await container.redis.set(EMAIL_SLOT, 1, nx=True, ex=EMAIL_INTERVAL)
    ):
        return None
    return await deliveries.find_one_and_update(
        due,
        {"$set": {"status": "processing", "claimed_at": now}},
        sort=[("available_at", 1)],
        return_document=ReturnDocument.AFTER,
    )


async def _send_letter(container: Container, row: Row, to: str, letter: Row) -> None:
    """Send a claimed letter and record the outcome."""
    collection = "broadcast_deliveries"
    try:
        rejected, _ = await container.mail_client.send_mail_html(to=to, **letter)
    except DeliveryUnknownError:
        await _finish(container, collection, row, "failed", "unconfirmed")
    except SMTPException as e:
        # The error itself may carry the address
        sentry_sdk.capture_message(f"essential email failed: {type(e).__name__}")
        await _finish(container, collection, row, "failed", "email_rejected")
    else:
        if rejected:
            await _finish(container, collection, row, "failed", "email_rejected")
        else:
            await _finish(container, collection, row, "emailed")


async def email_next(container: Container) -> bool:
    """Send one fallback letter; False when none may be sent right now.

    A letter is claimed and counted against the daily limit before it is sent,
    and a claim with an unknown outcome is never sent again.
    """
    db = container.mongo.db
    now = datetime.now(UTC)
    counter = f"rl:essential-email:{now:%Y-%m-%d}"
    limit = _email_limit()
    row = await _claim_letter(container, counter, limit, now)
    if row is None:
        return False
    collection = "broadcast_deliveries"
    broadcast = await db["broadcasts"].find_one({"_id": row["broadcast_id"]})
    if broadcast is None or broadcast["status"] != "sending":
        await _finish(container, collection, row, "failed", "canceled")
        return True
    user = await db["user"].find_one({"_id": row["user_id"], "is_verified": True})
    if not user or user.get("account_type"):
        await _finish(container, collection, row, "failed", "not_verified")
        return True
    language = user.get("language") or "en"
    text = localized(broadcast.get("texts") or {}, language)
    if not text:
        await _finish(container, collection, row, "failed", "empty")
        return True
    letter = _letter(container, broadcast, language, text)
    used = await container.redis.incr(counter)
    await container.redis.expire(counter, 2 * 24 * 3600)
    if used > limit:
        # Another replica took the last one of today
        await _release(container, collection, row, row["available_at"])
        return False
    await _send_letter(
        container, row, f"{user['nickname']}@student.21-school.ru", letter
    )
    return True


async def run(container: Container, bot: Bot) -> None:
    """Expand and deliver broadcasts until cancelled."""
    while True:
        try:
            expanded = await expand_next(container)
            emailed = await email_next(container)
            if await send_next(container, bot) or expanded or emailed:
                continue
            await _recover(container)
        except Exception as e:
            sentry_sdk.capture_exception(e)
        await asyncio.sleep(1)
