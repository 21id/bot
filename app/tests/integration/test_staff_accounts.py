"""Staff accounts: 21ID handles without a School 21 login."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from app.bot.workers import student_sync

import pytest
from bson import ObjectId

from .telegram import named, sent

TG, OTHER_TG = 1001, 2002
TOKEN = "a" * 32


@pytest.fixture
async def staff_id(container) -> ObjectId:
    """An invited staff account, stored the way the web admin writes it."""
    result = await container.mongo.db["user"].insert_one(
        {
            "account_type": "adm",
            "nickname": "adm_anna",
            "name": "Anna",
            "campus": None,
            "created_by": ObjectId(),
            "created_at": datetime.now(UTC),
            "verifications": [],
            "is_verified": False,
            "invite_otp": TOKEN,
            "invite_expires_at": datetime.now(UTC) + timedelta(days=7),
        }
    )
    return result.inserted_id


async def test_staff_invite_links_telegram_once(telegram, mailer, staff_id):
    calls = await telegram.send(TG, f"/start {TOKEN}")
    assert sent(calls) == [telegram.text("join-invite-success", nickname="adm_anna")]

    user = await telegram.container.user_service.get_by_telegram_id(TG)
    assert user.is_staff and user.is_verified and user.campus is None
    assert [record.method for record in user.verifications] == ["invite"]
    stored = await telegram.container.mongo.db["user"].find_one({"_id": staff_id})
    assert "invite_otp" not in stored and "invite_expires_at" not in stored
    assert stored["account_type"] == "adm" and stored["created_by"]

    calls = await telegram.send(OTHER_TG, f"/start {TOKEN}")
    assert sent(calls) == [telegram.text("join-invite-not-found")]
    mailer.send_from_template.assert_not_awaited()
    mailer.send_mail_html.assert_not_awaited()


async def test_expired_staff_invite_is_refused(telegram, staff_id):
    await telegram.container.mongo.db["user"].update_one(
        {"_id": staff_id},
        {"$set": {"invite_expires_at": datetime.now(UTC) - timedelta(seconds=1)}},
    )
    calls = await telegram.send(TG, f"/start {TOKEN}")
    assert sent(calls) == [telegram.text("join-invite-not-found")]
    assert await telegram.container.user_service.get_by_telegram_id(TG) is None


async def test_staff_are_never_looked_up_in_school_21(container, staff_id):
    user = await container.user_service.get_by_id(str(staff_id))
    assert await container.student_sync.refresh(user) is user

    jobs = container.mongo.db["student_sync_jobs"]
    job_id = str(uuid4())
    await jobs.insert_one(
        {
            "_id": job_id,
            "user_id": staff_id,
            "status": "pending",
            "created_at": datetime.now(UTC),
        }
    )
    assert await student_sync.process_next(container)

    job = await jobs.find_one({"_id": job_id})
    assert (job["status"], job["error_code"]) == ("failed", "not_a_student")
    container.s21api_client.get_student_by_nickname.assert_not_awaited()
    stored = await container.mongo.db["user"].find_one({"_id": staff_id})
    assert stored["campus"] is None and "school_synced_at" not in stored


async def test_find_names_the_role_instead_of_school_data(telegram, staff_id):
    await telegram.send(TG, f"/start {TOKEN}")
    await telegram.student(OTHER_TG, "me")

    calls = await telegram.send(OTHER_TG, "/find adm_anna")

    expected = telegram.text(
        "find-staff", nickname="adm_anna", role=telegram.text("staff-adm")
    )
    assert sent(calls)[0].startswith(expected)


async def test_inline_search_leaves_staff_out(telegram, staff_id):
    await telegram.send(TG, f"/start {TOKEN}")
    await telegram.student(OTHER_TG, "me")

    calls = await telegram.feed(
        inline_query={
            "id": "q",
            "from": {"id": OTHER_TG, "is_bot": False, "first_name": "N"},
            "query": "adm_anna",
            "offset": "",
        }
    )

    [result] = named(calls, "AnswerInlineQuery")[0].results
    assert result.id == "none"
    school = telegram.container.s21api_client
    school.get_student_by_nickname.assert_not_awaited()
    school.get_student_workplace_by_nickname.assert_not_awaited()
