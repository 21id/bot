from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase


async def migrate(db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
    """Index the broadcast queues."""
    deliveries = db["broadcast_deliveries"]
    await deliveries.create_index(
        [("status", 1), ("reason", -1), ("available_at", 1), ("position", 1)]
    )
    await deliveries.create_index([("broadcast_id", 1), ("status", 1)])
    await deliveries.create_index([("user_id", 1), ("reason", 1), ("status", 1)])
    await db["broadcast_tests"].create_index([("status", 1), ("created_at", 1)])
    await db["web_delivery_outbox"].create_index([("status", 1), ("kind", 1)])
