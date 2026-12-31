import asyncio
from datetime import UTC, datetime, timedelta

from app.bot.routers.user.invite.callback import InviteStudent
from app.bot.workers import invitations
from app.infrastructure.mailer.client import DeliveryUnknownError

from bson import ObjectId
import pytest

from .telegram import Telegram
from .test_bot_private import answers, inline, school_student

ME, FRIEND = 100, 101


async def _letters(telegram: Telegram) -> list[dict]:
    cursor = telegram.container.mongo.db["mail_messages"].find(sort=[("created_at", 1)])
    return await cursor.to_list(None)


async def _request(telegram: Telegram, user_id: str, admin_id: str) -> None:
    await telegram.container.mongo.db["invitation_requests"].insert_one(
        {
            "_id": "r",
            "user_id": ObjectId(user_id),
            "requested_by": ObjectId(admin_id),
            "status": "queued",
            "created_at": datetime.now(UTC),
        }
    )


async def _status(telegram: Telegram) -> dict:
    return await telegram.container.mongo.db["invitation_requests"].find_one()


async def test_failed_smtp_does_not_lock_the_student(telegram, mailer) -> None:
    telegram.container.s21api_client.get_student_by_nickname.return_value = (
        school_student("newbie")
    )
    await telegram.student(ME, "me")
    await telegram.student(FRIEND, "friend")
    mailer.send_mail_html.side_effect = OSError("down")
    await telegram.press(ME, InviteStudent(invited_login="newbie"))
    mailer.send_mail_html.side_effect = None

    calls = await telegram.press(FRIEND, InviteStudent(invited_login="newbie"))

    assert answers(calls) == [telegram.text("invite-sent", nickname="newbie")]
    failed, delivered = await _letters(telegram)
    assert (failed["status"], failed["error_code"]) == ("failed", "smtp_failed")
    invited = await telegram.container.user_service.get_by_nickname("newbie")
    assert delivered["status"] == "sent" and delivered["sent_at"]
    assert delivered["user_id"] == ObjectId(invited.id)
    assert delivered["inviter"] == "friend"
    assert invited.invite_otp in delivered["html"]


async def test_expired_invitation_can_be_sent_again(telegram, mailer) -> None:
    school = telegram.container.s21api_client
    school.get_student_by_nickname.return_value = school_student("newbie")
    school.get_student_workplace_by_nickname.return_value = None
    await telegram.student(ME, "me")
    await telegram.student(
        None,
        "newbie",
        is_verified=False,
        invite_otp="old",
        invite_expires_at=datetime.now(UTC) - timedelta(days=1),
    )

    [result] = await inline(telegram, ME, "newbie")
    button = result.reply_markup.inline_keyboard[0][0]
    calls = await telegram.press(ME, button.callback_data)

    assert answers(calls) == [telegram.text("invite-sent", nickname="newbie")]
    invited = await telegram.container.user_service.get_by_nickname("newbie")
    assert invited.invite_otp != "old"
    assert invited.invite_expires_at > datetime.now(UTC)


async def test_worker_resends_with_a_fresh_token_once(telegram, mailer) -> None:
    admin = await telegram.student(ME, "boss")
    student = await telegram.student(
        None, "newbie", is_verified=False, invite_otp="old"
    )
    await _request(telegram, student.id, admin.id)

    assert await invitations.process_next(telegram.container)
    assert not await invitations.process_next(telegram.container)

    mailer.send_mail_html.assert_awaited_once()
    assert (await _status(telegram))["status"] == "sent"
    [letter] = await _letters(telegram)
    stored = await telegram.container.user_service.get_by_nickname("newbie")
    assert stored.invite_otp != "old" and stored.invite_otp in letter["html"]
    assert letter["inviter"] == "boss"
    assert letter["request_id"] == "r"


async def test_worker_refuses_a_registered_student(telegram, mailer) -> None:
    student = await telegram.student(ME, "boss")
    await _request(telegram, student.id, student.id)

    await invitations.process_next(telegram.container)

    mailer.send_mail_html.assert_not_awaited()
    assert (await _status(telegram))["error_code"] == "already_registered"


async def test_interrupted_send_is_not_repeated(telegram, mailer) -> None:
    student = await telegram.student(None, "newbie", is_verified=False)
    await _request(telegram, student.id, student.id)
    requests = telegram.container.mongo.db["invitation_requests"]
    await requests.update_one(
        {},
        {
            "$set": {
                "status": "sending",
                "claimed_at": datetime.now(UTC) - timedelta(hours=1),
            }
        },
    )

    await invitations.recover(telegram.container)

    assert not await invitations.process_next(telegram.container)
    assert (await _status(telegram))["error_code"] == "unconfirmed"
    mailer.send_mail_html.assert_not_awaited()


async def test_failed_resend_keeps_a_letter_and_the_old_token(telegram, mailer):
    student = await telegram.student(
        None, "newbie", is_verified=False, invite_otp="old"
    )
    await _request(telegram, student.id, student.id)
    mailer.send_mail_html.side_effect = OSError("down")

    await invitations.process_next(telegram.container)

    assert (await _status(telegram))["error_code"] == "smtp_failed"
    [letter] = await _letters(telegram)
    assert (letter["status"], letter["request_id"]) == ("failed", "r")
    stored = await telegram.container.user_service.get_by_nickname("newbie")
    assert stored.invite_otp == "old"


async def test_token_is_stored_before_the_letter_goes(telegram, mailer) -> None:
    student = await telegram.student(None, "newbie", is_verified=False)
    await _request(telegram, student.id, student.id)
    at_send = []

    async def stop(**_):
        stored = await telegram.container.user_service.get_by_nickname("newbie")
        at_send.append(stored.invite_otp)
        raise asyncio.CancelledError

    mailer.send_mail_html.side_effect = stop
    with pytest.raises(asyncio.CancelledError):
        await invitations.process_next(telegram.container)

    [letter] = await _letters(telegram)
    assert at_send[0] in letter["html"]
    stored = await telegram.container.user_service.get_by_nickname("newbie")
    assert stored.invite_otp == at_send[0]


async def test_letter_that_may_have_arrived_keeps_token_and_lock(
    telegram, mailer
) -> None:
    telegram.container.s21api_client.get_student_by_nickname.return_value = (
        school_student("newbie")
    )
    await telegram.student(ME, "me")
    mailer.send_mail_html.side_effect = DeliveryUnknownError("timeout")

    await telegram.press(ME, InviteStudent(invited_login="newbie"))

    [letter] = await _letters(telegram)
    assert letter["error_code"] == "unconfirmed"
    stored = await telegram.container.user_service.get_by_nickname("newbie")
    assert stored.invite_otp in letter["html"]
    assert await telegram.container.redis.exists("rl:invite-login:newbie")
