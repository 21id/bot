from typing import Any
from uuid import uuid4

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ReturnDocument


async def migrate(db: AsyncIOMotorDatabase[dict[str, Any]]) -> None:
    """Assign stable community UUIDs and replace former Mongo membership IDs."""
    async for chat in db["chat"].find({}, {"community_id": 1}):
        if not chat.get("community_id"):
            chat = await db["chat"].find_one_and_update(
                {"_id": chat["_id"]},
                [
                    {
                        "$set": {
                            "community_id": {"$ifNull": ["$community_id", str(uuid4())]}
                        }
                    }
                ],
                return_document=ReturnDocument.AFTER,
            )
        if chat is None:
            continue

        legacy_id = str(chat["_id"])
        await db["user"].update_many(
            {"communities": legacy_id},
            [
                {
                    "$set": {
                        "communities": {
                            "$setUnion": [
                                {"$setDifference": ["$communities", [legacy_id]]},
                                [chat["community_id"]],
                            ]
                        }
                    }
                }
            ],
        )

    await db["chat"].create_index("community_id", unique=True)
