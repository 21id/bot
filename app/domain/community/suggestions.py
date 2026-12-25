"""Student suggestions of communities, shared with the web API."""

import re
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument

DAILY_LIMIT = 5
TITLE_LIMIT = 100
NOTE_LIMIT = 1000
REASON_LIMIT = 500

_LINK = re.compile(
    r"(?:https://)?t\.me/"
    r"(?:(?P<name>[A-Za-z][A-Za-z0-9_]{3,31})|(?:\+|joinchat/)(?P<invite>[\w-]{10,64}))"
    r"/?",
    re.ASCII,
)


def parse_link(text: str) -> str | None:
    """Return the canonical form of a t.me group link, or None if invalid."""
    match = _LINK.fullmatch(text.strip())
    if not match:
        return None
    if invite := match["invite"]:
        return f"https://t.me/+{invite}"
    name = match["name"].lower()
    return None if name == "joinchat" else f"https://t.me/{name}"


class Suggestions:
    """The community_suggestions collection."""

    def __init__(self, db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
        """Bind to the shared database."""
        self.collection = db["community_suggestions"]

    async def duplicate(self, link: str) -> bool:
        """Check whether this link already waits for review or was approved."""
        # Public usernames ignore case, invite hashes do not
        query: str | dict[str, str] = link
        if not link.startswith("https://t.me/+"):
            query = {"$regex": f"^{re.escape(link)}/?$", "$options": "i"}
        found = await self.collection.find_one(
            {"link": query, "status": {"$in": ["pending", "approved"]}}, {"_id": 1}
        )
        return found is not None

    async def limit_reached(self, user_id: str) -> bool:
        """Check the daily limit, counted together with web suggestions."""
        since = datetime.now(UTC) - timedelta(days=1)
        count = await self.collection.count_documents(
            {"user_id": ObjectId(user_id), "created_at": {"$gt": since}}
        )
        return count >= DAILY_LIMIT

    async def add(
        self, user_id: str, title: str, link: str, note: str
    ) -> dict[str, Any]:
        """Store a new suggestion waiting for review."""
        row: dict[str, Any] = {
            "_id": str(uuid4()),
            "user_id": ObjectId(user_id),
            "title": title,
            "link": link,
            "note": note,
            "status": "pending",
            "reviewed_by": None,
            "reason": None,
            "created_at": datetime.now(UTC),
            "reviewed_at": None,
        }
        await self.collection.insert_one(row)
        return row

    async def decide(
        self,
        suggestion_id: str,
        status: str,
        reviewer: str | None,
        reason: str | None = None,
    ) -> bool:
        """Approve or reject, only while the suggestion is still pending."""
        result = await self.collection.update_one(
            {"_id": suggestion_id, "status": "pending"},
            {
                "$set": {
                    "status": status,
                    "reason": reason,
                    "reviewed_by": ObjectId(reviewer) if reviewer else None,
                    "reviewed_at": datetime.now(UTC),
                }
            },
        )
        return result.modified_count == 1

    async def claim_result(
        self, suggestion_id: str | None = None
    ) -> dict[str, Any] | None:
        """Take one reviewed suggestion whose author has not been told yet."""
        match: dict[str, Any] = {
            "status": {"$in": ["approved", "rejected"]},
            "notified_at": None,
        }
        if suggestion_id:
            match["_id"] = suggestion_id
        row: dict[str, Any] | None = await self.collection.find_one_and_update(
            match,
            {"$set": {"notified_at": datetime.now(UTC)}},
            return_document=ReturnDocument.AFTER,
        )
        return row

    async def release_result(self, suggestion_id: str) -> None:
        """Let a result be delivered again after a temporary failure."""
        await self.collection.update_one(
            {"_id": suggestion_id}, {"$unset": {"notified_at": ""}}
        )
