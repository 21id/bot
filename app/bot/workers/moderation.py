"""Messages apps queue for a moderator, then deliver in an author's name.

The web inserts a pending message; every later state is written here. A delivery
is claimed before the send and never sent again when the outcome is unknown.
A secret author is never named in anything a recipient gets.
"""

import asyncio
import html
import re
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import sentry_sdk

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.moderation.callback import RevisionDecision
from app.bot.routers.user.registration.keyboards.student_deeplink import WEB_URL
from app.bot.workers import broadcasts
from app.domain.mass_forward.delivery import SEND_INTERVAL
from app.domain.notification.service import accepts_app_messages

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
    WebAppInfo,
)
from pymongo import ReturnDocument

PROMPT_SLOT = "rl:moderation:prompt"
# Students write to the first four; "all" is the administration's own card
AUDIENCES = ("user", "tribe", "wave", "tree", "all")
IMAGES = "message_images"
# Telegram's 1024 for a photo caption (UTF-16 units), less room for the decision
MAX_CAPTION = 984
# A message holds 4096; the rest is for the decision appended under the buttons
MAX_PROMPT = 3900
STALE = timedelta(minutes=5)
RETRY = timedelta(seconds=5)
# Button name, stored decision, button style
DECISIONS: tuple[tuple[str, Literal["approved", "rejected"], str], ...] = (
    ("approve", "approved", "success"),
    ("reject", "rejected", "danger"),
)

Row = dict[str, Any]


def _context(container: Container, user: Row | None) -> I18nContext:
    i18n: I18nContext = container.i18n_core.get_context(
        (user or {}).get("language") or "en"
    )
    return i18n


async def _app(container: Container, message: Row) -> Row:
    app = await container.mongo.db["web_apps"].find_one({"_id": message["app_id"]})
    return app or {}


def _allowed(app: Row) -> bool:
    """Whether the app is still listed and holds the grant to send."""
    mini = app.get("mini") or {}
    return (
        app.get("status") == "approved"
        and mini.get("status") == "approved"
        and not mini.get("hidden")
        and "messages:moderated" in app.get("special_scopes", [])
    )


async def _tribe_filter(container: Container, tribe: str) -> Row:
    """Join every source that names a tribe's members.

    The School 21 lists are complete; the web's hour-long cache and the
    administrators' own lists stand in when the platform does not answer.
    """
    db = container.mongo.db
    cache = db["web_school_tribe_memberships"]
    fresh = {"expires_at": {"$gt": datetime.now(UTC)}}
    named = await cache.distinct("_id", {**fresh, "tribe_name": tribe})
    elsewhere = await cache.distinct("_id", {**fresh, "tribe_name": {"$ne": tribe}})
    options: list[Row] = [{"_id": {"$in": named}}]
    async for row in db["web_tribes"].find({"name": tribe}):
        options.append(
            {
                "campus.short_name": row["campus"],
                "_id": {"$in": row.get("members", []), "$nin": elsewhere},
            }
        )
    for campus in await db["user"].distinct("campus.uuid", {"is_verified": True}):
        if not campus:
            continue
        try:
            logins = await container.s21api_client.get_tribe_logins(campus, tribe)
        except Exception as e:
            sentry_sdk.capture_exception(e)
            continue
        if logins:
            options.append({"campus.uuid": campus, "nickname": {"$in": logins}})
    return {"$or": options}


async def audience_filter(container: Container, message: Row) -> Row:
    """Select the reachable verified accounts of an audience.

    Never the author, except for "all": that is everyone, or only the author
    for a test.
    """
    kind = message["audience"]["type"]
    value = message["audience"].get("value")
    if kind == "all":
        query: Row = {"is_verified": True, "telegram_id": {"$type": "number"}}
        if value == "test":
            query["_id"] = message.get("author_id")
        return query
    if kind == "tribe":
        condition = await _tribe_filter(container, value)
    else:
        condition = {"nickname" if kind == "user" else "wave_name": value}
    return {
        "$and": [
            {
                "is_verified": True,
                "telegram_id": {"$type": "number"},
                "_id": {"$ne": message["author_id"]},
            },
            condition,
        ]
    }


async def _prompt_text(container: Container, message: Row, i18n: I18nContext) -> str:
    kind = message["audience"]["type"]
    app = await _app(container, message)
    lines = [
        i18n.get(
            "moderation-prompt",
            author=html.escape(message["author_nickname"]),
            app=html.escape(str(app.get("name") or message["app_id"])),
        ),
        i18n.get(
            "moderation-signed"
            if message["signed"]
            # Nothing on the tree can be guessed
            else "moderation-anonymous" if kind == "tree" else "moderation-secret"
        ),
    ]
    if kind == "tree":
        lines.append(i18n.get("moderation-tree"))
    else:
        count = await container.mongo.db["user"].count_documents(
            await audience_filter(container, message)
        )
        # One line: a typed name must not add lines of its own to the prompt
        value = html.escape(" ".join(message["audience"]["value"].split()))
        lines.append(i18n.get(f"moderation-audience-{kind}", value=value))
        lines.append(i18n.get("moderation-recipients", count=count))
    lines.append(f"\n<blockquote>{html.escape(message['text'])}</blockquote>")
    return "\n".join(lines)


async def _claim_prompt(container: Container, now: datetime) -> Row | None:
    """Take the oldest message the moderator has not seen in its current form."""
    return await container.mongo.db["moderated_messages"].find_one_and_update(
        {
            "status": "pending",
            # Never shown, or edited on the web since it was
            "$or": [
                {"prompted_at": None},
                {
                    "$expr": {
                        "$ne": [
                            {"$ifNull": ["$revision", 0]},
                            {"$ifNull": ["$prompted_revision", 0]},
                        ]
                    }
                },
            ],
            "prompt_claimed_at": {"$not": {"$gt": now - STALE}},
        },
        {"$set": {"prompt_claimed_at": now}},
        sort=[("created_at", 1)],
        return_document=ReturnDocument.AFTER,
    )


async def _send_prompt(
    container: Container,
    bot: Bot,
    message: Row,
    i18n: I18nContext,
    markup: InlineKeyboardMarkup,
    photo: str | BufferedInputFile | None,
    upload: str | None,
) -> None:
    moderator = container.moderation_admin_id
    assert moderator
    if message["audience"]["type"] == "all":
        parts = await _card_prompt(container, message, i18n)
    else:
        parts = [await _prompt_text(container, message, i18n)]
    *before, text = parts
    # The prompt says more than the letter, so it may not fit a caption:
    # then the photo goes first and the text with the buttons follows
    if photo is not None and (before or _units(text) > MAX_CAPTION):
        sent = await bot.send_photo(moderator, photo=photo)
        await broadcasts.remember_photo(
            container, message, sent, upload, "moderated_messages"
        )
        photo = upload = None
    for part in before:
        await bot.send_message(moderator, text=part, parse_mode="HTML")
    sent = await broadcasts.post_message(
        bot,
        moderator,
        text,
        photo,
        parse_mode="HTML",
        reply_markup=markup,
    )
    await broadcasts.remember_photo(
        container, message, sent, upload, "moderated_messages"
    )


def _units(text: str) -> int:
    """Length as Telegram counts it: UTF-16 units of the text without markup."""
    return len(html.unescape(re.sub(r"<[^>]+>", "", text)).encode("utf-16-le")) // 2


async def _card_prompt(
    container: Container, message: Row, i18n: I18nContext
) -> list[str]:
    """Show a card to everyone in every language, in as many messages as needed."""
    count = await container.mongo.db["user"].count_documents(
        await audience_filter(container, message)
    )
    sender = html.escape(" ".join(message["from_name"].split()))
    parts = [
        i18n.get("moderation-card", sender=sender)
        + "\n"
        + i18n.get("moderation-recipients", count=count)
    ]
    for language, text in message["texts"].items():
        block = f"<b>{language}</b>\n<blockquote>{html.escape(text)}</blockquote>"
        if _units(f"{parts[-1]}\n{block}") > MAX_PROMPT:
            parts.append(block)
        else:
            parts[-1] += f"\n{block}"
    return parts


async def prompt_next(container: Container, bot: Bot) -> bool:
    """Show the moderator one new message; False when none can be shown."""
    moderator = container.moderation_admin_id
    if not moderator or await container.redis.exists(PROMPT_SLOT):
        return False
    messages = container.mongo.db["moderated_messages"]
    now = datetime.now(UTC)
    # An audience this build does not know must not stop the queue
    if (
        await messages.update_many(
            {"status": "pending", "audience.type": {"$nin": list(AUDIENCES)}},
            {"$set": {"status": "failed", "reason": "unknown_audience"}},
        )
    ).modified_count:
        return True
    message = await _claim_prompt(container, now)
    if message is None:
        return False
    admin = await container.mongo.db["user"].find_one({"telegram_id": moderator})
    i18n = _context(container, admin)
    revision = message.get("revision", 0)
    buttons = [
        InlineKeyboardButton(
            text=i18n.get(f"btn-moderation-{name}"),
            style=style,
            callback_data=RevisionDecision(
                message_id=message["_id"], decision=decision, revision=revision
            ).pack(),
        )
        for name, decision, style in DECISIONS
    ]
    photo = upload = None
    if message.get("image"):
        photo, upload = await broadcasts.photo_of(container, message, IMAGES)
        if photo is None:
            await messages.update_one(
                {"_id": message["_id"], "status": "pending"},
                {
                    "$set": {"status": "failed", "reason": "image_missing"},
                    "$unset": {"prompt_claimed_at": ""},
                },
            )
            return True
    try:
        markup = InlineKeyboardMarkup(inline_keyboard=[buttons])
        await _send_prompt(container, bot, message, i18n, markup, photo, upload)
    except TelegramAPIError as e:
        sentry_sdk.capture_exception(e)
        delay = e.retry_after if isinstance(e, TelegramRetryAfter) else 60
        await container.redis.set(PROMPT_SLOT, 1, ex=max(1, delay))
        await messages.update_one(
            {"_id": message["_id"]}, {"$unset": {"prompt_claimed_at": ""}}
        )
        return False
    await messages.update_one(
        {"_id": message["_id"]},
        {
            "$set": {
                "prompted_at": datetime.now(UTC),
                "prompted_revision": revision,
            },
            # An edit made a moment from now is shown at once
            "$unset": {"prompt_claimed_at": ""},
        },
    )
    return True


async def notify_next(container: Container, bot: Bot) -> bool:  # noqa: C901
    """Tell one author what was decided, at most once."""
    messages = container.mongo.db["moderated_messages"]
    message = await messages.find_one_and_update(
        {
            "decided_at": {"$ne": None},
            "author_notified_at": None,
            # Taken down on the web: there is nothing left to announce
            "status": {"$ne": "removed"},
        },
        {"$set": {"author_notified_at": datetime.now(UTC)}},
        sort=[("decided_at", 1)],
    )
    if message is None:
        return False
    author = await container.mongo.db["user"].find_one(
        {"_id": message["author_id"], "is_verified": True}
    )
    if not author or not author.get("telegram_id") or author.get("bot_blocked_at"):
        return True
    if message["status"] == "rejected":
        key = "moderation-author-rejected"
    elif message["audience"]["type"] == "tree":
        key = "moderation-author-tree"
    else:
        key = "moderation-author-approved"
    app = await _app(container, message)
    try:
        await bot.send_message(
            author["telegram_id"],
            text=_context(container, author).get(key, app=app.get("name") or "21ID"),
            parse_mode=None,
        )
    except TelegramRetryAfter as e:
        await container.redis.set(broadcasts.SLOT, 1, ex=max(1, e.retry_after))
        await messages.update_one(
            {"_id": message["_id"]}, {"$unset": {"author_notified_at": ""}}
        )
        return False
    except TelegramForbiddenError:
        await container.notification_service.set_bot_blocked(
            author["telegram_id"], True
        )
    except TelegramAPIError as e:
        sentry_sdk.capture_exception(e)
    return True


async def expand_next(container: Container) -> bool:
    """Add the deliveries of one approved message.

    Safe to repeat: a student gets one delivery row however often this runs.
    """
    db = container.mongo.db
    message = await db["moderated_messages"].find_one(
        {"status": "approved"}, sort=[("decided_at", 1)]
    )
    if message is None:
        return False
    update: Row
    if message["audience"].get("type") not in AUDIENCES:
        update = {"status": "failed", "reason": "unknown_audience"}
    elif not _allowed(await _app(container, message)):
        update = {"status": "failed", "reason": "app_unavailable"}
    elif message["audience"]["type"] == "tree":
        update = {"status": "sent", "recipients": 0, "delivered": 0}
    else:
        now = datetime.now(UTC)
        users = db["user"].find(await audience_filter(container, message), {"_id": 1})
        rows = [
            {
                "message_id": message["_id"],
                "user_id": user["_id"],
                "status": "pending",
                "guesses": 0,
                "guessed_at": None,
                "available_at": now,
                "created_at": now,
            }
            async for user in users
        ]
        if rows:
            await broadcasts.insert_new(container, rows, "moderated_deliveries")
        count = await db["moderated_deliveries"].count_documents(
            {"message_id": message["_id"]}
        )
        update = {"status": "sending", "recipients": count}
    await db["moderated_messages"].update_one(
        {"_id": message["_id"], "status": "approved"}, {"$set": update}
    )
    return True


async def _finish(
    container: Container, row: Row, status: str, error_code: str | None = None
) -> None:
    await container.mongo.db["moderated_deliveries"].update_one(
        {"_id": row["_id"], "status": "processing"},
        {
            "$set": {
                "status": status,
                "error_code": error_code,
                "finished_at": datetime.now(UTC),
            }
        },
    )


async def finish_messages(container: Container) -> None:
    """Close a message once no delivery of it is left."""
    db = container.mongo.db
    deliveries = db["moderated_deliveries"]
    async for message in db["moderated_messages"].find({"status": "sending"}):
        key = {"message_id": message["_id"]}
        if await deliveries.find_one(
            {**key, "status": {"$in": ["pending", "processing"]}}, {"_id": 1}
        ):
            continue
        update: Row = {"status": "sent"}
        for code in ("app_unavailable", "image_missing"):
            if await deliveries.find_one({**key, "error_code": code}):
                update = {"status": "failed", "reason": code}
        # With one recipient the number would tell the author about their block
        if message["audience"]["type"] != "user":
            update["delivered"] = await deliveries.count_documents(
                {**key, "status": "sent"}
            )
        await db["moderated_messages"].update_one(
            {"_id": message["_id"], "status": "sending"}, {"$set": update}
        )


async def _refusal(
    container: Container, message: Row, app: Row, user: Row | None
) -> tuple[str, str] | None:
    """Say why this student must not get the message now, read right before."""
    if not _allowed(app):
        return "failed", "app_unavailable"
    if not user or not user.get("telegram_id"):
        return "skipped", "unreachable"
    if user.get("bot_blocked_at"):
        return "blocked", "bot_blocked"
    if not accepts_app_messages(user):
        return "skipped", "opted_out"
    muted = user.get("notification_receive_paused_until")
    if (muted and muted > datetime.now(UTC)) or await _blocks(container, message, user):
        return "blocked", "blocked"
    return None


async def _blocks(container: Container, message: Row, user: Row) -> bool:
    """Whether the sender is paused or the student blocked the sender or app."""
    service = container.notification_service
    if message["audience"]["type"] == "all":
        # Official mail has no sender to pause or block, only the app. Nobody
        # can block themselves, so the student's own id matches no sender
        author_id = str(user["_id"])
    else:
        author_id = str(message["author_id"])
        if await service.is_paused(author_id):
            return True
    return await service.is_blocked(str(user["_id"]), author_id, message["app_id"])


def _letter(message: Row, app: Row, i18n: I18nContext) -> Row:
    """Build the text and button a recipient gets."""
    name = " ".join(str(app.get("name") or "21ID").split())
    text = message["text"]
    if message["audience"]["type"] == "all":
        # The typed sender never appears without the platform's own line
        sender = " ".join(str(message.get("from_name") or name).split())
        header = i18n.get("moderated-header-official", sender=sender)
        text = broadcasts.localized(message.get("texts") or {}, i18n.locale) or text
    elif message["signed"]:
        header = i18n.get(
            "moderated-header-signed", sender=message["author_nickname"], app=name
        )
    else:
        header = i18n.get("moderated-header-secret", app=name)
    markup = None
    if slug := (app.get("mini") or {}).get("slug"):
        button = InlineKeyboardButton(
            text=i18n.get("btn-moderated-open"),
            web_app=WebAppInfo(url=f"{WEB_URL}/mini/{slug}"),
        )
        markup = InlineKeyboardMarkup(inline_keyboard=[[button]])
    return {"text": f"{header}\n\n{text}", "reply_markup": markup}


async def send_next(container: Container, bot: Bot) -> bool:  # noqa: C901
    """Deliver one message; False when there is nothing to do right now."""
    db = container.mongo.db
    deliveries = db["moderated_deliveries"]
    now = datetime.now(UTC)
    due = {"status": "pending", "available_at": {"$not": {"$gt": now}}}
    if not await deliveries.find_one(due, {"_id": 1}):
        await finish_messages(container)
        return False
    if await broadcasts.yields(container):
        return False
    # The broadcast slot: both queues share one rate
    interval = int(SEND_INTERVAL * 1000)
    if not await container.redis.set(broadcasts.SLOT, 1, nx=True, px=interval):
        wait = await container.redis.pttl(broadcasts.SLOT)
        if wait > 1000:
            return False
        await asyncio.sleep(max(wait, 0) / 1000)
        return True
    row = await deliveries.find_one_and_update(
        due,
        {"$set": {"status": "processing", "claimed_at": now}},
        sort=[("available_at", 1)],
        return_document=ReturnDocument.AFTER,
    )
    if row is None:
        return False
    message = await db["moderated_messages"].find_one({"_id": row["message_id"]})
    if message and message["status"] == "approved":
        # Another process is still adding deliveries: try again shortly
        await deliveries.update_one(
            {"_id": row["_id"], "status": "processing"},
            {"$set": {"status": "pending", "available_at": now + RETRY}},
        )
        return True
    if not message or message["status"] != "sending":
        await _finish(container, row, "failed", "canceled")
        return True
    app = await _app(container, message)
    user = await db["user"].find_one({"_id": row["user_id"], "is_verified": True})
    if refusal := await _refusal(container, message, app, user):
        await _finish(container, row, *refusal)
        return True
    assert user
    photo = upload = None
    if message.get("image"):
        photo, upload = await broadcasts.photo_of(container, message, IMAGES)
        if photo is None:
            await _finish(container, row, "failed", "image_missing")
            return True
    try:
        sent = await broadcasts.post_message(
            bot,
            user["telegram_id"],
            photo=photo,
            protect_content=True,
            **_letter(message, app, _context(container, user)),
        )
    except TelegramRetryAfter as e:
        await container.redis.set(broadcasts.SLOT, 1, ex=max(1, e.retry_after))
        await deliveries.update_one(
            {"_id": row["_id"], "status": "processing"},
            {"$set": {"status": "pending"}},
        )
    except TelegramForbiddenError:
        await container.notification_service.set_bot_blocked(user["telegram_id"], True)
        await _finish(container, row, "blocked", "bot_blocked")
    except TelegramBadRequest:
        await _finish(container, row, "failed", "rejected")
    except TelegramAPIError as e:
        sentry_sdk.capture_exception(e)
        await _finish(container, row, "failed", "unconfirmed")
    else:
        await _finish(container, row, "sent")
        await broadcasts.remember_photo(
            container, message, sent, upload, "moderated_messages"
        )
    return True


async def recover(container: Container) -> None:
    """Close claims of a stopped process without sending them again."""
    await container.mongo.db["moderated_deliveries"].update_many(
        {"status": "processing", "claimed_at": {"$lt": datetime.now(UTC) - STALE}},
        {
            "$set": {
                "status": "failed",
                "error_code": "unconfirmed",
                "finished_at": datetime.now(UTC),
            }
        },
    )


async def run(container: Container, bot: Bot) -> None:
    """Moderate and deliver until cancelled."""
    if container.moderation_admin_id == 0:
        return  # A malformed id, already reported at startup
    if not container.moderation_admin_id:
        warning = "MODERATION_ADMIN_ID is not set: moderated messages stay pending"
        sentry_sdk.capture_message(warning, level="warning")
        print(warning)
        return
    while True:
        try:
            worked = await prompt_next(container, bot)
            worked = await notify_next(container, bot) or worked
            worked = await expand_next(container) or worked
            if await send_next(container, bot) or worked:
                continue
            await recover(container)
        except Exception as e:
            sentry_sdk.capture_exception(e)
        await asyncio.sleep(1)
