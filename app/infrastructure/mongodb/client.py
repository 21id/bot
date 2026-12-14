from typing import Any

from motor.motor_asyncio import AsyncIOMotorClient, AsyncIOMotorCollection


class MongoClient:
    """MongoDB client."""

    def __init__(self, uri: str, db_name: str) -> None:
        """Initialize MongoDB client."""
        # Params check
        if not all([uri, db_name]):
            raise ValueError("uri and db_name are required")

        self.client = AsyncIOMotorClient(uri, tz_aware=True)
        self.db = self.client[db_name]

    def users(self) -> AsyncIOMotorCollection:
        """Return users collection from database."""
        return self.db["user"]

    def campus(self) -> AsyncIOMotorCollection:
        """Return campus collection from database."""
        return self.db["campus"]

    def chat(self) -> AsyncIOMotorCollection:
        """Return chats collection from database."""
        return self.db["chat"]

    def mass_invite(self) -> AsyncIOMotorCollection[dict[str, Any]]:
        """Return mass-invite links collection from database."""
        return self.db["mass_invite"]

    def notification_requests(self) -> AsyncIOMotorCollection[dict[str, Any]]:
        """Return notification requests collection from database."""
        return self.db["notification_request"]
