from datetime import datetime, UTC
from typing import Awaitable, Callable

from app.infrastructure.mongodb.migrations import (
    m001_indexes,
    m002_expirations,
    m003_verifications,
    m004_mass_invite,
    m005_communities,
    m006_community_uuids,
    m007_notification_requests,
    m008_web_accounts,
    m009_community_management,
    m010_community_join_links,
    m011_search_and_sync,
    m012_broadcasts,
    m013_chat_management,
    m014_invitations_moderation,
    m015_message_classes,
)

from motor.motor_asyncio import AsyncIOMotorDatabase

# Ordered list of (version, migration); never reorder or remove applied ones
MIGRATIONS: list[tuple[str, Callable[[AsyncIOMotorDatabase], Awaitable[None]]]] = [
    ("001_indexes", m001_indexes.migrate),
    ("002_expirations", m002_expirations.migrate),
    ("003_verifications", m003_verifications.migrate),
    ("004_mass_invite", m004_mass_invite.migrate),
    ("005_communities", m005_communities.migrate),
    ("006_community_uuids", m006_community_uuids.migrate),
    ("007_notification_requests", m007_notification_requests.migrate),
    ("008_web_accounts", m008_web_accounts.migrate),
    ("009_community_management", m009_community_management.migrate),
    ("010_community_join_links", m010_community_join_links.migrate),
    ("011_search_and_sync", m011_search_and_sync.migrate),
    ("012_broadcasts", m012_broadcasts.migrate),
    ("013_chat_management", m013_chat_management.migrate),
    ("014_invitations_moderation", m014_invitations_moderation.migrate),
    ("015_message_classes", m015_message_classes.migrate),
]


async def run(db: AsyncIOMotorDatabase) -> None:
    """Apply not yet applied migrations in order."""
    applied = {doc["_id"] async for doc in db["migrations"].find({}, {"_id": 1})}

    for version, migrate in MIGRATIONS:
        if version in applied:
            continue
        await migrate(db)
        await db["migrations"].insert_one(
            {"_id": version, "applied_at": datetime.now(UTC)}
        )
