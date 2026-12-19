from datetime import datetime, UTC
from typing import Any

from app.infrastructure.mongodb.client import MongoClient

from pymongo.results import UpdateResult
from motor.motor_asyncio import AsyncIOMotorCursor


class ChatRepository:
    """Chats database repository."""

    def __init__(self, client: MongoClient | None) -> None:
        """Initialize Chat Repository."""
        # Params check
        if not all([client]):
            raise ValueError("MongoDB client is required")

        self.collection = client.chat()
        self.members = client.chat_members()

    def get_all(self) -> AsyncIOMotorCursor[dict]:
        """Get all chats."""
        return self.collection.find({})

    def get_all_public(self) -> AsyncIOMotorCursor[dict]:
        """Get all public chats."""
        return self.collection.find({"is_public": True})

    async def get_by_telegram_id(self, telegram_id: int) -> dict | None:
        """Get chat by its Telegram id."""
        return await self.collection.find_one({"chat_id": telegram_id})

    async def upsert(self, chat_data: dict, chat_id: int) -> dict | None:
        """Update or insert chat by chat_id."""
        return await self.collection.update_one(
            {"chat_id": chat_id}, {"$set": chat_data}, upsert=True
        )

    async def update(self, chat_id: int, update: dict[str, Any]) -> UpdateResult:
        """Updating chat."""
        return await self.collection.update_one({"chat_id": chat_id}, update)

    async def upsert_member(
        self,
        chat_id: int,
        user_id: int,
        username: str | None,
        full_name: str | None,
    ) -> None:
        """Store or refresh a tracked chat member."""
        await self.members.update_one(
            {"chat_id": chat_id, "user_id": user_id},
            {
                "$set": {
                    "username": username,
                    "full_name": full_name,
                    "updated_at": datetime.now(UTC),
                }
            },
            upsert=True,
        )

    async def remove_member(self, chat_id: int, user_id: int) -> None:
        """Forget a member who left or was removed from the chat."""
        await self.members.delete_one({"chat_id": chat_id, "user_id": user_id})

    def get_members(self, chat_id: int) -> AsyncIOMotorCursor[dict]:
        """Get all tracked members of a chat."""
        return self.members.find({"chat_id": chat_id})
