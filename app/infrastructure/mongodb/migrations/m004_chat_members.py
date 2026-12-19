from motor.motor_asyncio import AsyncIOMotorDatabase


async def migrate(db: AsyncIOMotorDatabase) -> None:
    """Create unique index for tracked chat members."""
    await db["chat_member"].create_index([("chat_id", 1), ("user_id", 1)], unique=True)
