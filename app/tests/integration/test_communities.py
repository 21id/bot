from uuid import UUID

from app.domain.chat.service import ChatService
from app.domain.user.user import User
from app.infrastructure.mongodb.migrations import m006_community_uuids
from app.infrastructure.mongodb.repositories.chat import ChatRepository


async def test_backfill_replaces_legacy_membership_ids(
    migrated_mongo, user_service, campus
):
    result = await migrated_mongo.chat().insert_one({"chat_id": -123})
    await user_service.upsert(
        User(
            login="jdoe",
            campus=campus,
            telegram_id=10,
            is_verified=True,
            communities=[str(result.inserted_id)],
        )
    )

    await m006_community_uuids.migrate(migrated_mongo.db)
    await m006_community_uuids.migrate(migrated_mongo.db)

    chat = await migrated_mongo.chat().find_one({"chat_id": -123})
    user = await user_service.get_by_nickname("jdoe")
    assert UUID(chat["community_id"]).version == 4
    assert user.communities == [chat["community_id"]]


async def test_registration_membership_and_removal(
    migrated_mongo, user_service, campus
):
    chats = ChatService(ChatRepository(migrated_mongo), user_service)
    await user_service.upsert(
        User(login="jdoe", campus=campus, telegram_id=10, is_verified=True)
    )
    user = await user_service.get_by_nickname("jdoe")

    discovered = await chats.register(-123, "Group", configured=False)
    assert not discovered.is_configured
    registered = await chats.register(-123, "Group")
    assert registered.is_configured
    assert discovered.community_id == registered.community_id

    await chats.add_member(registered, user.id)
    await chats.add_member(registered, user.id)
    assert (await user_service.get_by_nickname("jdoe")).communities == [
        registered.community_id
    ]

    await user_service.remove_community(user.id, registered.community_id)
    assert (await user_service.get_by_nickname("jdoe")).communities == []

    await chats.add_member(registered, user.id)
    assert await chats.remove(registered.chat_id, expected_id=registered.id)
    assert (await user_service.get_by_nickname("jdoe")).communities == []


async def test_management_records_one_join_and_one_departure(migrated_mongo):
    """Duplicate Telegram notices publish one event and the student can leave."""
    from datetime import UTC, datetime, timedelta

    from bson import ObjectId

    from app.infrastructure.mongodb.repositories.community import CommunityRepository

    repo = CommunityRepository(migrated_mongo)
    subject = ObjectId()
    community = "552804ba-0df2-4a98-b85c-6541f078ecfc"
    now = datetime.now(UTC)
    await migrated_mongo.db["user"].insert_one(
        {"_id": subject, "nickname": "student", "is_verified": True, "communities": []}
    )
    await migrated_mongo.chat().insert_one({"chat_id": -555, "community_id": community})

    assert await repo.update_membership(community, str(subject), 42, True, now)
    assert not await repo.update_membership(community, str(subject), 42, True, now)
    await repo.sync_membership_events()
    assert await repo.update_membership(
        community, str(subject), 42, False, now + timedelta(seconds=2)
    )
    assert not await repo.update_membership(community, str(subject), 42, True, now)
    await repo.sync_membership_events()
    await repo.sync_membership_events()

    row = await migrated_mongo.db["community_membership"].find_one({"user_id": subject})
    assert row["is_current"] is False
    assert row["joined_at"] < row["left_at"]
    events = (
        await migrated_mongo.db["community_membership_event"]
        .find({"user_id": subject})
        .sort("created_at")
        .to_list()
    )
    assert [event["action"] for event in events] == ["joined", "left"]
    profile = await migrated_mongo.db["user"].find_one({"_id": subject})
    assert profile["communities"] == []


async def test_management_attachment_preserves_discovered_uuid(migrated_mongo):
    """A one-use owner challenge binds an existing discovered group to its UUID."""
    from datetime import UTC, datetime, timedelta
    from hashlib import sha256

    from bson import ObjectId

    from app.infrastructure.mongodb.repositories.community import CommunityRepository

    repo = CommunityRepository(migrated_mongo)
    owner = ObjectId()
    draft = "624d5897-aa39-4560-9340-e4e0b74bb94e"
    existing = "e66e6201-e867-4cb6-8348-6a64507a2749"
    token = "c_" + "x" * 32
    digest = sha256(token.encode()).hexdigest()
    await migrated_mongo.chat().insert_one(
        {"chat_id": -555, "community_id": existing, "is_configured": False}
    )
    await migrated_mongo.db["community_drafts"].insert_one(
        {"_id": draft, "owner_id": owner, "title": "Community"}
    )
    await migrated_mongo.db["community_attach"].insert_one(
        {
            "_id": digest,
            "user_id": owner,
            "community_id": draft,
            "expires_at": datetime.now(UTC) + timedelta(minutes=1),
        }
    )
    assert not await repo.attach(token, str(ObjectId()), -333, "Unrelated")
    assert await repo.attach(token, str(owner), -555, "Community")
    assert not await repo.attach(token, str(owner), -333, "Unrelated")
    attached = await migrated_mongo.chat().find_one({"chat_id": -555})
    assert attached["community_id"] == existing
    assert attached["owner_id"] == owner
    nonce = await migrated_mongo.db["community_attach"].find_one({"_id": digest})
    assert nonce["attached_community_id"] == existing
