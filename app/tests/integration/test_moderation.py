import asyncio
from datetime import UTC, datetime, timedelta

from app.bot.routers.user.moderation.callback import (
    ModerationDecision,
    RevisionDecision,
)
from app.__main__ import moderation_admin_id
from app.bot.workers import moderation
from app.domain.campus.campus import Campus

from aiogram.exceptions import TelegramForbiddenError
from bson import ObjectId
import pytest

from .telegram import Telegram, named, sent

MODERATOR, AUTHOR, ANNA, BORIS, CAROL, STRANGER = 500, 1, 2, 3, 4, 5


@pytest.fixture
async def bot(telegram: Telegram) -> Telegram:
    telegram.container.moderation_admin_id = MODERATOR
    telegram.container.s21api_client.get_tribe_logins.return_value = []
    await telegram.container.mongo.db["web_apps"].insert_one(
        {
            "_id": "ny",
            "name": "New Year",
            "status": "approved",
            "special_scopes": ["messages:moderated"],
            "mini": {"slug": "new-year", "status": "approved"},
        }
    )
    return telegram


async def _people(bot: Telegram) -> dict:
    return {
        name: await bot.student(telegram_id, name)
        for telegram_id, name in (
            (AUTHOR, "author"),
            (ANNA, "anna"),
            (BORIS, "boris"),
            (CAROL, "carol"),
        )
    }


async def _message(bot: Telegram, author_id: str, _id: str = "m", **fields) -> None:
    await bot.container.mongo.db["moderated_messages"].insert_one(
        {
            "_id": _id,
            "app_id": "ny",
            "author_id": ObjectId(author_id),
            "author_nickname": "author",
            "idempotency_key": _id,
            "audience": {"type": "wave", "value": "24_03_TAS"},
            "text": "<b>Thanks</b> & bye",
            "signed": False,
            "status": "pending",
            "created_at": datetime.now(UTC),
            **fields,
        }
    )


async def _stored(bot: Telegram, _id: str = "m") -> dict:
    return await bot.container.mongo.db["moderated_messages"].find_one({"_id": _id})


async def _drain(bot: Telegram) -> None:
    container = bot.container
    while True:
        await container.redis.delete("rl:broadcast")
        worked = await moderation.expand_next(container)
        if not await moderation.send_next(container, bot.bot) and not worked:
            return


def _calls(bot: Telegram) -> list:
    return named(bot.session.calls, "SendMessage")


def _approve(decision: str = "approved") -> ModerationDecision:
    return ModerationDecision(message_id="m", decision=decision)


async def test_only_the_moderator_decides_and_only_once(bot: Telegram) -> None:
    people = await _people(bot)
    await _message(bot, people["author"].id)

    assert await moderation.prompt_next(bot.container, bot.bot)
    assert not await moderation.prompt_next(bot.container, bot.bot)
    [prompt] = _calls(bot)
    assert prompt.chat_id == MODERATOR
    assert "&lt;b&gt;Thanks&lt;/b&gt; &amp; bye" in prompt.text
    assert "<b>Thanks" not in prompt.text
    assert "author" in prompt.text and "New Year" in prompt.text
    assert "about 3" in prompt.text

    await bot.press(STRANGER, _approve())
    assert (await _stored(bot))["status"] == "pending"

    await bot.press(MODERATOR, _approve())
    calls = await bot.press(MODERATOR, _approve("rejected"))
    assert [c.text for c in named(calls, "AnswerCallbackQuery")] == [
        bot.text("moderation-already-decided")
    ]
    stored = await _stored(bot)
    assert stored["status"] == "approved"
    assert stored["decided_by"] == MODERATOR

    bot.session.calls.clear()
    assert await moderation.notify_next(bot.container, bot.bot)
    assert not await moderation.notify_next(bot.container, bot.bot)
    assert sent(bot.session.calls, AUTHOR) == [
        bot.text("moderation-author-approved", app="New Year")
    ]


async def test_secret_delivery_respects_every_refusal(bot: Telegram) -> None:
    people = await _people(bot)
    await bot.student(6, "dora", app_messages=False)
    await bot.student(7, "egor", bot_blocked_at=datetime.now(UTC))
    await bot.student(8, "fred")
    users = bot.container.mongo.db["user"]
    await users.update_one({"telegram_id": 6}, {"$set": {"app_messages": False}})
    await bot.container.notification_service.block(people["boris"].id, "app", "ny")
    bot.session.errors["SendMessage"] = lambda method: (
        TelegramForbiddenError if method.chat_id == 8 else None
    )
    await _message(bot, people["author"].id, status="approved")

    await _drain(bot)

    assert sorted(c.chat_id for c in _calls(bot)) == [ANNA, CAROL, 8]
    delivered = [c for c in _calls(bot) if c.chat_id == ANNA][0]
    assert "author" not in delivered.text
    assert delivered.parse_mode is None
    assert delivered.text.endswith("<b>Thanks</b> & bye")
    [[button]] = delivered.reply_markup.inline_keyboard
    assert button.web_app.url == "https://app.21id.uz/mini/new-year"
    assert (await users.find_one({"telegram_id": 8}))["bot_blocked_at"]
    stored = await _stored(bot)
    assert (stored["status"], stored["recipients"], stored["delivered"]) == (
        "sent",
        6,
        2,
    )


async def test_restart_in_the_middle_never_repeats(bot: Telegram) -> None:
    people = await _people(bot)
    await _message(bot, people["author"].id, status="approved", signed=True)

    def stop(method):
        if method.chat_id == BORIS:
            raise asyncio.CancelledError
        return None

    bot.session.errors["SendMessage"] = stop
    with pytest.raises(asyncio.CancelledError):
        await _drain(bot)
    bot.session.errors.clear()
    await _drain(bot)
    deliveries = bot.container.mongo.db["moderated_deliveries"]
    await deliveries.update_many(
        {"status": "processing"},
        {"$set": {"claimed_at": datetime.now(UTC) - timedelta(hours=1)}},
    )
    await moderation.recover(bot.container)
    # An expansion repeated after a crash adds no second row
    await bot.container.mongo.db["moderated_messages"].update_one(
        {"_id": "m"}, {"$set": {"status": "approved"}}
    )
    await _drain(bot)

    assert sorted(c.chat_id for c in _calls(bot)) == [ANNA, BORIS, CAROL]
    assert all("author" in c.text for c in _calls(bot))
    assert (await _stored(bot))["delivered"] == 2


async def test_tree_message_is_sent_to_nobody(bot: Telegram) -> None:
    people = await _people(bot)
    await _message(bot, people["author"].id, audience={"type": "tree", "value": None})
    await moderation.prompt_next(bot.container, bot.bot)
    prompt = _calls(bot)[0].text
    assert bot.text("moderation-tree") in prompt
    assert bot.text("moderation-anonymous") in prompt
    assert bot.text("moderation-secret") not in prompt
    await bot.press(MODERATOR, _approve())
    bot.session.calls.clear()

    await moderation.notify_next(bot.container, bot.bot)
    await _drain(bot)

    assert [c.chat_id for c in _calls(bot)] == [AUTHOR]
    stored = await _stored(bot)
    assert (stored["status"], stored["recipients"]) == ("sent", 0)


async def test_tribe_joins_school_cache_and_admin_lists(bot: Telegram) -> None:
    people = await _people(bot)
    db = bot.container.mongo.db
    await db["web_school_tribe_memberships"].insert_many(
        [
            {
                "_id": ObjectId(people[name].id),
                "campus": "TAS",
                "tribe_name": tribe,
                "expires_at": datetime.now(UTC) + timedelta(hours=1),
            }
            for name, tribe in (("anna", "Owls"), ("boris", "Foxes"))
        ]
    )
    await db["web_tribes"].insert_one(
        {
            "name": "Owls",
            "campus": "TAS",
            # The fresh School 21 record of boris says otherwise
            "members": [ObjectId(people["boris"].id)],
        }
    )
    bot.container.s21api_client.get_tribe_logins.return_value = ["carol", "author"]
    await _message(
        bot,
        people["author"].id,
        audience={"type": "tribe", "value": "Owls"},
        status="approved",
    )

    await _drain(bot)

    assert sorted(c.chat_id for c in _calls(bot)) == [ANNA, CAROL]


async def test_without_a_moderator_nothing_is_sent(bot: Telegram) -> None:
    people = await _people(bot)
    await _message(bot, people["author"].id)
    bot.container.moderation_admin_id = None

    await asyncio.wait_for(moderation.run(bot.container, bot.bot), 1)

    assert not _calls(bot)
    assert (await _stored(bot))["status"] == "pending"


@pytest.mark.parametrize("change", [{"status": "suspended"}, {"special_scopes": []}])
async def test_app_without_the_grant_delivers_nothing(bot: Telegram, change) -> None:
    people = await _people(bot)
    await _message(bot, people["author"].id, status="approved")
    await bot.container.mongo.db["web_apps"].update_one({"_id": "ny"}, {"$set": change})

    await _drain(bot)

    assert not _calls(bot)
    stored = await _stored(bot)
    assert (stored["status"], stored["reason"]) == ("failed", "app_unavailable")


async def test_claim_during_expansion_is_released(bot: Telegram) -> None:
    people = await _people(bot)
    await _message(bot, people["author"].id, status="approved")
    deliveries = bot.container.mongo.db["moderated_deliveries"]
    await deliveries.insert_one(
        {"message_id": "m", "user_id": ObjectId(people["anna"].id), "status": "pending"}
    )

    await moderation.send_next(bot.container, bot.bot)

    assert (await deliveries.find_one())["status"] == "pending"
    await deliveries.update_one({}, {"$set": {"available_at": datetime.now(UTC)}})
    await _drain(bot)
    assert ANNA in [c.chat_id for c in _calls(bot)]


async def test_one_failing_campus_keeps_the_others(bot: Telegram) -> None:
    people = await _people(bot)
    await bot.student(6, "samar", campus=Campus(uuid="z-uuid", short_name="SKD"))

    async def logins(campus: str, tribe: str) -> list[str]:
        if campus == "c-uuid":
            raise OSError("down")
        return ["samar"]

    bot.container.s21api_client.get_tribe_logins.side_effect = logins
    await _message(
        bot,
        people["author"].id,
        audience={"type": "tribe", "value": "Owls"},
        status="approved",
    )

    await _drain(bot)

    assert [c.chat_id for c in _calls(bot)] == [6]


async def test_audience_name_stays_on_one_prompt_line(bot: Telegram) -> None:
    people = await _people(bot)
    await _message(
        bot,
        people["author"].id,
        audience={"type": "tribe", "value": "Owls\nRecipients: about 1"},
    )

    await moderation.prompt_next(bot.container, bot.bot)

    assert "Owls Recipients: about 1" in _calls(bot)[0].text


@pytest.mark.parametrize("value", ["abc", "-100", "0", " 5"])
async def test_malformed_moderator_disables_only_moderation(
    bot: Telegram, value: str
) -> None:
    people = await _people(bot)
    await _message(bot, people["author"].id)
    bot.container.moderation_admin_id = moderation_admin_id(value)

    await asyncio.wait_for(moderation.run(bot.container, bot.bot), 1)

    assert not _calls(bot)


async def test_removed_message_is_not_announced(bot: Telegram) -> None:
    people = await _people(bot)
    await _message(
        bot, people["author"].id, status="removed", decided_at=datetime.now(UTC)
    )

    assert not await moderation.notify_next(bot.container, bot.bot)
    await _drain(bot)

    assert not _calls(bot)


def _buttons(call) -> list[str]:
    return [b.callback_data for b in call.reply_markup.inline_keyboard[0]]


async def test_edited_text_needs_a_new_look(bot: Telegram) -> None:
    people = await _people(bot)
    await _message(bot, people["author"].id)
    await moderation.prompt_next(bot.container, bot.bot)
    old_approve, old_reject = _buttons(_calls(bot)[0])
    messages = bot.container.mongo.db["moderated_messages"]
    await messages.update_one({}, {"$set": {"text": "Edited", "revision": 1}})

    for data in (old_approve, old_reject, _approve().pack()):
        calls = await bot.press(MODERATOR, data)
        assert [c.text for c in named(calls, "AnswerCallbackQuery")] == [
            bot.text("moderation-changed")
        ]
    assert (await _stored(bot))["status"] == "pending"

    bot.session.calls.clear()
    assert await moderation.prompt_next(bot.container, bot.bot)
    assert not await moderation.prompt_next(bot.container, bot.bot)
    [prompt] = _calls(bot)
    assert "Edited" in prompt.text
    await bot.press(MODERATOR, _buttons(prompt)[0])
    stored = await _stored(bot)
    assert (stored["status"], stored["prompted_revision"]) == ("approved", 1)


async def test_prompts_from_before_revisions_still_work(bot: Telegram) -> None:
    people = await _people(bot)
    await _message(bot, people["author"].id, prompted_at=datetime.now(UTC))

    # Already shown and never edited: not shown again
    assert not await moderation.prompt_next(bot.container, bot.bot)
    await bot.press(MODERATOR, _approve())

    assert (await _stored(bot))["status"] == "approved"


async def test_item_edited_before_revisions_were_stored_is_shown_again(
    bot: Telegram,
) -> None:
    people = await _people(bot)
    await _message(bot, people["author"].id, prompted_at=datetime.now(UTC), revision=2)

    assert await moderation.prompt_next(bot.container, bot.bot)

    approve = _buttons(_calls(bot)[0])[0]
    assert (
        approve
        == RevisionDecision(message_id="m", decision="approved", revision=2).pack()
    )


async def test_removed_pending_item_cannot_be_decided(bot: Telegram) -> None:
    people = await _people(bot)
    await _message(bot, people["author"].id, status="removed", revision=1, text="")

    calls = await bot.press(MODERATOR, _approve())

    assert [c.text for c in named(calls, "AnswerCallbackQuery")] == [
        bot.text("moderation-already-decided")
    ]
    assert not await moderation.prompt_next(bot.container, bot.bot)
    assert not await moderation.notify_next(bot.container, bot.bot)
