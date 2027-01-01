from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any, AsyncIterator
from uuid import uuid4

from app.infrastructure.mongodb.client import MongoClient

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError


class CommunityRepository:
    """Shared storage for community management and student activity."""

    def __init__(self, mongo: MongoClient) -> None:
        """Use the same collections as the management API."""
        self.db = mongo.db

    async def update_membership(
        self,
        community_id: str,
        user_id: str,
        telegram_id: int,
        joined: bool,
        at: datetime,
    ) -> bool:
        """Persist a transition and its event in one membership update."""
        key = {"community_id": community_id, "user_id": ObjectId(user_id)}
        collection = self.db["community_membership"]
        try:
            await collection.update_one(key, {"$setOnInsert": key}, upsert=True)
        except DuplicateKeyError:
            pass
        updated = await collection.update_one(
            {
                **key,
                "is_current": {"$ne": joined},
                "$or": [{"event_at": {"$lte": at}}, {"event_at": {"$exists": False}}],
            },
            {
                "$set": {
                    "is_current": joined,
                    "telegram_id": telegram_id,
                    "updated_at": datetime.now(UTC),
                    "event_at": at,
                    "joined_at" if joined else "left_at": at,
                },
                "$push": {
                    "unpublished_events": {
                        "_id": ObjectId(),
                        **key,
                        "telegram_id": telegram_id,
                        "action": "joined" if joined else "left",
                        "created_at": at,
                    }
                },
            },
        )
        return updated.modified_count == 1

    async def sync_membership_events(self) -> None:
        """Publish saved transitions and repair the legacy membership projection."""
        memberships = self.db["community_membership"]
        async for row in memberships.find({"unpublished_events.0": {"$exists": True}}):
            for event in row["unpublished_events"]:
                await self.db["community_membership_event"].update_one(
                    {"_id": event["_id"]}, {"$setOnInsert": event}, upsert=True
                )
            active = row["is_current"] and await self.db["chat"].find_one(
                {"community_id": row["community_id"]}, {"_id": 1}
            )
            await self.db["user"].update_one(
                {"_id": row["user_id"]},
                {
                    ("$addToSet" if active else "$pull"): {
                        "communities": row["community_id"]
                    }
                },
            )
            await memberships.update_one(
                {"_id": row["_id"], "event_at": row["event_at"]},
                {
                    "$pull": {
                        "unpublished_events": {
                            "_id": {
                                "$in": [
                                    event["_id"] for event in row["unpublished_events"]
                                ]
                            }
                        }
                    }
                },
            )

    async def attach(self, token: str, user_id: str, chat_id: int, title: str) -> bool:
        """Bind an expiring owner-specific token to one Telegram group."""
        key = sha256(token.encode()).hexdigest()
        subject = ObjectId(user_id)
        nonces = self.db["community_attach"]
        nonce = await nonces.find_one_and_update(
            {
                "_id": key,
                "user_id": subject,
                "expires_at": {"$gt": datetime.now(UTC)},
                "status": {"$ne": "attached"},
                "$or": [
                    {"telegram_chat_id": chat_id},
                    {"telegram_chat_id": {"$exists": False}},
                ],
            },
            {"$set": {"telegram_chat_id": chat_id}},
            return_document=ReturnDocument.AFTER,
        )
        if nonce is None:
            return False
        community_id = nonce["community_id"]
        draft = await self.db["community_drafts"].find_one(
            {"_id": community_id, "owner_id": subject}
        )
        chats = self.db["chat"]
        chat = await chats.find_one({"chat_id": chat_id})
        if draft is None and (chat is None or chat.get("community_id") != community_id):
            return False
        try:
            actual = await chats.find_one_and_update(
                {
                    "chat_id": chat_id,
                    "$or": [{"owner_id": None}, {"owner_id": subject}],
                },
                {
                    "$set": {
                        "owner_id": subject,
                        "is_configured": True,
                        "telegram_active": True,
                    },
                    "$setOnInsert": {
                        "community_id": community_id,
                        "title": draft.get("title") or title if draft else title,
                    },
                },
                upsert=True,
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError:
            return False
        if actual is None:
            return False
        await nonces.update_one(
            {"_id": key},
            {
                "$set": {
                    "status": "attached",
                    "attached_community_id": actual["community_id"],
                    "attached_at": datetime.now(UTC),
                }
            },
        )
        await self.db["community_drafts"].delete_one(
            {"_id": community_id, "owner_id": subject}
        )
        return True

    async def sync_managers(
        self, chat_id: int, user_ids: list[str], restrict_ids: list[str] | None = None
    ) -> None:
        """Replace Telegram-derived managers and preserve manual grants."""
        await self.db["chat"].update_one(
            {"chat_id": chat_id, "is_configured": {"$ne": False}},
            {
                "$set": {
                    "telegram_manager_ids": [ObjectId(uid) for uid in user_ids],
                    "telegram_restrict_ids": [
                        ObjectId(uid) for uid in restrict_ids or []
                    ],
                }
            },
        )

    async def sync_owner(self, chat_id: int, owner_id: str | None) -> None:
        """Follow Telegram ownership; never claims a group nobody attached."""
        await self.db["chat"].update_one(
            {"chat_id": chat_id, "owner_id": {"$ne": None}},
            {"$set": {"owner_id": ObjectId(owner_id) if owner_id else None}},
        )

    async def set_bot_status(self, chat_id: int, active: bool) -> None:
        """Record removal without deleting group configuration or history."""
        update: dict[str, Any] = {"telegram_active": active}
        if not active:
            update["telegram_manager_ids"] = []
            update["telegram_restrict_ids"] = []
        await self.db["chat"].update_one({"chat_id": chat_id}, {"$set": update})

    async def set_announcement_consent(
        self, community_id: str, user_id: str, opted_in: bool
    ) -> bool:
        """Set consent on an existing membership."""
        result = await self.db["community_membership"].update_one(
            {"community_id": community_id, "user_id": ObjectId(user_id)},
            {"$set": {"announcements_opt_in": opted_in}},
        )
        return result.matched_count == 1

    async def revoke_announcement_consent(self, user_id: str) -> None:
        """Disable former-member announcements across all communities."""
        await self.db["community_membership"].update_many(
            {"user_id": ObjectId(user_id), "announcements_opt_in": True},
            {"$set": {"announcements_opt_in": False}},
        )

    def audience(
        self, community_id: str, former: bool
    ) -> AsyncIterator[dict[str, Any]]:
        """Find current members or former members who opted in."""
        match: dict[str, Any] = {"community_id": community_id, "is_current": not former}
        if former:
            match["announcements_opt_in"] = True
        return self.db["community_membership"].find(match).sort("_id")

    async def eligible_recipient(
        self, community_id: str, user_id: ObjectId, former: bool
    ) -> bool:
        """Recheck live membership and consent immediately before delivery."""
        match: dict[str, Any] = {
            "community_id": community_id,
            "user_id": user_id,
            "is_current": not former,
        }
        if former:
            match["announcements_opt_in"] = True
        return bool(await self.db["community_membership"].find_one(match, {"_id": 1}))

    async def reserve_delivery(
        self, announcement_id: ObjectId, user_id: ObjectId
    ) -> bool:
        """Reserve one send per recipient before contacting Telegram."""
        try:
            await self.db["community_announcement_delivery"].insert_one(
                {
                    "announcement_id": announcement_id,
                    "user_id": user_id,
                    "status": "sending",
                }
            )
        except DuplicateKeyError:
            return False
        return True

    async def finish_delivery(
        self, announcement_id: ObjectId, user_id: ObjectId, delivered: bool
    ) -> None:
        """Record an individual send result."""
        await self.db["community_announcement_delivery"].update_one(
            {"announcement_id": announcement_id, "user_id": user_id},
            {"$set": {"status": "done" if delivered else "failed"}},
        )

    async def announcement_counts(self, announcement_id: ObjectId) -> tuple[int, int]:
        """Count confirmed deliveries and failed or interrupted sends."""
        deliveries = self.db["community_announcement_delivery"]
        successful = await deliveries.count_documents(
            {"announcement_id": announcement_id, "status": "done"}
        )
        unsuccessful = await deliveries.count_documents(
            {"announcement_id": announcement_id, "status": {"$ne": "done"}}
        )
        return successful, unsuccessful

    async def store_id_post(
        self, community_id: str, user_id: str, chat_id: int, message_id: int
    ) -> None:
        """Save the identifiers needed to edit a published ID card."""
        await self.db["community_id_post"].update_one(
            {"chat_id": chat_id, "message_id": message_id},
            {"$set": {"community_id": community_id, "user_id": ObjectId(user_id)}},
            upsert=True,
        )

    def id_posts(self, user_id: ObjectId) -> AsyncIterator[dict[str, Any]]:
        """Find all recorded ID posts for a student."""
        return self.db["community_id_post"].find({"user_id": user_id})

    async def request_id_refresh(self, user_id: str) -> None:
        """Schedule an edit of prior identification messages."""
        now = datetime.now(UTC)
        await self.db["community_id_refresh"].update_one(
            {"_id": ObjectId(user_id)},
            {
                "$set": {"status": "pending", "updated_at": now},
                "$setOnInsert": {"created_at": now},
                "$inc": {"revision": 1},
                "$unset": {"claim": "", "claimed_at": ""},
            },
            upsert=True,
        )

    async def claim(self, queue: str) -> dict[str, Any] | None:
        """Lease one job and recover claims abandoned by a stopped worker."""
        now = datetime.now(UTC)
        result: dict[str, Any] | None = await self.db[queue].find_one_and_update(
            {
                "$or": [
                    {"status": "pending"},
                    {
                        "status": "running",
                        "claimed_at": {"$lt": now - timedelta(minutes=5)},
                    },
                ],
            },
            {"$set": {"status": "running", "claim": str(uuid4()), "claimed_at": now}},
            sort=[("created_at", 1)],
            return_document=ReturnDocument.AFTER,
        )
        return result

    async def finish(
        self, queue: str, job: dict[str, Any], status: str, **details: object
    ) -> None:
        """Complete a job only while its claim is current."""
        await self.db[queue].update_one(
            {"_id": job["_id"], "claim": job["claim"]},
            {"$set": {"status": status, "finished_at": datetime.now(UTC), **details}},
        )

    async def renew(self, queue: str, job: dict[str, Any]) -> bool:
        """Extend a live lease before the next external action."""
        result = await self.db[queue].update_one(
            {"_id": job["_id"], "claim": job["claim"], "status": "running"},
            {"$set": {"claimed_at": datetime.now(UTC)}},
        )
        return result.matched_count == 1

    async def log_student_event(
        self, subject: str | None, event: str, outcome: str
    ) -> None:
        """Record a student event without storing secrets or contact details."""
        if subject and ObjectId.is_valid(subject):
            await self.db["student_events"].insert_one(
                {
                    "subject": ObjectId(subject),
                    "event": event,
                    "outcome": outcome,
                    "at": datetime.now(UTC),
                }
            )

    async def student_cancelled(
        self, subject: str, kind: str, initiated: datetime
    ) -> bool:
        """Check whether an action has been cancelled since it began."""
        if not ObjectId.is_valid(subject):
            return False
        return bool(
            await self.db["student_cancellations"].find_one(
                {
                    "subject": ObjectId(subject),
                    "kind": kind,
                    "created_at": {"$gte": initiated},
                },
                {"_id": 1},
            )
        )

    async def migration_started(
        self, key: str, subject: str, at: datetime, ttl: int
    ) -> None:
        """Index a pending bot migration without storing its code."""
        await self.db["student_pending_migrations"].replace_one(
            {"_id": key},
            {
                "_id": key,
                "subject": ObjectId(subject),
                "status": "pending",
                "created_at": at,
                "expires_at": at + timedelta(seconds=ttl),
            },
            upsert=True,
        )

    async def migration_finished(
        self, key: str, status: str, cutoff: datetime | None = None
    ) -> None:
        """Mark one migration terminal."""
        match: dict[str, Any] = {"_id": key, "status": "pending"}
        if cutoff is not None:
            match["created_at"] = {"$lte": cutoff}
        await self.db["student_pending_migrations"].update_one(
            match, {"$set": {"status": status}}
        )

    def pending_migrations(
        self, subject: ObjectId, at: datetime
    ) -> AsyncIterator[dict[str, Any]]:
        """Find challenges initiated before the cancellation cutoff."""
        return self.db["student_pending_migrations"].find(
            {"subject": subject, "status": "pending", "created_at": {"$lte": at}}
        )

    async def get_auth_attempt(self, attempt_id: str) -> dict[str, Any] | None:
        """Read the timestamp from the auth-api attempt without its OTP hash."""
        result: dict[str, Any] | None = await self.db["auth_attempt"].find_one(
            {"_id": attempt_id}, {"created_at": 1, "user_id": 1, "status": 1}
        )
        return result
