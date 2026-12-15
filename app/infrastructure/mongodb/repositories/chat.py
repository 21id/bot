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
        # Params check
        if client is None:
            raise ValueError("MongoDB client is required")

        self.collection: AsyncIOMotorCollection[dict[str, Any]] = client.chat()

    def get_all(
        self, offset: int = 0, limit: int = 0
    ) -> AsyncIOMotorCursor[dict[str, Any]]:
        """Get all chats."""
        return self.collection.find({}).sort("_id").skip(offset).limit(limit)

    def get_all_public(self) -> AsyncIOMotorCursor[dict[str, Any]]:
        """Get all public chats."""
        return self.collection.find(
            {"is_public": True, "is_configured": {"$ne": False}}
        )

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
