from datetime import datetime, UTC
from typing import Any

from app.infrastructure.mongodb.client import MongoClient

from pymongo.errors import DuplicateKeyError


class NotificationRepository:
    """Store student notification requests and their delivery outcomes."""

    def __init__(self, client: MongoClient) -> None:
        """Initialize the notification request repository."""
        self.collection = client.notification_requests()

    async def insert(self, request: dict[str, Any]) -> bool:
        """Persist a request once even if Telegram repeats a callback."""
        try:
            await self.collection.insert_one(request)
        except DuplicateKeyError:
            return False
        return True

    async def finish(self, request_id: str, status: str) -> None:
        """Record the outcome of a request."""
        await self.collection.update_one(
            {"_id": request_id},
            {"$set": {"status": status, "completed_at": datetime.now(UTC)}},
        )
