import secrets
from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase


async def migrate(db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
    """Index captcha and warnings and give existing join links a private code."""
    await db["community_captcha"].create_index(
        [("chat_id", 1), ("telegram_id", 1)], unique=True
    )
    await db["community_captcha"].create_index("expires_at")
    await db["community_warnings"].create_index(
        [("chat_id", 1), ("telegram_id", 1), ("active", 1)]
    )
    links = db["web_community_join_links"]
    await links.create_index("code", unique=True, sparse=True)
    async for row in links.find({"code": {"$exists": False}}, {"_id": 1}):
        await links.update_one(
            {"_id": row["_id"]}, {"$set": {"code": secrets.token_urlsafe(9)}}
        )
