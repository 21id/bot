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
