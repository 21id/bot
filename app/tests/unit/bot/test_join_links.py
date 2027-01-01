from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.bot.routers.chat.community.join_links import (
    allows_link,
    create_link,
    matches_rules,
)
from app.domain.chat.chat import Chat
from app.domain.user.user import User
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import CreateChatInviteLink
from aiogram.types import ChatMemberAdministrator, ChatMemberOwner, User as TelegramUser
from bson import ObjectId


def student() -> User:
    return User.model_validate(
        {
            "_id": ObjectId(),
            "login": "student",
            "is_verified": True,
            "telegram_id": 42,
            "className": "24_03_TAS",
            "parallelName": "Core program",
            "campus": {"short_name": "TAS"},
        }
    )


def storage() -> tuple[MagicMock, dict[str, AsyncMock]]:
    container = MagicMock()
    collections = {
        name: AsyncMock()
        for name in (
            "web_community_join_links",
            "web_community_join_link_jobs",
            "web_school_tribe_memberships",
            "chat",
        )
    }
    collections["chat"].find_one.return_value = None
    container.mongo.db.__getitem__.side_effect = collections.__getitem__
    return container, collections


def test_criteria_are_anded_and_values_ored() -> None:
    person = student()
    rules = {
        "campuses": ["SKD", "TAS"],
        "waves": ["24_03_TAS"],
        "student_ids": [ObjectId(), ObjectId(str(person.id))],
        "tribes": ["7"],
    }
    assert matches_rules(rules, person, "7")
    assert not matches_rules(rules, person)
    assert not matches_rules({**rules, "waves": ["different"]}, person, "7")
    assert matches_rules({}, person)


@pytest.mark.parametrize("policy", [None, {"enabled": False}, {"enabled": True}])
async def test_managed_missing_profile_always_denied(policy: dict | None) -> None:
    container, db = storage()
    db["web_community_join_links"].find_one.side_effect = [policy, {"enabled": True}]
    assert not await allows_link(
        container, Chat(chat_id=-1, community_id="community"), None, "exact"
    )


async def test_unknown_link_denied_but_unmanaged_defaults_preserved() -> None:
    container, db = storage()
    chat = Chat(chat_id=-1, community_id="community", core_allowed=True)
    db["web_community_join_links"].find_one.side_effect = [None, {"enabled": False}]
    assert not await allows_link(container, chat, student(), "unknown")
    db["web_community_join_links"].find_one.side_effect = [None, None]
    assert await allows_link(container, chat, student(), "unmanaged")


async def test_required_tribe_uses_only_unexpired_school_cache() -> None:
    container, db = storage()
    person = student()
    db["web_community_join_links"].find_one.return_value = {
        "enabled": True,
        "rules": {"tribes": ["7"]},
    }
    db["web_school_tribe_memberships"].find_one.return_value = None
    chat = Chat(chat_id=-1, community_id="community")
    assert not await allows_link(container, chat, person, "exact")
    query = db["web_school_tribe_memberships"].find_one.call_args.args[0]
    assert query["_id"] == ObjectId(str(person.id))
    assert query["campus"] == "TAS"
    assert query["expires_at"]["$gt"] > datetime.now(UTC) - timedelta(seconds=1)
    db["web_school_tribe_memberships"].find_one.return_value = {"tribe_id": "7"}
    assert await allows_link(container, chat, person, "exact")


async def test_creation_refuses_claimed_database_owner_without_telegram_ownership() -> (
    None
):
    container, db = storage()
    person = student()
    container.user_service.get_by_id = AsyncMock(return_value=person)
    container.chat_service.get_by_community_id = AsyncMock(
        return_value=Chat(
            chat_id=-1,
            community_id="community",
            owner_id=person.id,
            is_configured=True,
            telegram_active=True,
        )
    )
    bot = AsyncMock()
    bot.get_chat_member.return_value = ChatMemberAdministrator(
        user=TelegramUser(id=42, is_bot=False, first_name="Student"),
        can_be_edited=False,
        is_anonymous=False,
        can_manage_chat=True,
        can_delete_messages=False,
        can_manage_video_chats=False,
        can_restrict_members=False,
        can_promote_members=False,
        can_change_info=False,
        can_invite_users=True,
        can_send_welcome_messages=False,
        can_post_stories=False,
        can_edit_stories=False,
        can_delete_stories=False,
    )
    with pytest.raises(ValueError, match="owner_required"):
        await create_link(
            container,
            bot,
            {
                "_id": ObjectId(),
                "community_id": "community",
                "actor_id": person.id,
            },
        )
    bot.create_chat_invite_link.assert_not_awaited()


async def test_creation_replay_never_creates_second_telegram_link() -> None:
    container, db = storage()
    person = student()
    container.user_service.get_by_id = AsyncMock(return_value=person)
    container.chat_service.get_by_community_id = AsyncMock(
        return_value=Chat(
            chat_id=-1,
            community_id="community",
            owner_id=person.id,
            is_configured=True,
            telegram_active=True,
        )
    )
    owner = ChatMemberOwner(
        user=TelegramUser(id=42, is_bot=False, first_name="Student"),
        is_anonymous=False,
    )
    bot = AsyncMock()
    bot.get_chat_member.side_effect = [
        owner,
        MagicMock(
            spec=ChatMemberAdministrator,
            can_invite_users=True,
        ),
    ]
    await create_link(
        container,
        bot,
        {
            "_id": ObjectId(),
            "community_id": "community",
            "actor_id": person.id,
            "invite_link": "synthetic-link",
            "label": "Students",
            "rules": {},
        },
    )
    bot.create_chat_invite_link.assert_not_awaited()
    db["web_community_join_links"].update_one.assert_awaited_once()


async def test_registration_rechecks_disabled_exact_link_before_approval() -> None:
    from app.bot.routers.user.registration.handlers.verification import (
        approve_pending_join,
    )

    person = student()
    container, db = storage()
    container.student_sync.refresh = AsyncMock(return_value=person)
    requests = AsyncMock()
    requests.find_one.return_value = {"invite_link": "original-link"}
    container.mongo.db.__getitem__.side_effect = lambda key: (
        requests if key == "web_community_join_requests" else db[key]
    )
    db["web_community_join_links"].find_one.return_value = {"enabled": False}
    container.chat_service.get_by_telegram_id = AsyncMock(
        return_value=Chat(
            chat_id=-1,
            community_id="community",
            is_configured=True,
        )
    )
    state = AsyncMock()
    state.get_value.return_value = -1
    bot = AsyncMock()
    message = AsyncMock()
    i18n = MagicMock(get=lambda key: key)
    assert not await approve_pending_join(message, bot, state, container, person, i18n)
    db["web_community_join_links"].find_one.assert_awaited_once_with(
        {
            "community_id": "community",
            "invite_link": "original-link",
        }
    )
    assert bot.call_args.args[0].__class__.__name__ == "DeclineChatJoinRequest"


def creation_context() -> tuple[MagicMock, dict[str, AsyncMock], AsyncMock, dict]:
    container, db = storage()
    person = student()
    container.user_service.get_by_id = AsyncMock(return_value=person)
    container.chat_service.get_by_community_id = AsyncMock(
        return_value=Chat(
            chat_id=-1,
            community_id="community",
            owner_id=person.id,
            is_configured=True,
            telegram_active=True,
            core_allowed=True,
        )
    )
    bot = AsyncMock()
    bot.get_chat_member.side_effect = [
        ChatMemberOwner(
            user=TelegramUser(id=42, is_bot=False, first_name="Student"),
            is_anonymous=False,
        ),
        MagicMock(spec=ChatMemberAdministrator, can_invite_users=True),
    ]
    db["web_community_join_links"].find_one.return_value = None

    async def mark(*args: object, **kwargs: object) -> MagicMock:
        db["chat"].find_one.return_value = {"managed_join_links": True}
        return MagicMock(matched_count=1)

    db["chat"].update_one.side_effect = mark
    return (
        container,
        db,
        bot,
        {
            "_id": ObjectId(),
            "community_id": "community",
            "actor_id": person.id,
            "label": "Restricted",
            "rules": {"campuses": ["SKD"]},
        },
    )


@pytest.mark.parametrize("failure", ["response_storage", "policy_storage", "ambiguous"])
async def test_first_creation_failure_never_restores_legacy_policy(
    failure: str,
) -> None:
    container, db, bot, job = creation_context()
    stale_chat = await container.chat_service.get_by_community_id("community")
    assert await allows_link(container, stale_chat, student(), "historical")
    if failure == "response_storage":
        db["web_community_join_link_jobs"].update_one.side_effect = [
            MagicMock(modified_count=1),
            RuntimeError("synthetic storage failure"),
        ]
    elif failure == "policy_storage":
        db["web_community_join_links"].update_one.side_effect = RuntimeError(
            "synthetic publication failure"
        )
    else:
        bot.create_chat_invite_link.side_effect = TimeoutError("synthetic timeout")
    bot.create_chat_invite_link.return_value.invite_link = "synthetic-link"

    with pytest.raises((RuntimeError, TimeoutError)):
        await create_link(container, bot, job)

    assert job["creation_started"]
    assert not await allows_link(container, stale_chat, student(), "synthetic-link")
    assert not await allows_link(container, stale_chat, student(), "historical")
    bot.create_chat_invite_link.assert_awaited_once()


async def test_first_link_is_fail_closed_during_telegram_creation() -> None:
    container, db, bot, job = creation_context()
    stale_chat = await container.chat_service.get_by_community_id("community")

    async def create(*args: object, **kwargs: object) -> MagicMock:
        assert not await allows_link(container, stale_chat, student(), "synthetic-link")
        return MagicMock(invite_link="synthetic-link")

    bot.create_chat_invite_link.side_effect = create
    await create_link(container, bot, job)
    db["chat"].update_one.assert_awaited_once_with(
        {"chat_id": -1, "community_id": "community"},
        {"$set": {"managed_join_links": True}},
    )


async def test_marker_storage_failure_prevents_external_creation() -> None:
    container, db, bot, job = creation_context()
    db["chat"].update_one.side_effect = RuntimeError("synthetic storage failure")
    with pytest.raises(RuntimeError):
        await create_link(container, bot, job)
    bot.create_chat_invite_link.assert_not_awaited()
    db["web_community_join_links"].update_one.assert_not_awaited()


async def test_explicit_telegram_rejection_stays_closed_without_retry() -> None:
    container, db, bot, job = creation_context()
    bot.create_chat_invite_link.side_effect = TelegramBadRequest(
        method=CreateChatInviteLink(chat_id=-1),
        message="synthetic rejection",
    )
    with pytest.raises(TelegramBadRequest):
        await create_link(container, bot, job)
    assert job["creation_rejected"]
    chat = await container.chat_service.get_by_community_id("community")
    assert not await allows_link(container, chat, student(), "historical")
    db["web_community_join_links"].update_one.assert_not_awaited()
    bot.create_chat_invite_link.assert_awaited_once()


async def test_unverified_join_during_first_creation_is_declined() -> None:
    from app.bot.routers.user.approve_join.handlers.join_request import join_request

    container, db = storage()
    requests = AsyncMock()
    db["web_community_join_requests"] = requests
    db["chat"].find_one.return_value = {"managed_join_links": True}
    db["web_community_join_links"].find_one.return_value = None
    container.chat_service.get_by_telegram_id = AsyncMock(
        return_value=Chat(
            chat_id=-1,
            community_id="community",
            is_configured=True,
        )
    )
    container.user_service.get_by_telegram_id = AsyncMock(return_value=None)
    request = MagicMock()
    request.from_user.id = 42
    request.chat.id = -1
    request.chat.title = "Synthetic community"
    request.invite_link.invite_link = "unpublished-link"
    bot = AsyncMock()
    await join_request(request, bot, container, MagicMock())
    assert bot.call_args.args[0].__class__.__name__ == "DeclineChatJoinRequest"
    bot.send_message.assert_not_awaited()


async def test_managed_other_community_link_cannot_use_legacy_defaults() -> None:
    container, db = storage()
    db["web_community_join_links"].find_one.return_value = None
    db["chat"].find_one.return_value = {"managed_join_links": True}
    assert not await allows_link(
        container,
        Chat(chat_id=-2, community_id="other", core_allowed=True),
        student(),
        "first-community-link",
    )
    db["web_community_join_links"].find_one.assert_awaited_once_with(
        {
            "community_id": "other",
            "invite_link": "first-community-link",
        }
    )
    db["chat"].find_one.assert_awaited_once_with(
        {
            "chat_id": -2,
            "managed_join_links": True,
        }
    )


async def test_ambiguous_creation_is_never_retried() -> None:
    container, db = storage()
    person = student()
    container.user_service.get_by_id = AsyncMock(return_value=person)
    container.chat_service.get_by_community_id = AsyncMock(
        return_value=Chat(
            chat_id=-1,
            community_id="community",
            owner_id=person.id,
            is_configured=True,
            telegram_active=True,
        )
    )
    bot = AsyncMock()
    bot.get_chat_member.side_effect = [
        ChatMemberOwner(
            user=TelegramUser(id=42, is_bot=False, first_name="Student"),
            is_anonymous=False,
        ),
        MagicMock(spec=ChatMemberAdministrator, can_invite_users=True),
    ]
    db["web_community_join_link_jobs"].update_one.return_value.modified_count = 0
    with pytest.raises(ValueError, match="creation_outcome_unknown"):
        await create_link(
            container,
            bot,
            {
                "_id": ObjectId(),
                "community_id": "community",
                "actor_id": person.id,
                "label": "Students",
                "rules": {},
            },
        )
    bot.create_chat_invite_link.assert_not_awaited()
