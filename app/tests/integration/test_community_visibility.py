from types import SimpleNamespace
from unittest.mock import AsyncMock

from app.bot.routers.chat.admins.handlers.set_join_link import set_join_link
from app.bot.routers.user.menu.callback import CommunityView
from app.bot.routers.user.menu.handlers import communities_list as handlers
from app.domain.chat.service import ChatService
from app.domain.user.user import User
from app.infrastructure.mongodb.repositories.chat import ChatRepository

from bson import ObjectId
import pytest

INVITE = "https://t.me/+AbCdEfGhIjKlMnOp"
PUBLIC = "https://t.me/open_club"


@pytest.fixture
async def clubs(container, migrated_mongo, user_service, campus):
    """One public and one private community, and a verified student outside both."""
    container.chat_service = ChatService(ChatRepository(migrated_mongo), user_service)
    await user_service.upsert(
        User(login="student", campus=campus, telegram_id=11, is_verified=True)
    )
    await migrated_mongo.chat().insert_many(
        [
            {
                "chat_id": -1,
                "community_id": "open",
                "title": "Open",
                "visibility": "public",
                "telegram_link": PUBLIC,
            },
            {
                "chat_id": -2,
                "community_id": "closed",
                "title": "Closed",
                "visibility": "private",
                "telegram_link": INVITE,
                "is_public": True,
            },
            {"chat_id": -3, "community_id": "old", "title": "Old", "is_public": True},
        ]
    )
    return container, await user_service.get_by_nickname("student"), migrated_mongo


async def titles(container, user_id, everything=False):
    chats = container.chat_service.get_visible(user_id, everything)
    return {chat.title async for chat in chats}


async def view(container, student, i18n, key="closed", telegram_id=11):
    callback = AsyncMock()
    callback.from_user = SimpleNamespace(id=telegram_id)
    state = AsyncMock()
    state.get_value.return_value = None
    data = CommunityView(id=key, page=0, search=False)
    await handlers.community(callback, data, container, state, i18n, student)
    return callback, str(callback.message.edit_text.await_args)


async def test_private_communities_are_found_by_members_and_staff_only(clubs):
    container, student, mongo = clubs
    assert await titles(container, None) == {"Open"}
    assert await titles(container, student.id) == {"Open"}
    assert await titles(container, student.id, True) == {"Open", "Closed", "Old"}
    member = {"community_id": "closed", "user_id": ObjectId(student.id)}
    await mongo.db["community_membership"].insert_one({**member, "is_current": False})
    assert await titles(container, student.id) == {"Open"}
    await mongo.db["community_membership"].update_one(
        member, {"$set": {"is_current": True}}
    )
    assert await titles(container, student.id) == {"Open", "Closed"}
    await mongo.db["community_membership"].delete_many({})
    await mongo.chat().update_one(
        {"chat_id": -2}, {"$set": {"manager_ids": [ObjectId(student.id)]}}
    )
    assert await titles(container, student.id) == {"Open", "Closed"}


async def test_an_old_button_does_not_open_a_private_community(clubs, i18n):
    container, student, mongo = clubs
    callback, shown = await view(container, student, i18n)
    assert callback.answer.await_args.args == (i18n.get("communities-gone"),)
    assert INVITE not in shown
    await mongo.db["community_membership"].insert_one(
        {
            "community_id": "closed",
            "user_id": ObjectId(student.id),
            "is_current": True,
        }
    )
    assert INVITE in (await view(container, student, i18n))[1]


async def test_the_administrator_does_not_get_a_private_link(clubs, i18n):
    container, student, _ = clubs
    _, shown = await view(container, student, i18n, telegram_id=container.admin_id)
    assert "Closed" in shown and INVITE not in shown


async def test_an_invite_is_not_stored_for_a_public_community(clubs, i18n):
    container, _, mongo = clubs

    async def command(chat_id, args):
        message = AsyncMock()
        message.chat.id = chat_id
        await set_join_link(message, SimpleNamespace(args=args), container, i18n)
        row = await mongo.chat().find_one({"chat_id": chat_id})
        return message.reply.await_args.args[0], row["telegram_link"]

    assert await command(-1, INVITE) == (
        i18n.get("chat-admin-join-link-private"),
        PUBLIC,
    )
    assert await command(-1, "https://evil.test/club") == (
        i18n.get("chat-admin-join-link-usage"),
        PUBLIC,
    )
    assert (await command(-1, "https://t.me/new_club"))[1] == "https://t.me/new_club"
    new = "https://t.me/+ZyXwVuTsRqPoNmLk"
    assert (await command(-2, new))[1] == new


async def test_app_messages_default_on_and_an_old_off_survives(clubs):
    container, student, mongo = clubs
    service = container.notification_service
    assert await service.app_notices(student.id)
    await mongo.db["user"].update_one({}, {"$set": {"app_invites_opt_in": False}})
    assert not await service.app_notices(student.id)
    await service.set_app_notices(student.id, True)
    assert await service.app_notices(student.id)
    assert (await mongo.db["user"].find_one({}))["app_invites_opt_in"] is False
    await mongo.db["user"].update_one({}, {"$set": {"app_invites_opt_in": True}})
    await service.set_app_notices(student.id, False)
    assert not await service.app_notices(student.id)
    # The previous release reads the older field
    assert (await mongo.db["user"].find_one({}))["app_invites_opt_in"] is False
