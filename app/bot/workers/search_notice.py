"""Admin-started campaign telling existing students about student search.

At most once: a student is claimed before the send, and the claim stays when
the outcome is unknown, so an interrupted campaign never repeats a message.
Claims that certainly delivered nothing are released.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import sentry_sdk

from app.bootstrap import Container

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from pymongo import ReturnDocument

CAMPAIGN_ID = "search_notice"
SEARCH_DELAY = timedelta(days=7)
ELIGIBLE: dict[str, Any] = {
    "is_verified": True,
    "telegram_id": {"$type": "number"},
    "search_notice_sent_at": None,
    "search_enabled_at": None,
    "search_notice_claimed_at": None,
    "bot_blocked_at": None,
}


async def start(container: Container, admin_id: int) -> None:
    """Start or resume the campaign, retrying messages Telegram rejected."""
    db = container.mongo.db
    await db["user"].update_many(
        {"search_notice_error": "rejected"},
        {"$unset": {"search_notice_claimed_at": "", "search_notice_error": ""}},
    )
    await db["bot_campaigns"].update_one(
        {"_id": CAMPAIGN_ID},
        {
            "$set": {
                "status": "running",
                "started_at": datetime.now(UTC),
                "started_by": admin_id,
            }
        },
        upsert=True,
    )


async def stop(container: Container) -> None:
    """Pause a running campaign."""
    await container.mongo.db["bot_campaigns"].update_one(
        {"_id": CAMPAIGN_ID, "status": "running"}, {"$set": {"status": "stopped"}}
    )


async def progress(container: Container) -> dict[str, Any]:
    """Return the campaign state and delivery counts."""
    db = container.mongo.db
    campaign = await db["bot_campaigns"].find_one({"_id": CAMPAIGN_ID})
    users = db["user"]
    return {
        "status": campaign["status"] if campaign else "not_started",
        "sent": await users.count_documents({"search_notice_sent_at": {"$ne": None}}),
        "pending": await users.count_documents(ELIGIBLE),
        "blocked": await users.count_documents(
            {
                "is_verified": True,
                "search_notice_sent_at": None,
                "bot_blocked_at": {"$ne": None},
            }
        ),
        "unconfirmed": await users.count_documents(
            {"search_notice_claimed_at": {"$ne": None}}
        ),
    }


async def send_next(container: Container, bot: Bot) -> bool:
    """Notify one student; False when there is nothing to do right now."""
    db = container.mongo.db
    campaigns, users = db["bot_campaigns"], db["user"]
    if not await campaigns.find_one({"_id": CAMPAIGN_ID, "status": "running"}):
        return False
    # One message per second across replicas
    if not await container.redis.set("rl:search-notice", 1, nx=True, ex=1):
        return False
    user = await users.find_one_and_update(
        ELIGIBLE,
        {"$set": {"search_notice_claimed_at": datetime.now(UTC)}},
        sort=[("_id", 1)],
        return_document=ReturnDocument.AFTER,
    )
    if user is None:
        await campaigns.update_one(
            {"_id": CAMPAIGN_ID, "status": "running"}, {"$set": {"status": "done"}}
        )
        return False

    await _notify(container, bot, user)
    return True


async def _notify(container: Container, bot: Bot, user: dict[str, Any]) -> None:
    """Send the notice to a claimed student and record the outcome."""
    users = container.mongo.db["user"]
    match = {"_id": user["_id"]}
    release = {"$unset": {"search_notice_claimed_at": ""}}
    i18n = container.i18n_core.get_context(user.get("language") or "en")
    try:
        await bot.send_message(user["telegram_id"], text=i18n.get("search-notice"))
    except TelegramRetryAfter as e:
        # Every replica waits for the whole delay Telegram asked for
        await container.redis.set("rl:search-notice", 1, ex=max(1, e.retry_after))
        await users.update_one(match, release)
    except TelegramForbiddenError:
        await users.update_one(
            match, {**release, "$set": {"bot_blocked_at": datetime.now(UTC)}}
        )
    except TelegramBadRequest:
        await users.update_one(match, {"$set": {"search_notice_error": "rejected"}})
    except TelegramAPIError as e:
        sentry_sdk.capture_exception(e)
        await users.update_one(match, {"$set": {"search_notice_error": "unconfirmed"}})
    else:
        now = datetime.now(UTC)
        await users.update_one(
            match,
            {
                **release,
                "$set": {
                    "search_notice_sent_at": now,
                    "search_enabled_at": now + SEARCH_DELAY,
                },
            },
        )


async def run(container: Container, bot: Bot) -> None:
    """Deliver the campaign while it is running, until cancelled."""
    while True:
        try:
            if await send_next(container, bot):
                continue
        except Exception as e:
            sentry_sdk.capture_exception(e)
        await asyncio.sleep(1)
