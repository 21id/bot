"""Warnings with a per-chat limit and action, admin only, never deleted."""

from datetime import UTC, datetime, timedelta
from typing import Any

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.chat.community.captcha import kick
from app.domain.chat.chat import Chat
from app.domain.user.user import User

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import (
    ChatMemberAdministrator,
    ChatMemberOwner,
    ChatPermissions,
    Message,
)
from bson import ObjectId

router = Router(name="community_warnings")
MUTE = timedelta(days=1)


async def record(
    container: Container,
    chat: Chat,
    action: str,
    telegram_id: int,
    actor_id: str | None,
    reason: str,
) -> None:
    """Show a bot action in the community's moderation history."""
    target = await container.user_service.get_by_telegram_id(telegram_id)
    await container.mongo.db["community_moderation"].insert_one(
        {
            "community_id": chat.community_id,
            "user_id": ObjectId(str(target.id)) if target else None,
            "telegram_id": telegram_id,
            "actor_id": ObjectId(str(actor_id)) if actor_id else None,
            "action": action,
            "reason": reason,
            "status": "done",
            "created_at": datetime.now(UTC),
        }
    )


def _active(chat: Chat, telegram_id: int) -> dict[str, Any]:
    return {"chat_id": chat.chat_id, "telegram_id": telegram_id, "active": True}


async def add_warning(
    container: Container,
    bot: Bot,
    chat: Chat,
    telegram_id: int,
    actor_id: str | None,
    actor_telegram_id: int | None,
    reason: str,
) -> tuple[int, str | None, bool]:
    """Store a warning; at the limit apply the chat's action once.

    Returns the count, the action taken and whether Telegram accepted it.
    """
    warnings = container.mongo.db["community_warnings"]
    inserted = await warnings.insert_one(
        {
            **_active(chat, telegram_id),
            "community_id": chat.community_id,
            "reason": reason,
            "actor_id": actor_id and str(actor_id),
            "actor_telegram_id": actor_telegram_id,
            "created_at": datetime.now(UTC),
        }
    )
    count = await warnings.count_documents(_active(chat, telegram_id))
    settings = chat.moderation
    if count < settings.warn_limit:
        return count, None, True
    # Whoever retires this warning applies the action; concurrent ones do not
    batch = ObjectId()
    await warnings.update_many(
        _active(chat, telegram_id), {"$set": {"active": False, "batch": batch}}
    )
    mine = await warnings.find_one({"_id": inserted.inserted_id})
    if not mine or mine.get("batch") != batch:
        return count, None, True
    action = settings.warn_action
    try:
        if action == "kick":
            await kick(bot, chat.chat_id, telegram_id)
        elif action == "ban":
            await bot.ban_chat_member(chat.chat_id, telegram_id)
        else:
            await bot.restrict_chat_member(
                chat.chat_id,
                telegram_id,
                ChatPermissions.model_validate(
                    {field: False for field in ChatPermissions.model_fields}
                ),
                use_independent_chat_permissions=True,
                until_date=datetime.now(UTC) + MUTE,
            )
    except TelegramAPIError:
        await warnings.update_many({"batch": batch}, {"$set": {"active": True}})
        return count, action, False
    await warnings.update_many({"batch": batch}, {"$set": {"action": action}})
    await record(container, chat, f"warn_{action}", telegram_id, actor_id, reason)
    return count, action, True


def _refusal(message: Message) -> str:
    return "community-post-openly" if message.sender_chat else "community-admin-only"


async def _admin_chat(message: Message, bot: Bot, container: Container) -> Chat | None:
    """Return the configured chat when the sender may restrict its members."""
    chat = await container.chat_service.get_by_telegram_id(message.chat.id)
    if not chat or not chat.is_configured or not chat.community_id:
        return None
    # A message sent as a chat hides who sent it, so their rights are unknown
    if message.sender_chat or not message.from_user:
        return None
    member = await bot.get_chat_member(message.chat.id, message.from_user.id)
    if isinstance(member, ChatMemberOwner) or (
        isinstance(member, ChatMemberAdministrator) and member.can_restrict_members
    ):
        return chat
    return None


async def _target(
    message: Message, args: str | None, container: Container
) -> tuple[int | None, str]:
    """Resolve the replied-to author, or a nickname or @username, plus the reason."""
    reply = message.reply_to_message
    if reply and not reply.forum_topic_created and reply.from_user:
        if reply.sender_chat:
            return None, ""
        return reply.from_user.id, (args or "").strip()
    name, _, reason = (args or "").strip().partition(" ")
    if not name:
        return None, ""
    user: User | None
    if name.startswith("@"):
        row = await container.mongo.db["user"].find_one(
            {"telegram_username": name[1:]}, {"telegram_id": 1}
        )
        return (row or {}).get("telegram_id"), reason.strip()
    user = await container.user_service.get_by_nickname(name.lower())
    return user.telegram_id if user else None, reason.strip()


@router.message(Command("warn", "unwarn", "warns", "resetwarns"))
async def warning_command(  # noqa: C901
    message: Message,
    command: CommandObject,
    bot: Bot,
    container: Container,
    i18n: I18nContext,
    db_user: User | None,
) -> None:
    """Handle /warn, /unwarn, /warns and /resetwarns for administrators."""
    chat = await _admin_chat(message, bot, container)
    if not chat:
        await message.reply(i18n.get(_refusal(message)))
        return
    telegram_id, reason = await _target(message, command.args, container)
    if telegram_id is None:
        await message.reply(i18n.get("warn-usage"))
        return
    warnings = container.mongo.db["community_warnings"]
    limit = chat.moderation.warn_limit
    actor_id = str(db_user.id) if db_user else None
    name = str(telegram_id)
    target = await container.user_service.get_by_telegram_id(telegram_id)
    if target:
        name = target.nickname

    if command.command == "warns":
        rows = [
            row
            async for row in warnings.find(_active(chat, telegram_id)).sort(
                "created_at", 1
            )
        ]
        lines = [i18n.get("warn-list", name=name, count=len(rows), limit=limit)]
        lines += [f"{n}. {row['reason'] or '-'}" for n, row in enumerate(rows, 1)]
        await message.reply("\n".join(lines))
        return

    if command.command in ("unwarn", "resetwarns"):
        removed = {
            "active": False,
            "removed_by": actor_id,
            "removed_at": datetime.now(UTC),
        }
        if command.command == "unwarn":
            done = await warnings.find_one_and_update(
                _active(chat, telegram_id),
                {"$set": removed},
                sort=[("created_at", -1)],
            )
        else:
            result = await warnings.update_many(
                _active(chat, telegram_id), {"$set": removed}
            )
            done = result.modified_count
        if done:
            await record(container, chat, command.command, telegram_id, actor_id, "")
        count = await warnings.count_documents(_active(chat, telegram_id))
        await message.reply(i18n.get("warn-count", name=name, count=count, limit=limit))
        return

    try:
        member = await bot.get_chat_member(chat.chat_id, telegram_id)
    except TelegramAPIError:
        await message.reply(i18n.get("warn-usage"))
        return
    if isinstance(member, (ChatMemberOwner, ChatMemberAdministrator)) or (
        telegram_id == bot.id
    ):
        await message.reply(i18n.get("warn-protected"))
        return
    await record(container, chat, "warn", telegram_id, actor_id, reason)
    count, action, applied = await add_warning(
        container,
        bot,
        chat,
        telegram_id,
        actor_id,
        message.from_user.id if message.from_user else None,
        reason,
    )
    if action is None:
        key = "warn-done"
    else:
        key = f"warn-{action}" if applied else "warn-action-failed"
    await message.reply(
        i18n.get(key, name=name, count=count, limit=limit, reason=reason or "-")
    )


@router.message(Command("warnlimit", "warnaction", "captcha"))
async def settings_command(  # noqa: C901
    message: Message,
    command: CommandObject,
    bot: Bot,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Change the chat's warning limit, warning action or join captcha."""
    chat = await _admin_chat(message, bot, container)
    if not chat:
        await message.reply(i18n.get(_refusal(message)))
        return
    args = (command.args or "").lower().split()
    update: dict[str, Any] = {}
    first = args[0] if args else ""
    if command.command == "warnlimit":
        if first.isdigit() and 1 <= int(first) <= 20:
            update["warn_limit"] = int(first)
    elif command.command == "warnaction":
        if first in ("mute", "kick", "ban"):
            update["warn_action"] = first
    elif first in ("on", "off"):
        update["captcha"] = first == "on"
        if len(args) > 1:
            if args[1].isdigit() and 30 <= int(args[1]) <= 600:
                update["captcha_timeout"] = int(args[1])
            else:
                update = {}
    if not update:
        await message.reply(i18n.get(f"usage-{command.command}"))
        return
    await container.mongo.db["chat"].update_one(
        {"chat_id": chat.chat_id},
        {"$set": {f"moderation.{key}": value for key, value in update.items()}},
    )
    await message.reply(i18n.get("community-setting-saved"))
