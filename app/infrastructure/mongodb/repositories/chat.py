from uuid import uuid4
from typing import Any

from app.infrastructure.mongodb.client import MongoClient

from bson import ObjectId
from pymongo import ReturnDocument
from pymongo.results import UpdateResult
from motor.motor_asyncio import AsyncIOMotorCollection, AsyncIOMotorCursor


class ChatRepository:
    """Chats database repository."""

    def __init__(self, client: MongoClient | None) -> None:
        """Initialize Chat Repository."""
        if client is None:
            raise ValueError("MongoDB client is required")

        self.collection: AsyncIOMotorCollection[dict[str, Any]] = client.chat()
        self.memberships = client.db["community_membership"]

    def get_all(
        self, offset: int = 0, limit: int = 0
    ) -> AsyncIOMotorCursor[dict[str, Any]]:
        """Get all chats."""
        return self.collection.find({}).sort("_id").skip(offset).limit(limit)

    async def get_visible(
        self, user_id: str | None, everything: bool
    ) -> AsyncIOMotorCursor[dict[str, Any]]:
        """Get the configured chats a student may find."""
        query: dict[str, Any] = {"is_configured": {"$ne": False}}
        if not everything:
            seen: list[dict[str, Any]] = [{"visibility": "public"}]
            if user_id is not None:
                user = ObjectId(user_id)
                joined = await self.memberships.distinct(
                    "community_id", {"user_id": user, "is_current": True}
                )
                seen.append({"community_id": {"$in": joined}})
                for field in ("owner_id", "manager_ids", "telegram_manager_ids"):
                    seen.append({field: user})
            query["$or"] = seen
        return self.collection.find(query)

    async def is_member(self, community_id: str, user_id: str) -> bool:
        """Check for a current membership."""
        match = {
            "community_id": community_id,
            "user_id": ObjectId(user_id),
            "is_current": True,
        }
        return bool(await self.memberships.find_one(match, {"_id": 1}))

    async def set_telegram_link(self, chat_id: int, link: str, invite: bool) -> bool:
        """Store the link unless an invite would become public."""
        match: dict[str, Any] = {"chat_id": chat_id}
        if invite:
            match["visibility"] = {"$ne": "public"}
        result = await self.collection.update_one(
            match, {"$set": {"telegram_link": link}}
        )
        return result.matched_count == 1

    async def get_by_telegram_id(self, telegram_id: int) -> dict[str, Any] | None:
        """Get chat by its Telegram id."""
        return await self.collection.find_one({"chat_id": telegram_id})

    async def get_by_community_id(self, community_id: str) -> dict[str, Any] | None:
        """Find a configured Telegram community by its durable public ID."""
        return await self.collection.find_one({"community_id": community_id})

    async def register(
        self, chat_id: int, title: str | None, configured: bool
    ) -> dict[str, Any]:
        """Insert a chat or enable it without overwriting its settings."""
        insert_data: dict[str, Any] = {"title": title, "community_id": str(uuid4())}
        update = {"$setOnInsert": insert_data}
        if configured:
            update["$set"] = {"is_configured": True}
        else:
            insert_data["is_configured"] = False

        document: dict[str, Any] | None = await self.collection.find_one_and_update(
            {"chat_id": chat_id},
            update,
            upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        if document is None:
            raise RuntimeError("Chat registration did not return a document")
        return document

    async def delete(
        self, chat_id: int, expected_id: str | None
    ) -> dict[str, Any] | None:
        """Delete the chat if its identity still matches."""
        match: dict[str, Any] = {"chat_id": chat_id}
        if expected_id:
            match["_id"] = ObjectId(expected_id)
        document: dict[str, Any] | None = await self.collection.find_one_and_delete(
            match
        )
        return document

    async def update(self, chat_id: int, update: dict[str, Any]) -> UpdateResult:
        """Updating chat."""
        return await self.collection.update_one({"chat_id": chat_id}, update)
