"""Portal sign-in requests answered in the bot."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Any
from unittest.mock import AsyncMock
from uuid import uuid7

from app.bot.routers.user.web_signin.callback import (
    WebSignInAnswer,
    WebSignInDeny,
)
from app.bot.middlewares.deletion_lock import lock_deleting_accounts
from app.bot.routers.user.web_signin.report import report_undone
from app.tests.integration.telegram import Telegram, named, person, sent

import pytest
from aiogram.exceptions import TelegramForbiddenError, TelegramNetworkError
from aiogram.types import CallbackQuery, Update
from bson import ObjectId

TOKEN = "t" * 22
STUDENT = 501
OTHER = 502


async def request(telegram: Telegram, **fields: object) -> str:
    """A request as the web API stores it."""
    key = uuid7().hex
    await telegram.container.web_signins.rows.insert_one(
        {
            "_id": key,
            "token": sha256(TOKEN.encode()).hexdigest(),
            "number": 47,
            "choices": [12, 47, 88],
            "state": "pending",
            "app": "Rooms",
            "origin": "Firefox on Linux · 93.184.216.34",
            "place": "",
            "expires_at": datetime.now(UTC) + timedelta(minutes=5),
        }
        | fields
    )
    return key


async def row(telegram: Telegram, key: str) -> dict[str, Any]:
    found: dict[str, Any] | None = await telegram.container.web_signins.rows.find_one(
        {"_id": key}
    )
    assert found
    return found


async def open_link(
    telegram: Telegram, key: str, user: int = STUDENT, token: str = TOKEN
) -> list[Any]:
    return await telegram.send(user, f"/start si_{key}_{token}", username="sample")


def press(key: str, pick: int = 47) -> WebSignInAnswer:
    return WebSignInAnswer(key=key, pick=pick)


async def test_unknown_person_sees_the_request_and_types_a_nickname(
    telegram: Telegram,
) -> None:
    key = await request(telegram)
    calls = await open_link(telegram, key)

    [text] = sent(calls, STUDENT)
    assert "Rooms" in text and "Firefox on Linux" in text and "47" not in text
    assert "93.184.216.34" in text and "Approximately" not in text
    [message] = named(calls, "SendMessage")
    assert [b.text for b in message.reply_markup.inline_keyboard[0]] == [
        "12",
        "47",
        "88",
    ]
    assert (await row(telegram, key))["state"] == "opened"

    calls = await telegram.press(STUDENT, press(key))
    assert sent(calls) == [telegram.text("web-signin-nickname")]
    assert (await row(telegram, key))["state"] == "nickname"

    calls = await telegram.send(STUDENT, "not a nickname")
    assert sent(calls) == [telegram.text("nickname-invalid")]
    calls = await telegram.send(STUDENT, "NewOne")
    assert sent(calls) == [telegram.text("web-signin-continue")]

    stored = await row(telegram, key)
    assert stored["state"] == "confirmed" and stored["nickname"] == "newone"
    assert stored["telegram_id"] == STUDENT and "subject" not in stored
    # A claim only: the bot creates and links nothing
    assert not await telegram.container.user_service.get_by_telegram_id(STUDENT)
    assert await telegram.state(STUDENT).get_state() is None


async def test_linked_student_only_hands_over_the_nickname(
    telegram: Telegram,
) -> None:
    await telegram.student(STUDENT, "linked")
    key = await request(telegram)

    [text] = sent(await open_link(telegram, key))
    assert "linked" in text and "somebody sent you the link" in text
    calls = await telegram.press(STUDENT, press(key))

    assert sent(calls) == [telegram.text("web-signin-continue")]
    stored = await row(telegram, key)
    assert stored["nickname"] == "linked" and "subject" not in stored
    assert stored["registered"] is True


async def test_known_nickname_is_passed_on_without_asking(
    telegram: Telegram,
) -> None:
    await telegram.student(STUDENT, "parsed", is_verified=False)
    key = await request(telegram)
    await open_link(telegram, key)

    calls = await telegram.press(STUDENT, press(key))

    assert sent(calls) == [telegram.text("web-signin-continue")]
    stored = await row(telegram, key)
    assert stored["nickname"] == "parsed" and "subject" not in stored


@pytest.mark.parametrize("pick", [12, 0])
async def test_wrong_number_or_cancel_refuses_for_good(
    telegram: Telegram, pick: int
) -> None:
    await telegram.student(STUDENT, "linked")
    key = await request(telegram)
    await open_link(telegram, key)

    calls = await telegram.press(STUDENT, press(key, pick))
    assert sent(calls) == [telegram.text("web-signin-refused")]
    calls = await telegram.press(STUDENT, press(key))

    assert sent(calls) == [telegram.text("web-signin-unavailable")]
    assert (await row(telegram, key))["state"] == "refused"
    calls = await open_link(telegram, key)
    assert sent(calls) == [telegram.text("web-signin-unavailable")]


async def test_a_second_account_stops_the_request(telegram: Telegram) -> None:
    await telegram.student(OTHER, "other")
    key = await request(telegram)
    await open_link(telegram, key)

    calls = await open_link(telegram, key, user=OTHER)
    assert sent(calls) == [telegram.text("web-signin-unavailable")]
    calls = await telegram.press(OTHER, press(key))
    assert sent(calls) == [telegram.text("web-signin-unavailable")]
    # A wrong number from someone else must not refuse the first person's request
    await telegram.press(OTHER, press(key, 12))

    stored = await row(telegram, key)
    # The first account keeps the claim, but the page now offers a new link
    assert stored["state"] == "taken" and stored["telegram_id"] == STUDENT
    calls = await telegram.press(STUDENT, press(key))
    assert sent(calls) == [telegram.text("web-signin-unavailable")]


@pytest.mark.parametrize(
    ("fields", "token"),
    [
        ({"expires_at": datetime(2000, 1, 1, tzinfo=UTC)}, TOKEN),
        ({"state": "done"}, TOKEN),
        ({}, "x" * 22),
    ],
)
async def test_expired_used_or_forged_link_is_refused(
    telegram: Telegram, fields: dict[str, Any], token: str
) -> None:
    key = await request(telegram, **fields)
    calls = await open_link(telegram, key, token=token)
    assert sent(calls) == [telegram.text("web-signin-unavailable")]
    assert "telegram_id" not in await row(telegram, key)


async def test_each_telegram_account_is_limited(telegram: Telegram) -> None:
    for _ in range(10):
        await open_link(telegram, await request(telegram))
    key = await request(telegram)

    [text] = sent(await open_link(telegram, key))

    assert "600" in text or "599" in text
    assert (await row(telegram, key))["state"] == "pending"


async def test_page_learns_that_the_bot_cannot_write(telegram: Telegram) -> None:
    key = await request(telegram)
    telegram.session.errors["SendMessage"] = TelegramForbiddenError

    await open_link(telegram, key)

    assert (await row(telegram, key))["state"] == "blocked"


async def test_place_is_said_to_be_approximate(telegram: Telegram) -> None:
    key = await request(telegram, place="Tashkent, Uzbekistan")

    [text] = sent(await open_link(telegram, key))

    assert telegram.text("web-signin-place", place="Tashkent, Uzbekistan") in text


async def confirmed(telegram: Telegram, **fields: object) -> str:
    """A request this student confirmed, with what the web API noted at sign-in."""
    key = await request(telegram, state="done", telegram_id=STUDENT, **fields)
    return key


async def test_this_was_not_me_asks_first_and_then_ends_the_request(
    telegram: Telegram,
) -> None:
    await telegram.student(STUDENT, "linked")
    key = await request(telegram)
    await open_link(telegram, key)
    calls = await telegram.press(STUDENT, press(key))
    [edit] = named(calls, "EditMessageText")
    button = edit.reply_markup.inline_keyboard[0][0]
    assert button.callback_data == WebSignInDeny(key=key, sure=0).pack()
    codes = telegram.container.web_signins.codes
    await codes.insert_one({"_id": "attempt", "telegram_request": key})

    calls = await telegram.press(STUDENT, button.callback_data)
    assert sent(calls) == [telegram.text("web-signin-not-me-ask")]
    assert (await row(telegram, key))["state"] == "confirmed"

    calls = await telegram.press(STUDENT, WebSignInDeny(key=key, sure=1))
    assert sent(calls) == [telegram.text("web-signin-denied")]
    assert (await row(telegram, key))["state"] == "denied"
    assert not await codes.find_one({"_id": "attempt"})


async def test_keeping_the_sign_in_changes_nothing(telegram: Telegram) -> None:
    key = await confirmed(telegram)
    calls = await telegram.press(STUDENT, WebSignInDeny(key=key, sure=2))
    assert sent(calls) == [telegram.text("web-signin-continue")]
    assert (await row(telegram, key))["state"] == "done"


async def test_this_was_not_me_signs_out_everywhere_and_reports_when_done(
    telegram: Telegram,
) -> None:
    student = await telegram.student(STUDENT, "linked")
    uid = str(student.id)
    signins = telegram.container.web_signins
    await signins.sessions.insert_many(
        [
            {"_id": "theirs", "members": {uid: "email"}},
            {"_id": "shared", "members": {uid: "email", "friend": "email"}},
            {"_id": "friend", "members": {"friend": "email"}},
        ]
    )
    key = await confirmed(
        telegram,
        session="theirs",
        subject=ObjectId(uid),
        signed_at=datetime.now(UTC),
        had_telegram=STUDENT,
        full=True,
    )
    for sure in (0, 1):
        calls = await telegram.press(OTHER, WebSignInDeny(key=key, sure=sure))
        assert sent(calls) == [telegram.text("web-signin-unavailable")]
    assert await signins.sessions.count_documents({}) == 3

    calls = await telegram.press(STUDENT, WebSignInDeny(key=key, sure=1))

    assert sent(calls) == [telegram.text("web-signin-undoing")]
    left = [d async for d in signins.sessions.find({}, sort=[("_id", 1)])]
    assert [(d["_id"], list(d["members"])) for d in left] == [
        ("friend", ["friend"]),
        ("shared", ["friend"]),
    ]
    job = await signins.revocations.find_one({"_id": key})
    assert job and job["status"] == "pending" and job["had_telegram"] == STUDENT

    # Nothing is reported while the web API is still at it
    assert not await report(telegram)
    await signins.revocations.update_one(
        {"_id": key},
        {"$set": {"status": "done", "changes": ["sessions", "passkey"]}},
    )
    telegram.session.errors["SendMessage"] = lambda method: TelegramNetworkError(
        method=method, message="unreachable"
    )
    assert await report(telegram)
    assert await signins.revocations.find_one({"_id": key})
    del telegram.session.errors["SendMessage"]
    await signins.revocations.update_one(
        {"_id": key}, {"$set": {"next_attempt_at": datetime.now(UTC)}}
    )
    [text] = [c.text for c in await report(telegram)]
    assert telegram.text("web-undone-passkey") in text
    assert telegram.text("web-undone-face") not in text
    assert not await signins.revocations.find_one({"_id": key})


async def signed_in(telegram: Telegram, full: bool) -> tuple[str, str]:
    """A confirmed request after its browser signed in, with two other sessions."""
    uid = str(ObjectId())
    await telegram.container.web_signins.sessions.insert_many(
        [
            {"_id": "opened", "members": {uid: "email"}},
            {"_id": "older", "members": {uid: "email"}},
        ]
    )
    key = await confirmed(
        telegram,
        session="opened",
        subject=ObjectId(uid),
        signed_at=datetime.now(UTC),
        had_telegram=None,
        full=full,
    )
    return key, uid


async def test_a_stranger_ends_only_the_session_the_request_opened(
    telegram: Telegram,
) -> None:
    key, _ = await signed_in(telegram, full=False)
    signins = telegram.container.web_signins

    calls = await telegram.press(STUDENT, WebSignInDeny(key=key, sure=1))

    # The same words as when nobody was signed in: nothing is told
    assert sent(calls) == [telegram.text("web-signin-denied")]
    assert [d["_id"] async for d in signins.sessions.find()] == ["older"]
    job = await signins.revocations.find_one({"_id": key})
    assert job and job["full"] is False and job["session"] == "opened"
    await signins.revocations.update_one(
        {"_id": key}, {"$set": {"status": "done", "changes": ["passkey"]}}
    )
    assert not await report(telegram)
    assert not await signins.revocations.find_one({"_id": key})


async def test_one_request_is_undone_once(telegram: Telegram) -> None:
    key, _ = await signed_in(telegram, full=True)
    signins = telegram.container.web_signins
    await telegram.press(STUDENT, WebSignInDeny(key=key, sure=1))
    await signins.revocations.delete_many({})

    calls = await telegram.press(STUDENT, WebSignInDeny(key=key, sure=1))

    assert sent(calls) == [telegram.text("web-signin-handling")]
    assert not await signins.revocations.count_documents({})


async def test_a_failure_before_the_mark_can_still_be_retried(
    telegram: Telegram,
) -> None:
    key, _ = await signed_in(telegram, full=True)
    signins = telegram.container.web_signins
    # Queued, but the mark was never written
    await signins.rows.update_one({"_id": key}, {"$set": {"state": "denied"}})

    calls = await telegram.press(STUDENT, WebSignInDeny(key=key, sure=1))

    assert sent(calls) == [telegram.text("web-signin-undoing")]
    assert await signins.revocations.count_documents({}) == 1


async def test_a_deleted_account_is_not_reported_as_done(
    telegram: Telegram,
) -> None:
    key, _ = await signed_in(telegram, full=True)
    await telegram.press(STUDENT, WebSignInDeny(key=key, sure=1))
    await telegram.container.web_signins.revocations.update_one(
        {"_id": key},
        {"$set": {"status": "done", "changes": ["deletion_started"]}},
    )

    [message] = await report(telegram)

    assert message.text == telegram.text("web-undone-deletion_started")


async def report(telegram: Telegram) -> list[Any]:
    """Run the worker's step once and return what it tried to send."""
    start = len(telegram.session.calls)
    try:
        await report_undone(telegram.container, telegram.bot)
    except TelegramNetworkError:
        pass
    return telegram.session.calls[start:]


async def test_a_locked_account_can_still_say_it_was_not_them(
    telegram: Telegram,
) -> None:
    await telegram.student(STUDENT, "linked")
    await telegram.container.mongo.db["user"].update_one(
        {"telegram_id": STUDENT}, {"$set": {"deletion_locked_at": datetime.now(UTC)}}
    )
    update = Update(
        update_id=1,
        callback_query=CallbackQuery(
            id="1",
            from_user=person(STUDENT),
            chat_instance="c",
            data=WebSignInDeny(key="a" * 32, sure=1).pack(),
        ),
    )
    handler = AsyncMock(return_value="handled")

    data = {"container": telegram.container}
    assert await lock_deleting_accounts(handler, update, data) == "handled"
