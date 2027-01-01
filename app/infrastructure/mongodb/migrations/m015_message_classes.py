from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase


async def migrate(db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
    """Index the essential email queue; message images live 30 days."""
    await db["broadcast_deliveries"].create_index(
        [("channel", 1), ("status", 1), ("available_at", 1)]
    )
    # Also declared by web21/moderated_messages.py
    await db["message_images"].create_index(
        "created_at", expireAfterSeconds=30 * 24 * 3600
    )
