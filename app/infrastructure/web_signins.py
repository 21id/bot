"""Portal requests to sign in with Telegram, shared with the web API.

The web API creates a request and reads the answer. The bot records which Telegram
account answered it and the nickname it brought, and lets that account undo it.
"""

import re
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any

from app.infrastructure.mongodb.client import MongoClient

from pymongo import ReturnDocument

_PAYLOAD = re.compile(r"si_([0-9a-f]{32})_([A-Za-z0-9_-]{22})")
# Time left to ask for the email code, and how long the row outlives it
_TO_PROVE = timedelta(minutes=10)
_KEPT = timedelta(hours=1)


class WebSignins:
    """Answer sign-in requests opened from the portal."""

    def __init__(self, mongo: MongoClient) -> None:
        """Bind the shared collection."""
        self.rows = mongo.db["web_telegram_signins"]
        self.codes = mongo.db["web_logins"]
        self.sessions = mongo.db["web_devices"]
        self.revocations = mongo.db["web_signin_revocations"]
        self.handoffs = mongo.db["web_handoffs"]

    async def claim(
        self, payload: str, telegram_id: int, username: str | None
    ) -> dict[str, Any] | None:
        """Give a live request to the first Telegram account that opens its link.

        A second account stops the request, and the page offers a new link.
        """
        match = _PAYLOAD.fullmatch(payload)
        if not match:
            return None
        key, token = match.groups()
        live = {
            "_id": key,
            "token": sha256(token.encode()).hexdigest(),
            "expires_at": {"$gt": datetime.now(UTC)},
        }
        row: dict[str, Any] | None = await self.rows.find_one_and_update(
            {
                **live,
                "state": {"$in": ["pending", "opened", "nickname"]},
                "telegram_id": {"$in": [None, telegram_id]},
            },
            {
                "$set": {
                    "state": "opened",
                    "telegram_id": telegram_id,
                    "telegram_username": username,
                    "telegram_label": (
                        f"@{username}" if username else f"ID {telegram_id}"
                    ),
                }
            },
            return_document=ReturnDocument.AFTER,
        )
        if not row:
            await self.rows.update_one(
                {
                    **live,
                    "state": {"$in": ["opened", "nickname", "confirmed"]},
                    "telegram_id": {"$ne": telegram_id},
                },
                {"$set": {"state": "taken"}},
            )
        return row

    async def move(
        self, key: str, telegram_id: int, source: str, fields: dict[str, Any]
    ) -> dict[str, Any] | None:
        """Change a live request of this account that is still in `source`."""
        row: dict[str, Any] | None = await self.rows.find_one_and_update(
            {
                "_id": key,
                "telegram_id": telegram_id,
                "state": source,
                "expires_at": {"$gt": datetime.now(UTC)},
            },
            {"$set": fields},
            return_document=ReturnDocument.AFTER,
        )
        return row

    async def confirm(
        self,
        key: str,
        telegram_id: int,
        source: str,
        nickname: str,
        registered: bool = False,
    ) -> bool:
        """Hand the nickname over, as a claim the school email code has to prove.

        `registered`: the bot itself verified this account as that student.
        """
        expires = datetime.now(UTC) + _TO_PROVE
        fields = {
            "state": "confirmed",
            "nickname": nickname.lower(),
            "registered": registered,
            "expires_at": expires,
            "purge_at": expires + _KEPT,
        }
        return await self.move(key, telegram_id, source, fields) is not None

    async def deny(self, key: str, telegram_id: int, language: str) -> str | None:
        """End the request: "this was not me".

        When it already signed somebody in, the web API is asked to take that back.
        The student's own Telegram (`full`, decided at sign-in) signs the account
        out everywhere and gets "undoing"; any other one ends only the session this
        request opened and gets "ended", as when nobody was signed in. "handling"
        means it was asked before, None that the request is not this account's.
        """
        own = {"_id": key, "telegram_id": telegram_id}
        row = await self.rows.find_one_and_update(
            {**own, "queued": {"$ne": True}}, {"$set": {"state": "denied"}}
        )
        if not row:
            return "handling" if await self.rows.find_one(own) else None
        await self.codes.delete_many({"telegram_request": key})
        if not (session := row.get("session")):
            return "ended"
        full = row["full"]
        await self.revocations.update_one(
            {"_id": key},
            {
                "$setOnInsert": {
                    "subject": row["subject"],
                    "session": session,
                    "full": full,
                    "since": row["signed_at"],
                    "had_telegram": row["had_telegram"],
                    "telegram_id": telegram_id,
                    "language": language,
                    "status": "pending",
                    "attempts": 0,
                    "next_attempt_at": datetime.now(UTC),
                    "changes": [],
                }
            },
            upsert=True,
        )
        # Marked only once queued, so that a failure in between can be retried
        await self.rows.update_one(own, {"$set": {"queued": True}})
        member = f"members.{row['subject']}"
        which = {} if full else {"_id": session}
        await self.sessions.update_many(
            {**which, member: {"$exists": True}}, {"$unset": {member: ""}}
        )
        await self.sessions.delete_many({"members": {}})
        # A pass to an app, made moments ago and not used yet
        await self.handoffs.delete_many({"subject": row["subject"]})
        return "undoing" if full else "ended"
