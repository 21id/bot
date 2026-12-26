"""Captcha outcomes, warning limit and private-link enforcement on real storage."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest

from app.bot.routers.chat.community import captcha, warnings, worker
from app.bot.routers.chat.community.router import sync_telegram_managers
from app.bot.routers.chat.community.join_links import (
    allows_link,
    claim_use,
    link_state,
)
from app.bot.routers.chat.community.link_commands import new_link, parse_link
from app.domain.chat.service import ChatService
from app.domain.user.user import User
from app.infrastructure.mongodb.repositories.chat import ChatRepository

from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage
from aiogram.types import (
    ChatMemberAdministrator,
    ChatMemberMember,
    ChatMemberOwner,
    User as TelegramUser,
)
from bson import ObjectId

CHAT_ID = -100500
LINK = "https://t.me/+synthetic"


@pytest.fixture
async def setup(container, user_service, migrated_mongo, campus):
    container.chat_service = ChatService(ChatRepository(migrated_mongo), user_service)
    await migrated_mongo.chat().insert_one(
        {
            "chat_id": CHAT_ID,
            "community_id": "synthetic",
            "title": "Synthetic",
            "moderation": {"captcha": True, "warn_limit": 2, "warn_action": "ban"},
        }
    )
    await user_service.upsert(
        User(
            login="jdoe",
            campus=campus,
            telegram_id=42,
            is_verified=True,
            parallelName="Core program",
        )
    )
    chat = await container.chat_service.get_by_telegram_id(CHAT_ID)
    user = await user_service.get_by_telegram_id(42)
    bot = AsyncMock()
    bot.id = 1
    bot.send_message.return_value = MagicMock(message_id=7)
    return container, bot, chat, user


async def add_link(container, **fields):
    await container.mongo.db["web_community_join_links"].insert_one(
        {
            "community_id": "synthetic",
            "invite_link": LINK,
            "code": "abcdefgh1234",
            "enabled": True,
            "rules": {},
            **fields,
        }
    )
    await container.mongo.db["web_community_join_requests"].insert_one(
        {"chat_id": CHAT_ID, "telegram_id": 42, "invite_link": LINK}
    )


async def pending(container):
    return await container.mongo.db["community_captcha"].find_one({})


async def press(container, bot, i18n, *, correct, telegram_id=42):
    doc = await pending(container)
    index = next(
        n
        for n, option in enumerate(doc["options"])
        if (option == doc["code"]) is correct
    )
    data = f"{captcha.CALLBACK}{doc['_id']}:{index}"
    return await captcha.answer(container, bot, telegram_id, data, i18n)


async def test_right_answer_approves_the_request(setup, i18n):
    container, bot, chat, _ = setup
    await add_link(container)
    assert await captcha.challenge_request(container, bot, chat, 42, 4242, i18n)
    assert bot.send_message.await_args.args[0] == 4242
    assert await press(container, bot, i18n, correct=True, telegram_id=43) == (
        "captcha-expired"
    )
    assert await press(container, bot, i18n, correct=True) == "captcha-passed"
    bot.approve_chat_join_request.assert_awaited_once_with(CHAT_ID, 42)
    assert await pending(container) is None


@pytest.mark.parametrize("how", ["wrong", "timeout"])
async def test_wrong_answer_and_timeout_decline_the_request(setup, i18n, how):
    container, bot, chat, _ = setup
    await add_link(container)
    await captcha.challenge_request(container, bot, chat, 42, 4242, i18n)
    if how == "wrong":
        assert await press(container, bot, i18n, correct=False) == "captcha-wrong"
    else:
        assert not await captcha.sweep_once(container, bot)
        await container.mongo.db["community_captcha"].update_one(
            {}, {"$set": {"expires_at": datetime.now(UTC) - timedelta(seconds=1)}}
        )
        assert await captcha.sweep_once(container, bot)
    bot.decline_chat_join_request.assert_awaited_once_with(CHAT_ID, 42)
    bot.approve_chat_join_request.assert_not_awaited()
    assert await pending(container) is None


async def test_link_revoked_while_solving_declines(setup, i18n):
    container, bot, chat, _ = setup
    await add_link(container)
    await captcha.challenge_request(container, bot, chat, 42, 4242, i18n)
    await container.mongo.db["web_community_join_links"].update_one(
        {}, {"$set": {"enabled": False}}
    )
    assert await press(container, bot, i18n, correct=True) == "captcha-not-eligible"
    bot.approve_chat_join_request.assert_not_awaited()
    bot.decline_chat_join_request.assert_awaited_once()


@pytest.mark.parametrize("correct", [True, False])
async def test_restrict_fallback_unmutes_or_kicks(setup, i18n, correct):
    container, bot, chat, _ = setup
    await captcha.challenge_member(container, bot, chat, 42, i18n)
    bot.restrict_chat_member.assert_awaited_once()
    await press(container, bot, i18n, correct=correct)
    if correct:
        assert bot.restrict_chat_member.await_count == 2
        bot.ban_chat_member.assert_not_awaited()
    else:
        assert bot.ban_chat_member.await_args.args == (CHAT_ID, 42)
        assert bot.ban_chat_member.await_args.kwargs["until_date"] > datetime.now(UTC)
        bot.unban_chat_member.assert_not_awaited()


async def test_member_is_not_left_muted_without_a_question(setup, i18n):
    container, bot, chat, _ = setup
    bot.send_message.side_effect = TelegramForbiddenError(
        SendMessage(chat_id=42, text="x"), "blocked"
    )
    await captcha.challenge_member(container, bot, chat, 42, i18n)
    assert bot.restrict_chat_member.await_count == 2
    assert await pending(container) is None


async def test_warning_limit_applies_action_once_and_keeps_audit(setup):
    container, bot, chat, user = setup
    warn = (container, bot, chat, 42, str(ObjectId()), 7, "spam")
    assert await warnings.add_warning(*warn) == (1, None, True)
    bot.ban_chat_member.assert_not_awaited()
    assert await warnings.add_warning(*warn) == (2, "ban", True)
    bot.ban_chat_member.assert_awaited_once_with(CHAT_ID, 42)
    stored = container.mongo.db["community_warnings"]
    assert await stored.count_documents({"active": True}) == 0
    assert await stored.count_documents({"action": "ban"}) == 2
    assert await container.mongo.db["community_moderation"].find_one(
        {"action": "warn_ban", "status": "done"}
    )


async def test_refused_limit_action_keeps_warnings(setup):
    container, bot, chat, _ = setup
    bot.ban_chat_member.side_effect = TelegramForbiddenError(
        SendMessage(chat_id=1, text="x"), "no rights"
    )
    warn = (container, bot, chat, 42, None, None, "")
    await warnings.add_warning(*warn)
    assert await warnings.add_warning(*warn) == (2, "ban", False)
    stored = container.mongo.db["community_warnings"]
    assert await stored.count_documents({"active": True}) == 2


async def test_non_admin_cannot_warn(setup, i18n):
    container, bot, _, _ = setup
    member = TelegramUser(id=50, is_bot=False, first_name="m")
    bot.get_chat_member.return_value = ChatMemberMember(user=member)
    message = MagicMock(sender_chat=None, from_user=member)
    message.chat.id = CHAT_ID
    message.reply = AsyncMock()
    command = MagicMock(command="warn", args="jdoe spam")
    await warnings.warning_command(message, command, bot, container, i18n, db_user=None)
    message.reply.assert_awaited_once_with(i18n.get("community-admin-only"))
    assert await container.mongo.db["community_warnings"].count_documents({}) == 0


async def test_non_owner_cannot_create_a_link(setup, i18n):
    container, bot, _, user = setup
    message = MagicMock(sender_chat=None)
    message.chat.id = CHAT_ID
    message.reply = AsyncMock()
    command = MagicMock(args="Friends type=core")
    await new_link(message, command, bot, container, i18n, db_user=user)
    message.reply.assert_awaited_once_with(i18n.get("link-owner-only"))
    bot.create_chat_invite_link.assert_not_awaited()


@pytest.mark.parametrize(
    "rules",
    [
        {"campuses": ["SKD"]},
        {"waves": ["25_01_TAS"]},
        {"nicknames": ["someone"]},
        {"education": ["intensive"]},
    ],
)
async def test_filter_denies_other_students(setup, rules):
    container, _, chat, user = setup
    await add_link(container, rules=rules)
    assert not await allows_link(container, chat, user, LINK)


async def test_filter_admits_matching_student(setup):
    container, _, chat, user = setup
    await add_link(
        container,
        rules={"campuses": ["TAS"], "nicknames": ["jdoe"], "education": ["core"]},
    )
    assert await allows_link(container, chat, user, LINK)


@pytest.mark.parametrize(
    "fields,state",
    [
        ({"enabled": False}, "revoked"),
        ({"expires_at": datetime(2020, 1, 1, tzinfo=UTC)}, "expired"),
        ({"max_uses": 1, "used_by": [ObjectId()]}, "used_up"),
    ],
)
async def test_dead_links_are_refused(setup, fields, state):
    container, _, chat, user = setup
    await add_link(container, **fields)
    policy = await container.mongo.db["web_community_join_links"].find_one({})
    assert link_state(policy, str(user.id)) == state
    assert not await allows_link(container, chat, user, LINK)


async def test_use_limit_counts_each_student_once(setup):
    container, _, chat, user = setup
    await add_link(container, max_uses=1)
    assert await claim_use(container, chat, LINK, user)
    assert await claim_use(container, chat, LINK, user)
    other = MagicMock(id=str(ObjectId()))
    assert not await claim_use(container, chat, LINK, other)


def test_parse_link_rejects_unknown_filters():
    parsed = parse_link("Core friends type=core nick=@JDoe days=7 uses=3")
    assert parsed["label"] == "Core friends"
    assert parsed["rules"]["nicknames"] == ["jdoe"]
    assert (parsed["days"], parsed["uses"]) == (7, 3)
    assert parse_link("x type=other") is None
    assert parse_link("x city=TAS") is None
    assert parse_link("type=core") is None


def admin(**rights):
    member = MagicMock(spec=ChatMemberAdministrator)
    member.user = MagicMock(id=42, is_bot=False)
    member.can_restrict_members = False
    member.can_delete_messages = False
    member.can_promote_members = False
    for name, value in rights.items():
        setattr(member, name, value)
    return member


def job(user, action):
    return {
        "community_id": "synthetic",
        "actor_id": str(user.id),
        "action": action,
    }


async def test_delete_only_admin_cannot_warn(setup):
    container, bot, _, user = setup
    bot.get_chat_member.return_value = admin(can_delete_messages=True)
    with pytest.raises(worker.JobRejected, match="manager_required"):
        await worker._authorized_chat(container, bot, job(user, "warn"), "warn")


async def test_former_owner_loses_control(setup):
    container, bot, _, user = setup
    chats = container.mongo.chat()
    await chats.update_one({}, {"$set": {"owner_id": ObjectId(str(user.id))}})
    bot.get_chat_member.return_value = admin()
    with pytest.raises(worker.JobRejected, match="manager_required"):
        await worker._authorized_chat(container, bot, job(user, "ban"), "ban")
    creator = MagicMock(spec=ChatMemberOwner)
    creator.user = MagicMock(id=777, is_bot=False)
    bot.get_chat_administrators.return_value = [creator]
    await sync_telegram_managers(container, bot, CHAT_ID)
    assert (await chats.find_one({}))["owner_id"] is None


async def test_anonymous_admin_cannot_change_warnings(setup, i18n):
    container, bot, _, _ = setup
    message = MagicMock()
    message.chat.id = message.sender_chat.id = CHAT_ID
    message.reply = AsyncMock()
    command = MagicMock(command="captcha", args="off")
    await warnings.settings_command(message, command, bot, container, i18n)
    message.reply.assert_awaited_once_with(i18n.get("community-post-openly"))
    assert (await container.mongo.chat().find_one({}))["moderation"]["captcha"]


@pytest.mark.parametrize("correct", [True, False])
async def test_challenge_never_undoes_an_admin_ban(setup, i18n, correct):
    container, bot, chat, _ = setup
    await captcha.challenge_member(container, bot, chat, 42, i18n)
    bot.get_chat_member.return_value = MagicMock(status="kicked")
    await press(container, bot, i18n, correct=correct)
    assert bot.restrict_chat_member.await_count == 1
    bot.ban_chat_member.assert_not_awaited()
    bot.unban_chat_member.assert_not_awaited()


async def test_failed_captcha_cools_down_longer_each_time(setup, i18n):
    container, bot, chat, _ = setup
    waits = []
    for _ in range(2):
        await captcha.challenge_request(container, bot, chat, 42, 4242, i18n)
        await press(container, bot, i18n, correct=False)
        waits.append(await captcha.cooldown(container, CHAT_ID, 42))
        bot.decline_chat_join_request.reset_mock()
        await captcha.challenge_request(container, bot, chat, 42, 4242, i18n)
        bot.decline_chat_join_request.assert_awaited_once()
        assert await pending(container) is None
        await container.redis.delete(f"community-captcha-wait:{CHAT_ID}:42")
    assert waits[1] > waits[0]


async def test_blocked_bot_still_records_web_warning(setup):
    container, bot, chat, user = setup
    bot.send_message.side_effect = TelegramForbiddenError(
        SendMessage(chat_id=42, text="x"), "blocked"
    )
    await worker._warn(
        container, bot, chat, "member", user, {"actor_id": str(ObjectId())}
    )
    assert await container.mongo.db["community_warnings"].count_documents({}) == 1


@pytest.mark.parametrize("args", ["x wave=,", "x campus=,", "x nick=@"])
def test_emptied_filter_is_rejected(args):
    assert parse_link(args) is None
