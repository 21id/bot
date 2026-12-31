from datetime import datetime
import re
from typing import Any
from bson import ObjectId

from app.infrastructure.mongodb.client import MongoClient

from pymongo.results import UpdateResult, InsertOneResult
from motor.motor_asyncio import AsyncIOMotorCursor


class UserRepository:
    """Users database repository."""

    def __init__(self, client: MongoClient | None) -> None:
        """Initialize User Repository."""
        if not all([client]):
            raise ValueError("MongoDB client is required")

        self.collection = client.users()

    async def get_by_telegram_id(self, telegram_id: int) -> dict | None:
        """Get user by his Telegram id."""
        return await self.collection.find_one({"telegram_id": telegram_id})

    async def linked_telegram_ids(self) -> list[int]:
        """Return distinct Telegram ids of all users with a linked account."""
        ids: list[int] = await self.collection.distinct(
            "telegram_id", {"telegram_id": {"$type": ["int", "long"]}}
        )
        return ids

    async def get_by_id(self, user_id: str) -> dict[str, Any] | None:
        """Return the user with this 21ID subject."""
        document: dict[str, Any] | None = await self.collection.find_one(
            {"_id": ObjectId(user_id)}
        )
        return document

    async def get_by_nickname(self, nickname: str) -> dict | None:
        """Get user by his Platform's nickname."""
        return await self.collection.find_one({"nickname": nickname})

    async def get_by_invite_otp(self, invite_otp: str) -> dict | None:
        """Get user by invitation OTP."""
        return await self.collection.find_one({"invite_otp": invite_otp})

    def search_by_nickname(
        self, partial_nickname: str, limit: int = 20
    ) -> AsyncIOMotorCursor[dict]:
        """Searching user by his Platform's nickname."""
        return self.collection.find(
            {"nickname": {"$regex": re.escape(partial_nickname), "$options": "i"}}
        ).limit(limit)

    async def restore_invite(
        self,
        nickname: str,
        token: str,
        previous: str | None,
        expires_at: datetime | None,
    ) -> None:
        """Put back the invite that `token` replaced."""
        key = {"nickname": nickname, "invite_otp": token, "is_verified": {"$ne": True}}
        if previous is None:
            await self.collection.update_one(
                key, {"$unset": {"invite_otp": "", "invite_expires_at": ""}}
            )
        else:
            await self.collection.update_one(
                key,
                {"$set": {"invite_otp": previous, "invite_expires_at": expires_at}},
            )

    async def delete_invited(self, nickname: str, token: str) -> None:
        """Remove an unverified profile that exists only for this invite."""
        await self.collection.delete_one(
            {"nickname": nickname, "invite_otp": token, "is_verified": {"$ne": True}}
        )

    async def upsert_by_uuid(
        self, user_data: dict, user_uuid: str | None = None
    ) -> UpdateResult | InsertOneResult:
        """Upsert (create or update) user from User model."""
        # If ID is present, we exclude it from data and update object by it
        if user_uuid:
            return await self.collection.update_one(
                {"_id": ObjectId(user_uuid)}, {"$set": user_data}
            )
        else:
            return await self.collection.insert_one(user_data)

    async def update(
        self,
        user_id: str,
        update: dict[str, Any],
        *,
        conditions: dict[str, object] | None = None,
    ) -> UpdateResult:
        """Update a user if optional preconditions still hold."""
        return await self.collection.update_one(
            {"_id": ObjectId(user_id), **(conditions or {})}, update
        )

    async def remove_community(self, community_id: str) -> None:
        """Remove one community from all profiles."""
        await self.collection.update_many(
            {"communities": community_id}, {"$pull": {"communities": community_id}}
        )
