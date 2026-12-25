from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase


async def migrate(db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
    """Add the expelled filter default and index search, sync and peer data.

    New user fields need no backfill: a missing value means "not yet".
    """
    await db["chat"].update_many(
        {"block_expelled": {"$exists": False}}, {"$set": {"block_expelled": False}}
    )
    await db["user"].create_index([("is_verified", 1), ("search_enabled_at", 1)])
    await db["student_sync_jobs"].create_index(
        "user_id",
        unique=True,
        partialFilterExpression={"status": {"$in": ["pending", "processing"]}},
        name="one_active_job_per_user",
    )
    await db["student_sync_jobs"].create_index([("status", 1), ("created_at", 1)])
    await db["peer_actions"].create_index([("status", 1), ("created_at", 1)])
    await db["peer_reports"].create_index(
        [("reporter_id", 1), ("sender_id", 1), ("action_id", 1)], unique=True
    )
    await db["peer_reports"].create_index([("sender_id", 1), ("created_at", 1)])
    await db["user_blocks"].create_index(
        [("user_id", 1), ("blocked_kind", 1), ("blocked_id", 1)], unique=True
    )
