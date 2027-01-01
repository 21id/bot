"""Invitation letters an administrator asked to resend from the web."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import sentry_sdk

from app.bootstrap import Container
from app.bot.utilities.invitations import send_invitation

from pymongo import ReturnDocument

STALE = timedelta(minutes=5)


async def _inviter(container: Container, request: dict[str, Any]) -> str | None:
    """Keep the name of whoever invited first; else name the administrator."""
    db = container.mongo.db
    letter = await db["mail_messages"].find_one(
        {"user_id": request["user_id"], "inviter": {"$ne": None}},
        {"inviter": 1},
        sort=[("created_at", -1)],
    )
    if letter:
        return str(letter["inviter"])
    admin = await db["user"].find_one(
        {"_id": request.get("requested_by")}, {"nickname": 1}
    )
    return admin.get("nickname") if admin else None


async def process_next(container: Container) -> bool:
    """Claim one queued request and send it; False when none waits."""
    requests = container.mongo.db["invitation_requests"]
    request = await requests.find_one_and_update(
        {"status": "queued"},
        {"$set": {"status": "sending", "claimed_at": datetime.now(UTC)}},
        sort=[("created_at", 1)],
        return_document=ReturnDocument.AFTER,
    )
    if request is None:
        return False
    user = await container.user_service.get_by_id(str(request["user_id"]))
    if not user:
        error: str | None = "not_found"
    elif user.is_verified:
        error = "already_registered"
    else:
        error = await send_invitation(
            container,
            user,
            await _inviter(container, request),
            str(request["_id"]),
        )
    update = {"status": "failed" if error else "sent", "finished_at": datetime.now(UTC)}
    if error:
        update["error_code"] = error
    await requests.update_one({"_id": request["_id"]}, {"$set": update})
    return True


async def recover(container: Container) -> None:
    """Close sends of a stopped process; a letter is never mailed twice."""
    db = container.mongo.db
    before = datetime.now(UTC) - STALE
    failed = {"status": "failed", "error_code": "unconfirmed"}
    await db["invitation_requests"].update_many(
        {"status": "sending", "claimed_at": {"$lt": before}},
        {"$set": {**failed, "finished_at": datetime.now(UTC)}},
    )
    await db["mail_messages"].update_many(
        {"status": "queued", "created_at": {"$lt": before}}, {"$set": failed}
    )


async def run(container: Container) -> None:
    """Send requested invitations until cancelled."""
    while True:
        try:
            if await process_next(container):
                await asyncio.sleep(1)
                continue
            await recover(container)
        except Exception as e:
            sentry_sdk.capture_exception(e)
        await asyncio.sleep(2)
