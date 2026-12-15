from datetime import UTC, datetime
from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import UpdateOne


async def migrate(db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
    """Index community management and seed current memberships."""
    await db["community_membership"].create_index(
        [("community_id", 1), ("user_id", 1)], unique=True
    )
    await db["community_membership"].create_index(
        [("community_id", 1), ("is_current", 1), ("announcements_opt_in", 1)]
    )
    await db["community_membership_event"].create_index(
        [("community_id", 1), ("created_at", -1)]
    )
    await db["community_attach"].create_index("expires_at", expireAfterSeconds=0)
    await db["community_id_post"].create_index("user_id")
    await db["community_id_post"].create_index(
        [("chat_id", 1), ("message_id", 1)], unique=True
    )
    for collection in (
        "community_moderation",
        "community_announcement",
        "community_id_refresh",
        "student_cancellations",
    ):
        await db[collection].create_index([("status", 1), ("created_at", 1)])
    await db["community_announcement_delivery"].create_index(
        [("announcement_id", 1), ("user_id", 1)], unique=True
    )
    await db["student_events"].create_index([("subject", 1), ("at", -1)])
    await db["student_cancellations"].create_index(
        [("subject", 1), ("kind", 1), ("created_at", -1)]
    )
    await db["student_pending_migrations"].create_index(
        "expires_at", expireAfterSeconds=0
    )
    await db["student_pending_migrations"].create_index([("subject", 1), ("status", 1)])

    await db["user"].create_index("telegram_username", sparse=True)

    now = datetime.now(UTC)
    async for user in db["user"].find(
        {"is_verified": True, "communities.0": {"$exists": True}},
        {"telegram_id": 1, "communities": 1},
    ):
        await db["community_membership"].bulk_write(
            [
                UpdateOne(
                    {"community_id": community_id, "user_id": user["_id"]},
                    {
                        "$setOnInsert": {
                            "telegram_id": user.get("telegram_id"),
                            "is_current": True,
                            "updated_at": now,
                        }
                    },
                    upsert=True,
                )
                for community_id in set(user["communities"])
            ],
            ordered=False,
        )
