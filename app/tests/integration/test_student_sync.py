import asyncio
from datetime import UTC, datetime, timedelta
from typing import cast
from unittest.mock import AsyncMock
from uuid import uuid4

from app.bootstrap import Container
from app.bot.workers import student_sync
from app.domain.campus.campus import Campus
from app.domain.user.user import User
from app.domain.verification.method import VerificationMethod
from app.tests.integration.test_registration_flow import STUDENT

from bson import ObjectId


async def _student(container: Container, campus: Campus, **fields: object) -> User:
    users = container.user_service
    await users.upsert(
        User(login=STUDENT.login, campus=campus, is_verified=True, wave_name="old")
    )
    user = await users.get_by_nickname(STUDENT.login)
    assert user
    if fields:
        await users.store_school_data(str(user.id), fields)
    user = await users.get_by_nickname(STUDENT.login)
    assert user
    return user


def _lookup(container: Container) -> AsyncMock:
    lookup = cast(AsyncMock, container.s21api_client.get_student_by_nickname)
    lookup.return_value = STUDENT
    return lookup


async def test_fresh_snapshot_is_not_fetched(
    container: Container, campus: Campus
) -> None:
    lookup = _lookup(container)
    user = await _student(
        container, campus, school_synced_at=datetime.now(UTC) - timedelta(hours=23)
    )
    assert await container.student_sync.refresh(user) == user
    lookup.assert_not_awaited()


async def test_stale_snapshot_is_stored_and_refreshes_the_card(
    container: Container, campus: Campus
) -> None:
    _lookup(container)
    user = await _student(
        container, campus, school_synced_at=datetime.now(UTC) - timedelta(hours=25)
    )
    await container.student_sync.refresh(user)

    stored = await container.user_service.get_by_nickname(STUDENT.login)
    assert stored and stored.wave_name == STUDENT.className
    assert stored.school_status == "ACTIVE"
    assert await container.mongo.db["community_id_refresh"].find_one(
        {"_id": ObjectId(user.id)}
    )


async def test_platform_failure_keeps_old_values(
    container: Container, campus: Campus
) -> None:
    _lookup(container).side_effect = RuntimeError("down")
    user = await _student(container, campus)

    assert (await container.student_sync.refresh(user)).wave_name == "old"
    stored = await container.user_service.get_by_nickname(STUDENT.login)
    assert stored and stored.wave_name == "old" and stored.school_synced_at is None


async def _job(container: Container, user_id: str, **fields: object) -> str:
    job_id = str(uuid4())
    await container.mongo.db["student_sync_jobs"].insert_one(
        {
            "_id": job_id,
            "user_id": ObjectId(user_id),
            "status": "pending",
            "created_at": datetime.now(UTC),
            **fields,
        }
    )
    return job_id


async def test_two_workers_run_one_job_once(
    container: Container, campus: Campus
) -> None:
    lookup = _lookup(container)
    user = await _student(container, campus)
    job_id = await _job(container, str(user.id))

    claimed = await asyncio.gather(
        student_sync.process_next(container), student_sync.process_next(container)
    )

    assert sorted(claimed) == [False, True]
    lookup.assert_awaited_once()
    job = await container.mongo.db["student_sync_jobs"].find_one({"_id": job_id})
    assert job and job["status"] == "done" and job["error_code"] is None
    assert job["before"]["wave_name"] == "old"
    assert job["after"]["wave_name"] == STUDENT.className
    assert set(job["after"]) == {"campus", "wave_name", "parallel", "school_status"}


async def test_stuck_job_is_recovered_with_a_safe_error(
    container: Container, campus: Campus
) -> None:
    _lookup(container).side_effect = RuntimeError("secret upstream detail")
    user = await _student(container, campus)
    job_id = await _job(
        container,
        str(user.id),
        status="processing",
        started_at=datetime.now(UTC) - timedelta(minutes=6),
    )

    assert await student_sync.process_next(container)

    job = await container.mongo.db["student_sync_jobs"].find_one({"_id": job_id})
    assert job and job["status"] == "failed"
    assert job["error_code"] == "platform_unavailable"


async def test_only_new_registrations_are_searchable_at_once(
    container: Container, campus: Campus
) -> None:
    users = container.user_service
    new = User(login="newbie", campus=campus, is_verified=True, telegram_id=1)
    await container.verification_service.complete(new, VerificationMethod.EMAIL_OTP, 1)
    await _student(container, campus)
    await container.mongo.users().update_one(
        {"nickname": STUDENT.login}, {"$set": {"telegram_id": 2}}
    )
    old = await users.get_by_nickname(STUDENT.login)
    assert old
    await container.verification_service.complete(old, VerificationMethod.EMAIL_OTP, 2)

    stored_new = await users.get_by_nickname("newbie")
    stored_old = await users.get_by_nickname(STUDENT.login)
    assert stored_new and stored_new.search_enabled_at
    assert stored_old and stored_old.search_enabled_at is None
