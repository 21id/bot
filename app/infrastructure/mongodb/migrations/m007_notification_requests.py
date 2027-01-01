from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase


async def migrate(db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
    """Index notification history by sender and recipient."""
    collection = db["notification_request"]
    await collection.create_index([("sender_id", 1), ("created_at", -1)])
    await collection.create_index([("recipient_id", 1), ("created_at", -1)])
