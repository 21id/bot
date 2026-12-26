"""Peer notifications, reports, blocks and pauses shared with the web API.

User ids arrive as strings and are stored as ``ObjectId`` like the web stores them.
"""

import re
from datetime import datetime, timedelta, UTC
from typing import Any

from app.infrastructure.mongodb.client import MongoClient

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

Document = dict[str, Any]


def _active_pause(sender_id: str) -> Document:
    return {
        "_id": ObjectId(sender_id),
        "resolved_by": None,
        "$or": [{"until": None}, {"until": {"$gt": datetime.now(UTC)}}],
    }


class NotificationRepository:
    """Store peer actions and the safety records that limit them."""

    def __init__(self, client: MongoClient) -> None:
        """Initialize the peer collections."""
        db = client.db
        self.actions = db["peer_actions"]
        self.reports = db["peer_reports"]
        self.pauses = db["notification_pauses"]
        self.blocks = db["user_blocks"]
        self.users = db["user"]
        self.profiles = db["web_profiles"]
        self.tribes = db["web_tribes"]
        self.school_tribes = db["web_school_tribe_memberships"]
        self.chats = db["chat"]
        self.messages = db["delegated_messages"]

    async def insert_action(self, action: Document) -> bool:
        """Persist an action once even if Telegram repeats a callback."""
        try:
            await self.actions.insert_one(action)
        except DuplicateKeyError:
            return False
        return True

    async def claim_action(self) -> Document | None:
        """Atomically take the oldest pending action."""
        action: Document | None = await self.actions.find_one_and_update(
            {"status": "pending"},
            {"$set": {"status": "processing"}},
            sort=[("created_at", 1)],
            return_document=ReturnDocument.AFTER,
        )
        return action

    async def finish_action(
        self, action_id: str, status: str, error_code: str | None
    ) -> None:
        """Record the outcome of an action."""
        await self.actions.update_one(
            {"_id": action_id},
            {
                "$set": {
                    "status": status,
                    "error_code": error_code,
                    "finished_at": datetime.now(UTC),
                }
            },
        )

    async def requeue_action(self, action_id: str) -> None:
        """Put a claimed action back for the worker."""
        await self.actions.update_one(
            {"_id": action_id}, {"$set": {"status": "pending"}}
        )

    async def actions_since(self, sender_id: str, window: timedelta) -> int:
        """Count the sender's actions, whoever created them."""
        return await self.actions.count_documents(
            {
                "from_user_id": ObjectId(sender_id),
                "created_at": {"$gt": datetime.now(UTC) - window},
            }
        )

    async def unmark(self, action_id: str, field: str) -> None:
        """Clear a timestamp set by ``mark_once``."""
        await self.actions.update_one({"_id": action_id}, {"$set": {field: None}})

    async def get_action(self, action_id: str, to_user_id: str) -> Document | None:
        """Return an action only to the student it was addressed to."""
        action: Document | None = await self.actions.find_one(
            {"_id": action_id, "to_user_id": ObjectId(to_user_id)}
        )
        return action

    async def mark_once(self, action_id: str, to_user_id: str, field: str) -> bool:
        """Set a timestamp on an action; true only for the first call."""
        result = await self.actions.update_one(
            {"_id": action_id, "to_user_id": ObjectId(to_user_id), field: None},
            {"$set": {field: datetime.now(UTC)}},
        )
        return result.modified_count == 1

    async def add_report(
        self,
        reporter_id: str,
        sender_id: str,
        source: str,
        app_id: str | None,
        action_id: str,
    ) -> bool:
        """Store a report; false when this student already reported the message."""
        key = {
            "reporter_id": ObjectId(reporter_id),
            "sender_id": ObjectId(sender_id),
            "action_id": action_id,
        }
        try:
            result = await self.reports.update_one(
                key,
                {
                    "$setOnInsert": {
                        "source": source,
                        "app_id": app_id,
                        "created_at": datetime.now(UTC),
                        "resolved_at": None,
                    }
                },
                upsert=True,
            )
        except DuplicateKeyError:
            return False
        return result.upserted_id is not None

    async def reporters(self, sender_id: str, window: timedelta) -> int:
        """Count distinct students with an open report about this sender."""
        return len(
            await self.reports.distinct(
                "reporter_id",
                {
                    "sender_id": ObjectId(sender_id),
                    "resolved_at": None,
                    "created_at": {"$gte": datetime.now(UTC) - window},
                },
            )
        )

    async def is_paused(self, sender_id: str) -> bool:
        """Check for an active report pause."""
        return await self.pauses.find_one(_active_pause(sender_id)) is not None

    async def pause(self, sender_id: str, reason: str) -> None:
        """Pause a sender until an administrator reviews."""
        await self.pauses.replace_one(
            {"_id": ObjectId(sender_id)},
            {
                "reason": reason,
                "created_at": datetime.now(UTC),
                "until": None,
                "resolved_by": None,
            },
            upsert=True,
        )

    async def resolve(self, sender_id: str, resolved_by: str) -> None:
        """Lift a report pause and close the reports behind it."""
        await self.pauses.update_one(
            {"_id": ObjectId(sender_id), "resolved_by": None},
            {"$set": {"resolved_by": resolved_by}},
        )
        await self.reports.update_many(
            {"sender_id": ObjectId(sender_id), "resolved_at": None},
            {"$set": {"resolved_at": datetime.now(UTC)}},
        )

    async def is_blocked(
        self, user_id: str, sender_id: str, app_id: str | None = None
    ) -> bool:
        """Check whether the student blocked this sender or app."""
        blocked: list[Document] = [
            {"blocked_kind": "user", "blocked_id": ObjectId(sender_id)}
        ]
        if app_id:
            blocked.append({"blocked_kind": "app", "blocked_id": app_id})
        return (
            await self.blocks.find_one({"user_id": ObjectId(user_id), "$or": blocked})
            is not None
        )

    async def block(self, user_id: str, kind: str, blocked_id: str) -> None:
        """Block a student or an app."""
        key = {
            "user_id": ObjectId(user_id),
            "blocked_kind": kind,
            "blocked_id": ObjectId(blocked_id) if kind == "user" else blocked_id,
        }
        await self.blocks.update_one(
            key, {"$setOnInsert": {"created_at": datetime.now(UTC)}}, upsert=True
        )

    async def user(self, user_id: str) -> Document | None:
        """Return the raw account document."""
        document: Document | None = await self.users.find_one(
            {"_id": ObjectId(user_id)}
        )
        return document

    async def searchable_ids(self, user_ids: list[str]) -> set[str]:
        """Return which of these students may appear in search."""
        cursor = self.users.find(
            {
                "_id": {"$in": [ObjectId(user_id) for user_id in user_ids]},
                "is_verified": True,
                "search_enabled_at": {"$lte": datetime.now(UTC)},
                # An administrator may hide a student from search
                "search_hidden": {"$ne": True},
            },
            {"_id": 1},
        )
        return {str(document["_id"]) async for document in cursor}

    async def by_username(self, username: str) -> Document | None:
        """Find an account by its stored Telegram username, ignoring case."""
        document: Document | None = await self.users.find_one(
            {
                "telegram_username": {
                    "$regex": f"^{re.escape(username)}$",
                    "$options": "i",
                }
            }
        )
        return document

    async def set_bot_blocked(self, telegram_id: int, blocked: bool) -> None:
        """Remember whether the student can currently receive bot messages."""
        await self.users.update_one(
            {"telegram_id": telegram_id},
            {"$set": {"bot_blocked_at": datetime.now(UTC) if blocked else None}},
        )

    async def set_app_notices(self, user_id: str, enabled: bool) -> None:
        """Store the app notification preference shared with the web."""
        await self.users.update_one(
            {"_id": ObjectId(user_id)}, {"$set": {"app_invites_opt_in": enabled}}
        )

    async def profile(self, user_id: str) -> Document:
        """Return the web profile, or an empty one."""
        return await self.profiles.find_one({"_id": ObjectId(user_id)}) or {}

    async def set_sharing(self, user_id: str, kind: str, value: str) -> None:
        """Change who sees one contact kind."""
        await self.profiles.update_one(
            {"_id": ObjectId(user_id)},
            {"$set": {f"contact_sharing.{kind}": value}},
            upsert=True,
        )

    async def tribe(self, user_id: str, campus: str) -> str | None:
        """Return the tribe: a fresh School 21 membership wins over admin lists."""
        member = await self.school_tribes.find_one(
            {
                "_id": ObjectId(user_id),
                "campus": campus,
                "expires_at": {"$gt": datetime.now(UTC)},
            }
        )
        if member:
            return str(member["tribe_name"])
        tribe = await self.tribes.find_one(
            {"campus": campus, "members": ObjectId(user_id)}, {"name": 1}
        )
        return tribe.get("name") if tribe else None

    async def community_title(self, community_id: str) -> str | None:
        """Return the title of a community chat."""
        chat = await self.chats.find_one({"community_id": community_id}, {"title": 1})
        return chat.get("title") if chat else None

    async def delegated(self, message_id: str, to_user_id: str) -> Document | None:
        """Return an app message only to its recipient."""
        message: Document | None = await self.messages.find_one(
            {"_id": message_id, "to_user_id": ObjectId(to_user_id)}
        )
        return message
