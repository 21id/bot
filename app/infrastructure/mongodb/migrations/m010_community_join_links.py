from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase


async def migrate(db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
    """Index durable community join requests, policies and link jobs."""
    await db["web_community_join_requests"].create_index(
        [("chat_id", 1), ("telegram_id", 1)], unique=True
    )
    # Keep request evidence until missing pending state fails closed for every chat.
    await db["web_community_join_links"].create_index(
        [("community_id", 1), ("invite_link", 1)], unique=True
    )
    await db["web_community_join_link_jobs"].create_index(
        [("status", 1), ("started_at", 1)]
    )
