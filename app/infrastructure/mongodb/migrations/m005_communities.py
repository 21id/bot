from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase


async def migrate(db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
    """Initialize stored memberships and index chat references."""
    await db["user"].update_many(
        {"communities": {"$exists": False}}, {"$set": {"communities": []}}
    )
    await db["user"].create_index("communities")
