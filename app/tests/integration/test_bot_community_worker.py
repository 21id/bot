"""Web-queued moderation, announcements, links and cancellations."""

import asyncio
from datetime import UTC, datetime, timedelta

from app.bot.routers.chat.community import worker
from app.bot.routers.chat.community.join_links import revoke_once

import pytest
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from bson import ObjectId

from .telegram import (
    BOT_ID,
    GROUP,
    administrator,
    left,
    member,
    named,
    owner,
    sent,
)

BOSS, BOB, MOD = 11, 22, 44


@pytest.fixture
async def world(telegram, migrated_mongo):
    db = migrated_mongo.db
    boss = await telegram.student(BOSS, "boss")
    bob = await telegram.student(BOB, "bob")
    mod = await telegram.student(MOD, "mod")
    chat = await telegram.container.chat_service.register(GROUP, "Group")
    await db["chat"].update_one(
        {"chat_id": GROUP}, {"$set": {"owner_id": ObjectId(str(boss.id))}}
    )
    telegram.session.members = {
        BOSS: owner(BOSS),
        BOT_ID: administrator(BOT_ID, can_invite_users=True),
    }

    class World:
        tg = telegram
        community_id = chat.community_id

        def job(self, **values):
            return {
                "_id": ObjectId(),
                "community_id": self.community_id,
                "actor_id": ObjectId(str(boss.id)),
                "user_id": ObjectId(str(bob.id)),
                "created_at": datetime.now(UTC),
            } | values

        async def run(self, execute, job):
            start = len(telegram.session.calls)
            result = await execute(telegram.container, telegram.bot, job)
            return result, telegram.session.calls[start:]

    world = World()
    world.db, world.boss, world.bob, world.mod = db, boss, bob, mod
    return world


@pytest.mark.parametrize(
    ("action", "method"),
    [
        ("ban", "BanChatMember"),
        ("unban", "UnbanChatMember"),
        ("mute", "RestrictChatMember"),
        ("unmute", "RestrictChatMember"),
        ("demote", "PromoteChatMember"),
    ],
)
async def test_moderation_job_calls_telegram(world, action, method):
    _, calls = await world.run(worker._moderate, world.job(action=action))
    call = named(calls, method)[0]
    assert (call.chat_id, call.user_id) == (GROUP, BOB)
    if method == "RestrictChatMember":
        assert call.permissions.can_send_messages is (action == "unmute")
    if action == "demote":
        assert call.can_promote_members is False


async def test_timed_ban_and_promotion_use_the_requested_values(world):
    job = world.job(action="ban", duration_seconds=3600)
    _, calls = await world.run(worker._moderate, job)
    assert named(calls, "BanChatMember")[0].until_date == job["created_at"] + (
        timedelta(seconds=3600)
    )
    job = world.job(action="promote", permissions=["can_pin_messages"])
    _, calls = await world.run(worker._moderate, job)
    promoted = named(calls, "PromoteChatMember")[0]
    assert promoted.can_pin_messages and not promoted.can_restrict_members


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        ({"action": "explode"}, "unsupported_action"),
        ({"action": "ban", "duration_seconds": 5}, "invalid_duration"),
        ({"action": "ban", "duration_seconds": "60"}, "invalid_duration"),
        (
            {
                "action": "mute",
                "duration_seconds": 60,
                "created_at": datetime.now(UTC) - timedelta(hours=1),
            },
            "duration_elapsed",
        ),
        ({"action": "promote"}, "invalid_permissions"),
        ({"action": "promote", "permissions": ["can_do_all"]}, "invalid_permissions"),
        ({"action": "ban", "user_id": ObjectId()}, "target_unavailable"),
        ({"action": "ban", "community_id": "nope"}, "community_unavailable"),
    ],
)
async def test_invalid_moderation_is_rejected_without_side_effects(
    world, values, reason
):
    start = len(world.tg.session.calls)
    with pytest.raises(worker.JobRejected, match=reason):
        await world.run(worker._moderate, world.job(**values))
    assert all(
        type(c).__name__.startswith("Get") for c in world.tg.session.calls[start:]
    )


async def test_owner_and_self_are_protected(world):
    for target in (world.boss, world.mod):
        job = world.job(action="ban", user_id=ObjectId(str(target.id)))
        if target is world.mod:
            world.tg.session.members[MOD] = administrator(MOD)
        with pytest.raises(worker.JobRejected, match="target_protected"):
            await world.run(worker._moderate, job)


async def test_only_current_telegram_rights_authorize_a_manager(world):
    job = world.job(action="ban", actor_id=ObjectId(str(world.mod.id)))
    for rights in (member(MOD), administrator(MOD, can_delete_messages=True)):
        world.tg.session.members[MOD] = rights
        with pytest.raises(worker.JobRejected, match="manager_required"):
            await world.run(worker._moderate, job)
    world.tg.session.members[MOD] = administrator(MOD, can_restrict_members=True)
    _, calls = await world.run(worker._moderate, job)
    assert named(calls, "BanChatMember")

    # An administrator cannot grant rights they do not hold
    world.tg.session.members[MOD] = administrator(MOD, can_promote_members=True)
    promote = job | {"action": "promote", "permissions": ["can_pin_messages"]}
    with pytest.raises(worker.JobRejected, match="manager_required"):
        await world.run(worker._moderate, promote)
    promote["permissions"] = ["can_promote_members"]
    _, calls = await world.run(worker._moderate, promote)
    assert named(calls, "PromoteChatMember")

    world.tg.session.members[MOD] = owner(MOD)
    _, calls = await world.run(worker._moderate, job)
    assert named(calls, "BanChatMember")
    await world.db["chat"].update_one(
        {}, {"$set": {"manager_ids": [ObjectId(str(world.mod.id))]}}
    )
    world.tg.session.members[MOD] = member(MOD)
    _, calls = await world.run(worker._moderate, job)
    assert named(calls, "BanChatMember")

    with pytest.raises(worker.JobRejected, match="manager_required"):
        await world.run(worker._moderate, job | {"actor_id": ObjectId()})
    _, calls = await world.run(
        worker._moderate, job | {"actor_id": None, "actor_is_admin": True}
    )
    assert named(calls, "BanChatMember")


async def test_queued_warning_notifies_counts_and_is_rate_limited(world):
    job = world.job(action="warn", reason="spam")
    _, calls = await world.run(worker._moderate, job)
    assert sent(calls, BOB) == [
        world.tg.text("community-warn", title="Group", reason="spam")
    ]
    assert await world.db["community_warnings"].count_documents({"active": True}) == 1
    with pytest.raises(worker.JobRejected, match="rate_limited"):
        await world.run(worker._moderate, job)


async def test_queued_warning_counts_even_if_the_student_blocked_the_bot(world):
    world.tg.session.errors["SendMessage"] = TelegramForbiddenError
    await world.db["chat"].update_one({}, {"$set": {"moderation.warn_limit": 1}})
    world.tg.session.errors["RestrictChatMember"] = TelegramBadRequest
    with pytest.raises(worker.JobRejected, match="telegram_rejected"):
        await world.run(worker._moderate, world.job(action="warn"))
    assert await world.db["community_warnings"].count_documents({"active": True}) == 1


async def test_queued_warning_needs_a_present_member(world):
    world.tg.session.members[BOB] = left(BOB)
    with pytest.raises(worker.JobRejected, match="target_unavailable"):
        await world.run(worker._moderate, world.job(action="warn"))


# - - - announcements - - -


async def members(world, *students, current=True, opted=True):
    for student in students:
        await world.db["community_membership"].insert_one(
            {
                "community_id": world.community_id,
                "user_id": ObjectId(str(student.id)),
                "is_current": current,
                "announcements_opt_in": opted,
            }
        )


def announcement(world, count=2, **values):
    return world.job(audience="current", text="News", confirmed_count=count, **values)


async def queued(world, job):
    await world.db["community_announcement"].insert_one(job | {"status": "pending"})
    return await world.tg.container.communities.claim("community_announcement")


async def test_announcement_reaches_each_confirmed_member_once(world, redis):
    await members(world, world.bob, world.mod)
    job = await queued(world, announcement(world))

    result, calls = await world.run(worker._announce, job)

    assert result == {"sent_count": 2, "failed_count": 0}
    assert sorted(c.chat_id for c in named(calls, "SendMessage")) == [BOB, MOD]
    result, calls = await world.run(worker._announce, job)
    assert result["sent_count"] == 2 and not named(calls, "SendMessage")


async def test_announcement_counts_refused_and_retried_deliveries(world, redis):
    await members(world, world.bob, world.mod, current=False)
    attempts = []

    def fail(method):
        attempts.append(method.chat_id)
        if method.chat_id == MOD:
            return TelegramForbiddenError(method=method, message="blocked")
        if attempts.count(BOB) == 1:
            return TelegramRetryAfter(method=method, message="slow", retry_after=0)
        return None

    world.tg.session.errors["SendMessage"] = fail
    job = await queued(world, announcement(world) | {"audience": "former"})

    result, _ = await world.run(worker._announce, job)

    assert result == {"sent_count": 1, "failed_count": 1}
    assert attempts.count(BOB) == 2


async def test_announcement_retry_that_fails_again_is_counted(world, redis):
    await members(world, world.bob)
    world.tg.session.errors["SendMessage"] = lambda m: TelegramRetryAfter(
        method=m, message="slow", retry_after=0
    )
    job = await queued(world, announcement(world, 1))
    result, _ = await world.run(worker._announce, job)
    assert result == {"sent_count": 0, "failed_count": 1}


@pytest.mark.parametrize(
    ("values", "reason"),
    [
        ({"text": ""}, "invalid_announcement"),
        ({"audience": "all"}, "invalid_announcement"),
        ({"confirmed_count": 5}, "audience_changed"),
        ({"recipient_ids": []}, "audience_changed"),
        ({"claim": "stale"}, "claim_expired"),
    ],
)
async def test_announcement_is_not_sent_when_it_no_longer_matches(
    world, values, reason
):
    await members(world, world.bob)
    job = announcement(world, 1) | values
    start = len(world.tg.session.calls)
    with pytest.raises(worker.JobRejected, match=reason):
        await world.run(worker._announce, job)
    assert not named(world.tg.session.calls[start:], "SendMessage")


async def test_refresh_edits_every_recorded_id_post(world):
    store = world.tg.container.communities.store_id_post
    for message_id in (1, 2, 3, 4):
        await store(world.community_id, world.bob.id, GROUP, message_id)
    errors = {
        2: (TelegramBadRequest, "message is not modified"),
        3: (TelegramBadRequest, "message to edit not found"),
        4: (TelegramForbiddenError, "kicked"),
    }

    def fail(method):
        if method.message_id not in errors:
            return None
        kind, text = errors[method.message_id]
        return kind(method=method, message=text)

    world.tg.session.errors["EditMessageText"] = fail
    await world.tg.container.communities.request_id_refresh(world.bob.id)
    job = await world.tg.container.communities.claim("community_id_refresh")

    result, calls = await world.run(worker._refresh, job)

    assert result == {"failed_count": 2}
    assert len(named(calls, "EditMessageText")) == 4
    with pytest.raises(worker.JobRejected, match="claim_expired"):
        await world.run(worker._refresh, job | {"claim": "stale"})
    with pytest.raises(worker.JobRejected, match="target_unavailable"):
        await world.run(worker._refresh, {"_id": ObjectId()})


async def test_cancellation_drops_pending_migrations_started_before_it(world):
    store = world.tg.container.communities
    service = world.tg.container.verification_service
    subject = f"{world.bob.id}:999999"
    before = datetime.now(UTC) - timedelta(minutes=1)
    await store.migration_started(subject, world.bob.id, before, 900)
    await service.start("migration_otp", subject, "bob", {"telegram_id": BOB})
    await store.migration_started(f"{world.bob.id}:menu:1", world.bob.id, before, 900)
    job = {
        "kind": "migration",
        "subject": ObjectId(str(world.bob.id)),
        "created_at": datetime.now(UTC) + timedelta(minutes=1),
    }

    await world.run(worker._cancel, job)

    assert not await service.get("migration_otp", subject)
    statuses = [
        r["status"] async for r in world.db["student_pending_migrations"].find()
    ]
    assert statuses == ["cancelled", "cancelled"]
    event = await world.db["student_events"].find_one({"outcome": "cancelled"})
    assert event["event"] == "migration"
    with pytest.raises(worker.JobRejected, match="unsupported_cancellation"):
        await world.run(worker._cancel, {"kind": "other"})


# - - - the queue consumers - - -


async def until(condition, task_factory, timeout=8):
    """Run a consumer loop until the database shows its effect."""
    task = asyncio.create_task(task_factory())
    try:
        async with asyncio.timeout(timeout):
            while not await condition():
                await asyncio.sleep(0.02)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


@pytest.mark.parametrize(
    ("values", "error", "expected"),
    [
        ({"action": "ban"}, None, ("done", None)),
        ({"action": "nope"}, None, ("failed", "unsupported_action")),
        ({"action": "ban"}, TelegramForbiddenError, ("failed", "telegram_rejected")),
        ({"action": "ban"}, RuntimeError("x"), ("failed", "processing_failed")),
    ],
)
async def test_worker_records_each_job_outcome(world, values, error, expected):
    if error:
        world.tg.session.errors["BanChatMember"] = error
    queue = world.db["community_moderation"]
    await queue.insert_one(world.job(status="pending", **values))

    async def finished():
        return (await queue.find_one())["status"] in ("done", "failed")

    await until(
        finished,
        lambda: worker.run(world.tg.container, world.tg.bot),
    )

    row = await queue.find_one()
    assert (row["status"], row.get("error")) == expected


async def test_join_link_job_is_created_once_and_revoked_in_telegram(world):
    jobs = world.db["web_community_join_link_jobs"]
    links = world.db["web_community_join_links"]

    def job(**values):
        return world.job(status="pending", label="Web", rules={}, **values)

    await jobs.insert_one(job())

    async def done():
        return (await jobs.find_one())["status"] == "done"

    await until(done, lambda: worker.run(world.tg.container, world.tg.bot))
    link = await links.find_one()
    assert link["enabled"] and link["invite_link"].startswith("https://t.me/+")

    await links.update_one({}, {"$set": {"enabled": False}})
    world.tg.session.errors["RevokeChatInviteLink"] = TelegramBadRequest
    assert await revoke_once(world.tg.container, world.tg.bot)
    assert (await links.find_one())["telegram_revoked"] is True
    assert not await revoke_once(world.tg.container, world.tg.bot)


@pytest.mark.parametrize(
    ("values", "refusal", "error"),
    [
        ({}, TelegramBadRequest, "creation_rejected"),
        ({}, RuntimeError("lost"), "creation_outcome_unknown"),
        # A crash after asking Telegram: the link may exist already
        ({"creation_started": True}, None, "creation_outcome_unknown"),
        ({"community_id": "gone"}, None, "creation_rejected"),
    ],
)
async def test_join_link_failures_never_retry_blindly(world, values, refusal, error):
    if refusal:
        world.tg.session.errors["CreateChatInviteLink"] = refusal
    jobs = world.db["web_community_join_link_jobs"]
    await jobs.insert_one(world.job(status="pending", label="L", rules={}) | values)

    async def failed():
        return (await jobs.find_one())["status"] == "failed"

    await until(failed, lambda: worker.run(world.tg.container, world.tg.bot))

    assert (await jobs.find_one())["error"] == error
    assert await world.db["web_community_join_links"].count_documents({}) == 0


async def test_history_and_managers_are_synced_in_the_background(world):
    world.tg.session.admins = [administrator(MOD, can_restrict_members=True)]
    await world.tg.container.communities.update_membership(
        world.community_id, world.bob.id, BOB, True, datetime.now(UTC)
    )

    async def synced():
        chat = await world.db["chat"].find_one()
        published = await world.db["community_membership_event"].count_documents({})
        return published == 1 and chat.get("telegram_manager_ids")

    await until(synced, lambda: worker.run(world.tg.container, world.tg.bot))

    chat = await world.db["chat"].find_one()
    assert chat["telegram_manager_ids"] == [ObjectId(str(world.mod.id))]
