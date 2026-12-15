import asyncio
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

from app.bootstrap import Container
from app.domain.campus.campus import Campus
from app.domain.user.user import User
from app.tests.integration.test_registration_flow import STUDENT

from bson import ObjectId


async def test_web_onboarding_preserves_subject_and_requires_telegram_link(
    container: Container, campus: Campus
) -> None:
    """Email verification upgrades a legacy profile without trusting its Telegram."""
    users = container.user_service
    await users.upsert(
        User(login=STUDENT.login, campus=campus, telegram_id=25, is_verified=False)
    )
    original = await users.get_by_nickname(STUDENT.login)
    assert original
    lookup = cast(AsyncMock, container.s21api_client.get_student_by_nickname)
    lookup.return_value = STUDENT
    now = datetime.now(UTC)
    job_id = str(uuid4())
    jobs = container.mongo.db["web_onboarding"]
    await jobs.insert_one(
        {
            "_id": job_id,
            "nickname": STUDENT.login,
            "status": "pending",
            "created_at": now,
            "expires_at": now + timedelta(minutes=5),
        }
    )

    await container.web_accounts.onboard_next()

    job = await jobs.find_one({"_id": job_id})
    assert job and job["status"] == "ready" and job["subject"] == ObjectId(original.id)
    user = await users.get_by_nickname(STUDENT.login)
    assert user and user.is_verified and user.telegram_id is None
    assert len(user.verifications) == 1 and user.verifications[0].telegram_id is None
    await container.web_accounts.onboard_next()
    assert await users.get_by_nickname(STUDENT.login) == user


async def test_web_link_is_timed_single_use_and_prevents_relinking(
    container: Container, campus: Campus
) -> None:
    """Concurrent links can attach only one free Telegram account to the subject."""
    users = container.user_service
    await users.upsert(User(login="student", campus=campus, is_verified=True))
    await users.upsert(
        User(login="member", campus=campus, telegram_id=25, is_verified=True)
    )
    student = await users.get_by_nickname("student")
    assert student
    now = datetime.now(UTC)
    tokens = ["A" * 43, "B" * 43, "C" * 43]
    await container.mongo.db["web_links"].insert_many(
        [
            {
                "_id": sha256(token.encode()).hexdigest(),
                "subject": ObjectId(student.id),
                "expires_at": now + timedelta(minutes=minutes),
            }
            for token, minutes in zip(tokens, [3, 3, -1], strict=True)
        ]
    )
    accounts = container.web_accounts
    assert not await accounts.redeem_link(tokens[2], 100)
    assert not await accounts.redeem_link(tokens[0], 25)

    first_token = await asyncio.gather(
        accounts.redeem_link(tokens[0], 100),
        accounts.redeem_link(tokens[0], 101),
    )
    assert first_token.count(True) == 1
    assert not await accounts.redeem_link(tokens[1], 102)
    assert not await accounts.redeem_link(tokens[0], 103)
    user = await users.get_by_id(student.id)
    assert user and user.telegram_id == (100 if first_token[0] else 101)


async def test_only_the_linked_invitee_can_answer_once(
    container: Container, campus: Campus
) -> None:
    """Only the intended student's current Telegram can set the pending decision."""
    users = container.user_service
    await users.upsert(
        User(login="guest", campus=campus, is_verified=True, telegram_id=25)
    )
    await users.upsert(
        User(login="owner", campus=campus, is_verified=True, telegram_id=26)
    )
    student = await users.get_by_nickname("guest")
    assert student
    now = datetime.now(UTC)
    invite_id = str(uuid4())
    invites = container.mongo.db["web_test_invites"]
    await invites.insert_one(
        {
            "_id": invite_id,
            "subject": ObjectId(student.id),
            "status": "pending",
            "created_at": now,
            "expires_at": now + timedelta(minutes=5),
        }
    )

    accounts = container.web_accounts
    assert not await accounts.answer_test_invite(invite_id, 26, "accepted")
    assert await accounts.answer_test_invite(invite_id, 25, "accepted")
    assert not await accounts.answer_test_invite(invite_id, 25, "declined")
    invite = await invites.find_one({"_id": invite_id})
    assert invite and invite["status"] == "accepted"
