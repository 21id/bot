"""Exact-link policies and durable Telegram link creation."""

import asyncio
import secrets
from datetime import UTC, datetime, timedelta
from os import getenv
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
        "campuses": user.campus.short_name if user.campus else None,
        "tribes": tribe,
        "waves": user.wave_name,
        "student_ids": user.id,
        "nicknames": user.nickname.lower(),
        "education": (
            None
            if not user.parallel
            else "core" if user.parallel == "Core program" else "intensive"
        ),
    }
    return all(
        not rules.get(key)
        or (value is not None and str(value) in {str(v) for v in rules[key]})
        for key, value in values.items()
    )


def passed_key(chat_id: int, telegram_id: int) -> str:
    """Marker of an account that needs no captcha right now."""
    return f"community-captcha-passed:{chat_id}:{telegram_id}"


async def mark_passed(container: Container, chat_id: int, telegram_id: int) -> None:
    """Do not challenge this account again when its membership update arrives."""
    await container.redis.set(passed_key(chat_id, telegram_id), 1, ex=600)


def private_url(code: str) -> str:
    """Address of the public page that leads to the bot."""
    base = getenv("COMMUNITY_LINK_BASE") or "https://community.21id.uz"
    return f"{base.rstrip('/')}/{code}"


def link_state(policy: dict[str, Any], user_id: str | None = None) -> str | None:
    """Why a link no longer admits this student, or None while it works."""
    if not policy.get("enabled"):
        return "revoked"
    expires_at = policy.get("expires_at")
    if expires_at and expires_at <= datetime.now(UTC):
        return "expired"
    limit = policy.get("max_uses")
    used = [str(uid) for uid in policy.get("used_by", [])]
    if limit and len(used) >= limit and user_id not in used:
        return "used_up"
    return None


async def claim_use(
    container: Container, chat: Chat, invite_link: str | None, user: User
) -> bool:
    """Count an admission against the link's limit, once per student."""
    if not invite_link:
        return True
    links = container.mongo.db["web_community_join_links"]
    key = {"community_id": chat.community_id, "invite_link": invite_link}
    policy = await links.find_one(key)
    if not policy or not policy.get("max_uses"):
        return True
    subject = ObjectId(str(user.id))
    claimed = await links.update_one(
        {
            **key,
            "$or": [
                {"used_by": subject},
                {
                    "$expr": {
                        "$lt": [
                            {"$size": {"$ifNull": ["$used_by", []]}},
                            "$max_uses",
                        ]
                    }
                },
            ],
        },
        {"$addToSet": {"used_by": subject}},
    )
    return claimed.matched_count == 1


async def allows_link(
    container: Container, chat: Chat, user: User | None, invite_link: str | None
) -> bool:
    """Apply managed policy before falling back to historical chat defaults."""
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
    if not user or not user.is_verified or link_state(policy, str(user.id)):
        return False
    rules = policy.get("rules", {})
    tribe = None
    if rules.get("tribes") and user.campus:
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


async def require_link_permissions(bot: Bot, chat: Chat, actor: User | None) -> None:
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


async def create_link(container: Container, bot: Bot, job: dict[str, Any]) -> str:
    """Create at most once; persist the response before publishing the policy."""
    db = container.mongo.db
    jobs = db["web_community_join_link_jobs"]
    chat = await container.chat_service.get_by_community_id(job["community_id"])
    actor = await container.user_service.get_by_id(str(job["actor_id"]))
    if not chat or not chat.is_configured or not chat.telegram_active:
        raise ValueError("community_unavailable")
    await require_link_permissions(bot, chat, actor)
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
                chat.chat_id,
                name=job["label"],
                creates_join_request=True,
                expire_date=job.get("expires_at"),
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
                "expires_at": job.get("expires_at"),
                "max_uses": job.get("max_uses"),
                "code": secrets.token_urlsafe(9),
                "created_at": datetime.now(UTC),
            }
        },
        upsert=True,
    )
    await jobs.update_one(
        {"_id": job["_id"]},
        {"$set": {"status": "done", "finished_at": datetime.now(UTC)}},
    )
    stored = await db["web_community_join_links"].find_one({"_id": job["_id"]})
    return str(stored["code"]) if stored else ""


async def revoke_once(container: Container, bot: Bot) -> bool:
    """Revoke one disabled link in Telegram too."""
    links = container.mongo.db["web_community_join_links"]
    row = await links.find_one({"enabled": False, "telegram_revoked": {"$ne": True}})
    if not row:
        return False
    chat = await container.chat_service.get_by_community_id(row["community_id"])
    if chat:
        try:
            await bot.revoke_chat_invite_link(chat.chat_id, row["invite_link"])
        except TelegramBadRequest, TelegramForbiddenError:
            sentry_sdk.add_breadcrumb(message="link revoke refused", level="warning")
    await links.update_one({"_id": row["_id"]}, {"$set": {"telegram_revoked": True}})
    return True


async def revoke_links(container: Container, bot: Bot) -> None:
    """Follow revocations made in the portal or the group."""
    while True:
        try:
            if await revoke_once(container, bot):
                await asyncio.sleep(1)
                continue
        except Exception:
            sentry_sdk.add_breadcrumb(message="link revoke failed", level="warning")
        await asyncio.sleep(5)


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
