"""Exact-link policies and durable Telegram link creation."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

import sentry_sdk

from app.bootstrap import Container
from app.domain.chat.chat import Chat
from app.domain.user.user import User

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import ChatMemberAdministrator, ChatMemberOwner
from bson import ObjectId
from pymongo import ReturnDocument


def matches_rules(rules: dict[str, Any], user: User, tribe: str | None = None) -> bool:
    """Require every populated criterion, accepting any value within it."""
    values = {
        "campuses": user.campus.short_name,
        "tribes": tribe,
        "waves": user.wave_name,
        "student_ids": user.id,
    }
    return all(
        not rules.get(key)
        or (value is not None and str(value) in {str(v) for v in rules[key]})
        for key, value in values.items()
    )


async def allows_link(
    container: Container, chat: Chat, user: User | None, invite_link: str | None
) -> bool:
    """Apply managed policy before falling back to historical chat defaults."""
    if user and chat.blocks(user.school_status):
        return False
    links = container.mongo.db["web_community_join_links"]
    policy = (
        await links.find_one(
            {"community_id": chat.community_id, "invite_link": invite_link}
        )
        if invite_link
        else None
    )
    if policy is None:
        # Read storage, not the possibly stale Chat loaded before link creation.
        managed_chat = await container.mongo.db["chat"].find_one(
            {
                "chat_id": chat.chat_id,
                "managed_join_links": True,
            }
        )
        managed = managed_chat or await links.find_one(
            {
                "community_id": chat.community_id,
            }
        )
        return not managed and bool(
            user and user.is_verified and chat.allows(user.parallel)
        )
    if not policy.get("enabled") or not user or not user.is_verified:
        return False
    rules = policy.get("rules", {})
    tribe = None
    if rules.get("tribes"):
        membership = await container.mongo.db["web_school_tribe_memberships"].find_one(
            {
                "_id": ObjectId(str(user.id)),
                "campus": user.campus.short_name,
                "expires_at": {"$gt": datetime.now(UTC)},
            }
        )
        if membership:
            tribe = membership.get("tribe_id")
    return matches_rules(rules, user, tribe)


async def remember_request(
    container: Container, chat_id: int, telegram_id: int, invite_link: str | None
) -> None:
    """Retain the exact link across registration without exposing it in callbacks."""
    await container.mongo.db["web_community_join_requests"].update_one(
        {"chat_id": chat_id, "telegram_id": telegram_id},
        {"$set": {"invite_link": invite_link, "created_at": datetime.now(UTC)}},
        upsert=True,
    )


async def _require_link_permissions(bot: Bot, chat: Chat, actor: User | None) -> None:
    """Require verified community ownership and Telegram invite permissions."""
    if (
        not actor
        or not actor.is_verified
        or actor.telegram_id is None
        or str(chat.owner_id) != str(actor.id)
    ):
        raise ValueError("owner_required")
    member = await bot.get_chat_member(chat.chat_id, actor.telegram_id)
    if not isinstance(member, ChatMemberOwner):
        raise ValueError("owner_required")
    me = await bot.get_chat_member(chat.chat_id, bot.id)
    if not isinstance(me, ChatMemberAdministrator) or not me.can_invite_users:
        raise ValueError("bot_invite_permission_required")


async def create_link(container: Container, bot: Bot, job: dict[str, Any]) -> None:
    """Create at most once; persist the response before publishing the policy."""
    db = container.mongo.db
    jobs = db["web_community_join_link_jobs"]
    chat = await container.chat_service.get_by_community_id(job["community_id"])
    actor = await container.user_service.get_by_id(str(job["actor_id"]))
    if not chat or not chat.is_configured or not chat.telegram_active:
        raise ValueError("community_unavailable")
    await _require_link_permissions(bot, chat, actor)
    # Monotonic barrier: never restore legacy defaults, even after a rejected or
    # ambiguous Telegram call. A missing policy must deny from this point onward.
    marked = await db["chat"].update_one(
        {"chat_id": chat.chat_id, "community_id": job["community_id"]},
        {"$set": {"managed_join_links": True}},
    )
    if not marked.matched_count:
        raise ValueError("community_unavailable")
    link = job.get("invite_link")
    if not link:
        started = await jobs.update_one(
            {"_id": job["_id"], "creation_started": {"$ne": True}},
            {"$set": {"creation_started": True}},
        )
        if not started.modified_count:
            raise ValueError("creation_outcome_unknown")
        job["creation_started"] = True
        try:
            result = await bot.create_chat_invite_link(
                chat.chat_id, name=job["label"], creates_join_request=True
            )
        except TelegramBadRequest, TelegramForbiddenError:
            job["creation_rejected"] = True
            raise
        link = result.invite_link
        await jobs.update_one({"_id": job["_id"]}, {"$set": {"invite_link": link}})
    await db["web_community_join_links"].update_one(
        {"_id": job["_id"]},
        {
            "$setOnInsert": {
                "community_id": job["community_id"],
                "invite_link": link,
                "enabled": True,
                "label": job["label"],
                "rules": job["rules"],
                "created_at": datetime.now(UTC),
            }
        },
        upsert=True,
    )
    await jobs.update_one(
        {"_id": job["_id"]},
        {"$set": {"status": "done", "finished_at": datetime.now(UTC)}},
    )


async def _poll_links(container: Container, bot: Bot) -> None:
    """Consume durable pending jobs without ever logging sensitive invite links."""
    jobs = container.mongo.db["web_community_join_link_jobs"]
    while True:
        job = await jobs.find_one_and_update(
            {
                "$or": [
                    {"status": "pending"},
                    {
                        "status": "processing",
                        "started_at": {"$lt": datetime.now(UTC) - timedelta(minutes=5)},
                    },
                ]
            },
            {"$set": {"status": "processing", "started_at": datetime.now(UTC)}},
            return_document=ReturnDocument.AFTER,
        )
        if job is None:
            await asyncio.sleep(3)
            continue
        try:
            await create_link(container, bot, job)
        except Exception:
            await jobs.update_one(
                {"_id": job["_id"]},
                {
                    "$set": {
                        "status": "failed",
                        "error": (
                            "creation_outcome_unknown"
                            if job.get("creation_started")
                            and not job.get("creation_rejected")
                            else "creation_rejected"
                        ),
                    }
                },
            )


async def poll_links(container: Container, bot: Bot) -> None:
    """Resume durable queue consumption after transient storage failures."""
    while True:
        try:
            await _poll_links(container, bot)
        except Exception:
            sentry_sdk.add_breadcrumb(
                message="join link queue storage unavailable", level="warning"
            )
            await asyncio.sleep(3)
