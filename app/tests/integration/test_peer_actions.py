import asyncio
from datetime import datetime, timedelta, UTC
from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.user.menu.callback import SetSharing, ToggleSharing
from app.bot.routers.user.menu.handlers.settings import refresh_settings, set_sharing
from app.bot.routers.user.search.callback import PeerReply
from app.bot.routers.user.report.handlers.replies import peer_reply
from app.bot.routers.user.search.callback import SendNotification
from app.bot.routers.user.search.delivery import ask, deliver_pending
from app.bot.routers.user.search.handlers.notify import notify_user
from app.bot.routers.user.search.handlers.search_command import contact_chosen, search
from app.domain.user.user import User

from aiogram.exceptions import TelegramRetryAfter
from aiogram.filters import CommandObject
from aiogram.methods import SendMessage
from bson import ObjectId
import pytest


@pytest.fixture
async def students(user_service, migrated_mongo, campus):
    people = []
    for index, nickname in enumerate(["sender", "target", "second", "third"]):
        await user_service.upsert(
            User(
                nickname=nickname,
                campus=campus,
                is_verified=True,
                telegram_id=100 + index,
                telegram_username=f"{nickname}_tg",
            )
        )
        people.append(await user_service.get_by_nickname(nickname))
    await migrated_mongo.db["web_profiles"].insert_one(
        {
            "_id": ObjectId(people[0].id),
            "phone_number": "+998000000000",
            "contacts": {"other": [{"label": "Chat", "value": "private-handle"}]},
        }
    )
    return people


def _callback(telegram_id: int, callback_id: str = "press") -> MagicMock:
    callback = MagicMock(id=callback_id, message=None)
    callback.from_user.id = telegram_id
    callback.answer = AsyncMock()
    return callback


async def _press(container, bot, i18n, who: User, op: str, action_id: str) -> str:
    callback = _callback(who.telegram_id)
    await peer_reply(
        callback, PeerReply(op=op, action_id=action_id), container, bot, i18n
    )
    return callback.answer.await_args.args[0]


async def test_private_contacts_stay_private_until_shared(container, students, i18n):
    sender, target, *_ = students
    bot = AsyncMock()

    assert (await ask(container, bot, "notify", sender, target))[0] == "delivered"
    text = bot.send_message.await_args.args[1]
    assert "@sender_tg" in text
    assert "+998000000000" not in text and "private-handle" not in text

    assert (await ask(container, bot, "share_contact", sender, target))[0] == (
        "delivered"
    )
    text = bot.send_message.await_args.args[1]
    assert "+998000000000" in text and "private-handle" in text


async def test_seen_is_told_to_the_sender_once(container, students, i18n):
    sender, target, *_ = students
    bot = AsyncMock()
    await ask(container, bot, "notify", sender, target, action_id="a1")
    bot.send_message.reset_mock()

    assert await _press(container, bot, i18n, target, "seen", "a1") == i18n.get(
        "peer-seen-ok"
    )
    assert await _press(container, bot, i18n, target, "seen", "a1") == i18n.get(
        "peer-seen-already"
    )
    bot.send_message.assert_awaited_once()
    assert bot.send_message.await_args.args[0] == sender.telegram_id


async def test_only_the_recipient_can_answer(container, students, i18n):
    sender, target, second, _ = students
    bot = AsyncMock()
    await ask(container, bot, "notify", sender, target, action_id="a1")

    assert await _press(container, bot, i18n, second, "block", "a1") == i18n.get(
        "peer-action-gone"
    )


async def test_third_distinct_reporter_pauses_the_sender(container, students, i18n):
    sender, *targets = students
    bot = AsyncMock()
    for index, target in enumerate(targets):
        await ask(container, bot, "notify", sender, target, action_id=f"a{index}")

    await _press(container, bot, i18n, targets[0], "report", "a0")
    assert await _press(container, bot, i18n, targets[0], "report", "a0") == i18n.get(
        "report-duplicate"
    )
    await _press(container, bot, i18n, targets[1], "report", "a1")
    assert not await container.notification_service.is_paused(sender.id)
    bot.send_message.reset_mock()

    await _press(container, bot, i18n, targets[2], "report", "a2")

    assert await container.notification_service.is_paused(sender.id)
    assert bot.send_message.await_args.args[0] == container.admin_id
    await container.redis.flushdb()
    assert (await ask(container, bot, "notify", sender, targets[0]))[0] == (
        "sender_paused"
    )


async def test_blocked_sender_and_blocked_bot_receive_nothing(container, students):
    sender, target, second, _ = students
    bot = AsyncMock()
    await container.notification_service.block(target.id, "user", sender.id)
    await container.notification_service.set_bot_blocked(second.telegram_id, True)

    assert (await ask(container, bot, "notify", sender, target))[0] == "unavailable"
    assert (await ask(container, bot, "notify", sender, second))[0] == "unreachable"
    bot.send_message.assert_not_awaited()


async def test_web_action_is_delivered_once(container, students, migrated_mongo):
    sender, target, *_ = students
    await migrated_mongo.db["peer_actions"].insert_one(
        {
            "_id": "web-1",
            "kind": "notify",
            "from_user_id": ObjectId(sender.id),
            "to_user_id": ObjectId(target.id),
            "community_id": None,
            "status": "pending",
            "created_at": datetime.now(UTC),
        }
    )
    bot = AsyncMock()

    await deliver_pending(container, bot)
    await deliver_pending(container, bot)

    bot.send_message.assert_awaited_once()
    action = await migrated_mongo.db["peer_actions"].find_one({"_id": "web-1"})
    assert action["status"] == "done"


async def test_old_button_notifies_and_shows_the_profile_to_the_finder(
    container, students, i18n
):
    sender, target, *_ = students
    bot = AsyncMock()
    bot.me.return_value = MagicMock(username="bot")

    await notify_user(
        _callback(sender.telegram_id),
        SendNotification(nickname="target"),
        container,
        bot,
        i18n,
    )

    first, second = bot.send_message.await_args_list
    assert (first.args[0], second.args[0]) == (target.telegram_id, sender.telegram_id)
    button = second.kwargs["reply_markup"].inline_keyboard[0][0]
    assert button.web_app.url == "https://app.21id.uz/students/target"


async def test_cleared_web_phone_is_not_replaced_by_the_old_one(
    container, students, migrated_mongo
):
    sender = students[0]
    sender.phone_number = "+998111111111"
    await migrated_mongo.db["web_profiles"].update_one(
        {"_id": ObjectId(sender.id)}, {"$set": {"phone_number": ""}}
    )

    seen = await container.notification_service.visibility(
        students[1].id, sender, explicit_share=True
    )

    assert seen.contacts.phone is None


async def test_fresh_school_tribe_wins_over_the_admin_list(
    container, students, migrated_mongo
):
    sender = students[0]
    uid = ObjectId(sender.id)
    await migrated_mongo.db["web_tribes"].insert_one(
        {"campus": "TAS", "name": "Manual", "members": [uid]}
    )
    service = container.notification_service
    assert await service.tribe(sender.id, "TAS") == "Manual"

    await migrated_mongo.db["web_school_tribe_memberships"].insert_one(
        {
            "_id": uid,
            "campus": "TAS",
            "tribe_name": "School",
            "expires_at": datetime.now(UTC) + timedelta(hours=1),
        }
    )
    assert await service.tribe(sender.id, "TAS") == "School"


async def _find(container, i18n, viewer: User, args: str, chat: str) -> MagicMock:
    message = AsyncMock()
    message.chat = MagicMock(type=chat)
    message.reply_to_message = None
    bot = AsyncMock()
    bot.me.return_value = MagicMock(username="bot")
    state = AsyncMock()
    await search(message, CommandObject(args=args), container, bot, i18n, viewer, state)
    return message


@pytest.mark.parametrize("args", ["101", "target_tg", "@Target_TG", "target"])
async def test_search_finds_a_student_without_any_opt_in(
    container, students, i18n, args
):
    message = await _find(container, i18n, students[0], args, "supergroup")

    assert "target" in message.answer.await_args.kwargs["text"]


async def test_reply_search_finds_a_student(container, students, i18n):
    sender, target, *_ = students
    message = AsyncMock()
    message.chat = MagicMock(type="supergroup")
    message.reply_to_message.from_user.id = target.telegram_id
    bot = AsyncMock()
    bot.me.return_value = MagicMock(username="bot")

    await search(
        message, CommandObject(args=None), container, bot, i18n, sender, AsyncMock()
    )

    assert "target" in message.answer.await_args.kwargs["text"]


@pytest.mark.parametrize("chat", ["private", "supergroup"])
async def test_bare_search_offers_the_contact_picker_only_in_private(
    container, students, i18n, chat
):
    message = AsyncMock()
    message.chat = MagicMock(type=chat)
    message.reply_to_message = None
    message.answer.return_value = MagicMock(message_id=7)
    state = AsyncMock()

    await search(
        message,
        CommandObject(args=None),
        container,
        AsyncMock(),
        i18n,
        students[0],
        state,
    )

    if chat == "private":
        button = message.answer.await_args.kwargs["reply_markup"].keyboard[0][0]
        assert button.request_users.max_quantity == 1
        state.update_data.assert_awaited_once_with(search_prompt_id=7)
    else:
        message.answer.assert_not_awaited()
        message.reply.assert_awaited_once_with(i18n.get("search-usage"))


@pytest.mark.parametrize(
    ("chosen", "hidden", "found"),
    [(101, False, True), (101, True, True), (999, False, False)],
)
async def test_chosen_contact_shows_the_card_of_a_registered_student(
    container, students, i18n, chosen, hidden, found
):
    sender, target, *_ = students
    if hidden:
        await container.notification_service.set_sharing(target.id, "telegram", False)
    message = AsyncMock()
    message.users_shared.users = [MagicMock(user_id=chosen)]
    bot = AsyncMock()
    bot.me.return_value = MagicMock(username="bot")
    bot.get_chat.return_value = MagicMock(has_private_forwards=False)
    state = AsyncMock()
    state.get_value.return_value = 7

    await contact_chosen(message, container, bot, i18n, sender, state)

    bot.delete_message.assert_awaited_once_with(message.chat.id, 7)
    first = message.answer.await_args_list[0]
    assert first.kwargs["reply_markup"].remove_keyboard
    if found:
        card = message.answer.await_args_list[1].kwargs
        assert "target" in card["text"]
        assert ("tg://" in card["text"]) is not hidden
    else:
        assert message.answer.await_count == 1
        assert first.args[0] == i18n.get("search-contact-not-found")


def _flood() -> TelegramRetryAfter:
    method = SendMessage(chat_id=1, text="x")
    return TelegramRetryAfter(method=method, message="flood", retry_after=90)


async def test_group_card_has_no_username(container, students, i18n):
    sender = students[0]

    message = await _find(container, i18n, sender, "target", "supergroup")

    assert "target_tg" not in message.answer.await_args.kwargs["text"]


@pytest.mark.parametrize(("owner", "viewer"), [(0, 1), (1, 0)])
async def test_a_block_in_either_direction_hides_contacts(
    container, students, i18n, owner, viewer
):
    service = container.notification_service
    await service.block(students[owner].id, "user", students[viewer].id)

    message = await _find(container, i18n, students[0], "target", "private")

    assert "target_tg" not in message.answer.await_args.kwargs["text"]


@pytest.mark.parametrize("args", ["101", "@target_tg"])
async def test_hidden_telegram_is_found_without_the_username(
    container, students, i18n, args
):
    sender, target, *_ = students
    await container.notification_service.set_sharing(target.id, "telegram", False)

    message = await _find(container, i18n, sender, args, "private")

    text = message.answer.await_args.kwargs["text"]
    assert "target" in text and "target_tg" not in text


async def test_flood_wait_requeues_and_pauses_the_queue(
    container, students, migrated_mongo
):
    sender, target, *_ = students
    bot = AsyncMock()
    bot.send_message.side_effect = _flood()

    result = await ask(container, bot, "notify", sender, target, action_id="f1")

    assert result == ("queued", 90)
    action = await migrated_mongo.db["peer_actions"].find_one({"_id": "f1"})
    assert action["status"] == "pending"
    assert await container.redis.ttl("rl:peer-delivery:global") > 80
    await deliver_pending(container, bot)
    bot.send_message.assert_awaited_once()

    bot.send_message.side_effect = None
    await container.redis.delete("rl:peer-delivery:global")
    await deliver_pending(container, bot)
    action = await migrated_mongo.db["peer_actions"].find_one({"_id": "f1"})
    assert action["status"] == "done"


async def test_web_and_bot_share_the_daily_limit(container, students, migrated_mongo):
    sender, target, *_ = students
    await migrated_mongo.db["peer_actions"].insert_many(
        [
            {
                "_id": f"web-{index}",
                "from_user_id": ObjectId(sender.id),
                "status": "done",
                "created_at": datetime.now(UTC),
            }
            for index in range(20)
        ]
    )
    bot = AsyncMock()

    assert await ask(container, bot, "notify", sender, target) == ("daily_limit", 0)
    bot.send_message.assert_not_awaited()


async def test_outdated_settings_button_never_publishes(container, students, i18n):
    sender = students[0]
    service = container.notification_service

    await refresh_settings(AsyncMock(), container, i18n, sender)
    assert not (await service.sharing(sender.id))["phone"]
    assert ToggleSharing.unpack("set_share:phone").kind == "phone"

    for _ in range(2):
        await set_sharing(
            AsyncMock(),
            SetSharing(kind="telegram", shared=False),
            container,
            i18n,
            sender,
        )
    assert not (await service.sharing(sender.id))["telegram"]


async def test_seen_is_not_confirmed_when_it_could_not_be_sent(
    container, students, i18n
):
    sender, target, *_ = students
    bot = AsyncMock()
    await ask(container, bot, "notify", sender, target, action_id="s1")
    bot.send_message.side_effect = _flood()

    assert await _press(container, bot, i18n, target, "seen", "s1") == i18n.get(
        "peer-seen-retry"
    )
    bot.send_message.side_effect = None
    assert await _press(container, bot, i18n, target, "seen", "s1") == i18n.get(
        "peer-seen-ok"
    )


async def test_immediate_send_honors_the_flood_pause(
    container, students, migrated_mongo
):
    sender, target, second, _ = students
    bot = AsyncMock()
    bot.send_message.side_effect = _flood()
    await ask(container, bot, "notify", sender, target, action_id="p1")

    outcome, seconds = await ask(
        container, bot, "notify", sender, second, action_id="p2"
    )

    assert outcome == "queued" and seconds > 80
    bot.send_message.assert_awaited_once()
    action = await migrated_mongo.db["peer_actions"].find_one({"_id": "p2"})
    assert action["status"] == "pending"


async def test_concurrent_sends_cannot_overspend_the_daily_limit(
    container, students, migrated_mongo
):
    sender, *targets = students
    await migrated_mongo.db["peer_actions"].insert_many(
        [
            {
                "_id": f"web-{index}",
                "from_user_id": ObjectId(sender.id),
                "status": "done",
                "created_at": datetime.now(UTC),
            }
            for index in range(19)
        ]
    )
    bot = AsyncMock()

    results = await asyncio.gather(
        *(ask(container, bot, "notify", sender, target) for target in targets)
    )

    assert sorted(result[0] for result in results) == [
        "daily_limit",
        "daily_limit",
        "delivered",
    ]
    assert await migrated_mongo.db["peer_actions"].count_documents({}) == 20


async def test_seen_without_a_linked_telegram_is_not_confirmed(
    container, students, migrated_mongo, i18n
):
    sender, target, *_ = students
    bot = AsyncMock()
    await ask(container, bot, "notify", sender, target, action_id="n1")
    await migrated_mongo.db["user"].update_one(
        {"_id": ObjectId(sender.id)}, {"$set": {"telegram_id": None}}
    )
    bot.send_message.reset_mock()

    assert await _press(container, bot, i18n, target, "seen", "n1") == i18n.get(
        "peer-seen-undelivered"
    )
    bot.send_message.assert_not_awaited()
    action = await migrated_mongo.db["peer_actions"].find_one({"_id": "n1"})
    assert action["seen_at"] is None
