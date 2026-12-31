from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase


async def migrate(db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
    """Index invitation and moderated message queues; letters live 30 days."""
    await db["invitation_requests"].create_index([("status", 1), ("created_at", 1)])
    letters = db["mail_messages"]
    await letters.create_index("created_at", expireAfterSeconds=30 * 24 * 3600)
    await letters.create_index([("user_id", 1), ("created_at", -1)])
    await letters.create_index([("nickname", 1), ("created_at", -1)])
    messages = db["moderated_messages"]
    # The two unique indexes are also declared by web21/moderated_messages.py
    await messages.create_index(
        [("app_id", 1), ("author_id", 1), ("idempotency_key", 1)], unique=True
    )
    await messages.create_index([("status", 1), ("created_at", 1)])
    await messages.create_index([("author_notified_at", 1), ("decided_at", 1)])
    deliveries = db["moderated_deliveries"]
    await deliveries.create_index([("message_id", 1), ("user_id", 1)], unique=True)
    await deliveries.create_index([("status", 1), ("available_at", 1)])
