"""Join captcha: a private question for the joiner, stored so restarts keep it."""

import asyncio
import secrets
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from typing import Any

import sentry_sdk

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.chat.community.join_links import (
    allows_link,
    claim_use,
    mark_passed,
    passed_key,
)
from app.bot.routers.chat.join.welcome import welcome_dm
from app.domain.chat.chat import Chat

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
)
from aiogram.types import ChatPermissions, InlineKeyboardButton, InlineKeyboardMarkup
from pymongo import ReturnDocument

# No look-alike characters, so the code can be read on any screen
ALPHABET = "ACDEFHJKLMNPRTUVWXY34679"
OPTIONS = 6
CALLBACK = "cp:"


def _code() -> str:
    return "".join(secrets.choice(ALPHABET) for _ in range(4))


async def cooldown(container: Container, chat_id: int, telegram_id: int) -> int:
    """Seconds before this account may try this chat's captcha again."""
    return max(
        0, await container.redis.ttl(f"community-captcha-wait:{chat_id}:{telegram_id}")
    )


async def _penalise(container: Container, doc: dict[str, Any]) -> int:
    """Count a failed challenge once; each failure waits five times longer."""
    if doc.get("wait"):
        return int(doc["wait"])
    who = f"{doc['chat_id']}:{doc['telegram_id']}"
    failures = await container.redis.incr(f"community-captcha-fails:{who}")
    await container.redis.expire(f"community-captcha-fails:{who}", 7 * 86400)
    wait = min(60 * 5 ** min(failures - 1, 5), 86400)
    await container.redis.set(f"community-captcha-wait:{who}", 1, ex=wait)
    await container.mongo.db["community_captcha"].update_one(
        {"_id": doc["_id"]}, {"$set": {"wait": wait}}
    )
    return wait


async def _gone(bot: Bot, chat_id: int, telegram_id: int) -> str | None:
    """Status of someone an administrator banned or who has left, else None."""
    status = (await bot.get_chat_member(chat_id, telegram_id)).status
    return status if status in ("kicked", "left") else None


async def _ban_for(bot: Bot, chat_id: int, telegram_id: int, seconds: int) -> None:
    # Telegram treats a ban under 30 seconds as permanent
    until = datetime.now(UTC) + timedelta(seconds=max(seconds, 60))
    await bot.ban_chat_member(chat_id, telegram_id, until_date=until)


async def kick(bot: Bot, chat_id: int, telegram_id: int) -> None:
    """Remove a member who can still come back later."""
    await bot.ban_chat_member(chat_id, telegram_id)
    await bot.unban_chat_member(chat_id, telegram_id, only_if_banned=True)


def question(
    i18n: I18nContext, doc: dict[str, Any]
) -> tuple[str, InlineKeyboardMarkup]:
    """Render the private question and its answer buttons."""
    buttons = [
        InlineKeyboardButton(
            text=option, callback_data=f"{CALLBACK}{doc['_id']}:{index}"
        )
        for index, option in enumerate(doc["options"])
    ]
    seconds = max(1, int((doc["expires_at"] - datetime.now(UTC)).total_seconds()))
    text = i18n.get(
        "captcha-question",
        chat_title=doc["title"],
        code=doc["code"],
        seconds=seconds,
    )
    return text, InlineKeyboardMarkup(inline_keyboard=[buttons[:3], buttons[3:]])


async def _open(
    container: Container, chat: Chat, telegram_id: int, kind: str
) -> dict[str, Any]:
    """Replace any earlier challenge of this account with a new one."""
    code = _code()
    options = {code}
    while len(options) < OPTIONS:
        options.add(_code())
    shuffled = sorted(options, key=lambda _: secrets.randbits(32))
    doc = {
        "_id": secrets.token_urlsafe(12),
        "chat_id": chat.chat_id,
        "telegram_id": telegram_id,
        "kind": kind,
        "title": chat.title or "-",
        "code": code,
        "options": shuffled,
        "expires_at": datetime.now(UTC)
        + timedelta(seconds=chat.moderation.captcha_timeout),
    }
    challenges = container.mongo.db["community_captcha"]
    await challenges.delete_many({"chat_id": chat.chat_id, "telegram_id": telegram_id})
    await challenges.insert_one(doc)
    return doc


async def _send(
    container: Container,
    bot: Bot,
    doc: dict[str, Any],
    i18n: I18nContext,
    target: int,
) -> bool:
    text, keyboard = question(i18n, doc)
    try:
        sent = await bot.send_message(target, text, reply_markup=keyboard)
    except TelegramAPIError:
        return False
    await container.mongo.db["community_captcha"].update_one(
        {"_id": doc["_id"]},
        {"$set": {"dm_chat_id": target, "dm_message_id": sent.message_id}},
    )
    return True


async def challenge_request(
    container: Container,
    bot: Bot,
    chat: Chat,
    telegram_id: int,
    user_chat_id: int,
    i18n: I18nContext,
) -> bool:
    """Ask before approving a join request. False when the DM cannot be sent."""
    wait = await cooldown(container, chat.chat_id, telegram_id)
    if wait:
        await bot.decline_chat_join_request(chat.chat_id, telegram_id)
        with suppress(TelegramAPIError):
            await bot.send_message(
                user_chat_id, i18n.get("captcha-cooldown", minutes=-(-wait // 60))
            )
        return True
    doc = await _open(container, chat, telegram_id, "request")
    if await _send(container, bot, doc, i18n, user_chat_id):
        return True
    await container.mongo.db["community_captcha"].delete_one({"_id": doc["_id"]})
    return False


async def challenge_member(
    container: Container, bot: Bot, chat: Chat, telegram_id: int, i18n: I18nContext
) -> None:
    """Mute a new member until solved, asking in private whenever Telegram allows.

    A member is never left muted without a way to answer.
    """
    if await container.redis.get(passed_key(chat.chat_id, telegram_id)):
        return
    wait = await cooldown(container, chat.chat_id, telegram_id)
    if wait:
        with suppress(TelegramAPIError):
            await _ban_for(bot, chat.chat_id, telegram_id, wait)
        return
    muted = ChatPermissions.model_validate(
        {field: False for field in ChatPermissions.model_fields}
    )
    try:
        await bot.restrict_chat_member(
            chat.chat_id,
            telegram_id,
            muted,
            use_independent_chat_permissions=True,
        )
    except TelegramAPIError:
        sentry_sdk.add_breadcrumb(message="captcha restrict failed", level="warning")
        return
    doc = await _open(container, chat, telegram_id, "restrict")
    if await _send(container, bot, doc, i18n, telegram_id):
        return
    # The bot was never started: the only group message carries no question
    try:
        username = (await bot.me()).username
        keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text=i18n.get("btn-captcha-open"),
                        url=f"https://t.me/{username}?start=cap_{chat.chat_id}",
                    )
                ]
            ]
        )
        sent = await bot.send_message(
            chat.chat_id,
            f'<a href="tg://user?id={telegram_id}">{telegram_id}</a> '
            + i18n.get("captcha-group"),
            reply_markup=keyboard,
            parse_mode="HTML",
        )
    except TelegramAPIError:
        await container.mongo.db["community_captcha"].delete_one({"_id": doc["_id"]})
        await _unmute(bot, chat.chat_id, telegram_id)
        return
    await container.mongo.db["community_captcha"].update_one(
        {"_id": doc["_id"]}, {"$set": {"group_message_id": sent.message_id}}
    )


async def resend(
    container: Container,
    bot: Bot,
    chat_id: int,
    telegram_id: int,
    i18n: I18nContext,
) -> bool:
    """Send the waiting question to a member who has just started the bot."""
    doc = await container.mongo.db["community_captcha"].find_one(
        {
            "chat_id": chat_id,
            "telegram_id": telegram_id,
            "outcome": None,
            "expires_at": {"$gt": datetime.now(UTC)},
        }
    )
    return doc is not None and await _send(container, bot, doc, i18n, telegram_id)


async def answer(
    container: Container, bot: Bot, telegram_id: int, data: str, i18n: I18nContext
) -> str:
    """Judge one button press and return the reply key."""
    token, _, index = data.removeprefix(CALLBACK).partition(":")
    challenges = container.mongo.db["community_captcha"]
    now = datetime.now(UTC)
    query = {
        "_id": token,
        "telegram_id": telegram_id,
        "outcome": None,
        "expires_at": {"$gt": now},
    }
    doc = await challenges.find_one(query)
    if not doc or not index.isdigit() or int(index) >= len(doc["options"]):
        return "captcha-expired"
    outcome = "pass" if doc["options"][int(index)] == doc["code"] else "fail"
    # Claimed once; the lease lets the sweeper finish it after a crash
    claimed = await challenges.find_one_and_update(
        query,
        {"$set": {"outcome": outcome, "expires_at": now + timedelta(seconds=60)}},
        return_document=ReturnDocument.AFTER,
    )
    if not claimed:
        return "captcha-expired"
    admitted = await settle(container, bot, claimed, i18n)
    if outcome == "fail":
        return "captcha-wrong"
    return "captcha-passed" if admitted else "captcha-not-eligible"


async def settle(  # noqa: C901
    container: Container, bot: Bot, doc: dict[str, Any], i18n: I18nContext
) -> bool:
    """Apply a decided challenge. Unfinished ones stay stored and are retried."""
    passed = doc.get("outcome") == "pass"
    chat_id, telegram_id = doc["chat_id"], doc["telegram_id"]
    admitted = passed
    wait = 0
    if passed:
        who = f"{chat_id}:{telegram_id}"
        await container.redis.delete(f"community-captcha-fails:{who}")
    else:
        wait = await _penalise(container, doc)
    try:
        if doc["kind"] == "request":
            admitted = passed and await _approve(container, bot, chat_id, telegram_id)
            if not admitted:
                await bot.decline_chat_join_request(chat_id, telegram_id)
        elif passed:
            await mark_passed(container, chat_id, telegram_id)
            # Lifting restrictions must not lift an administrator's ban
            if await _gone(bot, chat_id, telegram_id) != "kicked":
                await _unmute(bot, chat_id, telegram_id)
        elif not await _gone(bot, chat_id, telegram_id):
            await _ban_for(bot, chat_id, telegram_id, wait)
    except TelegramBadRequest, TelegramForbiddenError:
        # The request or member is gone, or the bot lost its rights
        sentry_sdk.add_breadcrumb(message="captcha outcome refused", level="warning")
        admitted = False
    await container.mongo.db["community_captcha"].delete_one({"_id": doc["_id"]})
    await _tidy(bot, doc, i18n, admitted)
    return admitted


async def _approve(
    container: Container, bot: Bot, chat_id: int, telegram_id: int
) -> bool:
    """Check the exact link again: it may have been revoked while solving."""
    chat = await container.chat_service.get_by_telegram_id(chat_id)
    user = await container.user_service.get_by_telegram_id(telegram_id)
    if not chat or not chat.is_configured or not user or not user.is_verified:
        return False
    pending = await container.mongo.db["web_community_join_requests"].find_one(
        {"chat_id": chat_id, "telegram_id": telegram_id}
    )
    invite_link = pending.get("invite_link") if pending else None
    if not await allows_link(container, chat, user, invite_link):
        return False
    if not await claim_use(container, chat, invite_link, user):
        return False
    await mark_passed(container, chat_id, telegram_id)
    await bot.approve_chat_join_request(chat_id, telegram_id)
    await welcome_dm(container, bot, chat, user, telegram_id)
    return True


async def _unmute(bot: Bot, chat_id: int, telegram_id: int) -> None:
    """Give back the group's default rights."""
    permissions = (await bot.get_chat(chat_id)).permissions
    await bot.restrict_chat_member(
        chat_id,
        telegram_id,
        permissions
        or ChatPermissions.model_validate(
            {field: True for field in ChatPermissions.model_fields}
        ),
        use_independent_chat_permissions=True,
    )


async def _tidy(
    bot: Bot, doc: dict[str, Any], i18n: I18nContext, admitted: bool
) -> None:
    """Remove the group prompt and replace the question with the result."""
    try:
        if doc.get("group_message_id"):
            await bot.delete_message(doc["chat_id"], doc["group_message_id"])
        if doc.get("dm_message_id"):
            key = "captcha-passed" if admitted else "captcha-closed"
            await bot.edit_message_text(
                i18n.get(key, chat_title=doc["title"]),
                chat_id=doc["dm_chat_id"],
                message_id=doc["dm_message_id"],
            )
    except TelegramAPIError:
        pass


async def sweep_once(container: Container, bot: Bot) -> bool:
    """Fail one overdue challenge, or finish one left over by a restart."""
    challenges = container.mongo.db["community_captcha"]
    now = datetime.now(UTC)
    doc = await challenges.find_one_and_update(
        {"expires_at": {"$lte": now}},
        {"$set": {"expires_at": now + timedelta(seconds=60)}},
        return_document=ReturnDocument.AFTER,
    )
    if not doc:
        return False
    if not doc.get("outcome"):
        doc["outcome"] = "fail"
        await challenges.update_one({"_id": doc["_id"]}, {"$set": {"outcome": "fail"}})
    user = await container.user_service.get_by_telegram_id(doc["telegram_id"])
    i18n = container.i18n_core.get_context((user and user.language) or "en")
    await settle(container, bot, doc, i18n)
    return True


async def sweep(container: Container, bot: Bot) -> None:
    """Enforce captcha timeouts, including ones that passed while offline."""
    while True:
        try:
            if await sweep_once(container, bot):
                continue
        except Exception as e:
            sentry_sdk.capture_exception(e)
        await asyncio.sleep(3)
