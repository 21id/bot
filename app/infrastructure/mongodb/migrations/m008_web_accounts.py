from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase


async def migrate(db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
    """Index timed Telegram links and the student web outboxes."""
    await db["web_links"].create_index("expires_at", expireAfterSeconds=0)
    await db["web_links"].create_index("subject")
    await db["web_onboarding"].create_index("expires_at", expireAfterSeconds=0)
    await db["web_onboarding"].create_index([("status", 1), ("next_attempt_at", 1)])
    await db["web_test_invites"].create_index(
        [("status", 1), ("notified_at", 1), ("next_attempt_at", 1)]
    )
