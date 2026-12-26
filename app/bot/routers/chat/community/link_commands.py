"""Owner commands for filtered private links."""

from datetime import UTC, datetime, timedelta
from typing import Any

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.chat.community.join_links import (
    create_link,
    link_state,
    private_url,
    require_link_permissions,
)
from app.domain.chat.chat import Chat
from app.domain.user.user import User

from aiogram import Bot, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject
from aiogram.types import Message
from bson import ObjectId

router = Router(name="community_link_commands")
RULE_KEYS = {
    "campus": "campuses",
    "wave": "waves",
    "nick": "nicknames",
    "type": "education",
}
NUMBERS = {"days": 365, "uses": 100000}


def parse_link(args: str) -> dict[str, Any] | None:  # noqa: C901
    """Read `label campus=A,B wave=... nick=... type=core days=7 uses=30`."""
    label: list[str] = []
    rules: dict[str, list[str]] = {key: [] for key in RULE_KEYS.values()}
    numbers: dict[str, int] = {}
    for token in args.split():
        key, eq, value = token.partition("=")
        if not eq:
            label.append(token)
        elif key in RULE_KEYS and value:
            values = [v for v in value.split(",") if v]
            if key == "nick":
                values = [v.lower().lstrip("@") for v in values if v.lstrip("@")]
            elif key == "type" and not set(values) <= {"core", "intensive"}:
                return None
            elif key == "campus":
                values = [v.upper() for v in values]
            # An emptied filter would admit everyone
            if not values:
                return None
            rules[RULE_KEYS[key]] = values
        elif key in NUMBERS and value.isdigit() and 1 <= int(value) <= NUMBERS[key]:
            numbers[key] = int(value)
        else:
            return None
    name = " ".join(label)
    if not 0 < len(name) <= 32:
        return None
    return {"label": name, "rules": rules, **numbers}


async def _owner_chat(
    message: Message,
    bot: Bot,
    container: Container,
    i18n: I18nContext,
    actor: User | None,
) -> Chat | None:
    chat = await container.chat_service.get_by_telegram_id(message.chat.id)
    try:
        if not chat or not chat.is_configured or not chat.community_id:
            raise ValueError("community_unavailable")
        if message.sender_chat:
            raise ValueError("owner_required")
        await require_link_permissions(bot, chat, actor)
    except ValueError, TelegramAPIError:
        await message.reply(i18n.get("link-owner-only"))
        return None
    return chat


@router.message(Command("newlink"))
async def new_link(
    message: Message,
    command: CommandObject,
    bot: Bot,
    container: Container,
    i18n: I18nContext,
    db_user: User | None,
) -> None:
    """Create a filtered link and answer with its private address."""
    chat = await _owner_chat(message, bot, container, i18n, db_user)
    if not chat or not db_user:
        return
    parsed = parse_link(command.args or "")
    if not parsed:
        await message.reply(i18n.get("usage-newlink"))
        return
    now = datetime.now(UTC)
    days = parsed.get("days")
    job = {
        "_id": ObjectId(),
        "community_id": chat.community_id,
        "actor_id": ObjectId(str(db_user.id)),
        "label": parsed["label"],
        "rules": parsed["rules"],
        "expires_at": now + timedelta(days=days) if days else None,
        "max_uses": parsed.get("uses"),
        "status": "processing",
        "started_at": now,
        "created_at": now,
    }
    await container.mongo.db["web_community_join_link_jobs"].insert_one(job)
    try:
        code = await create_link(container, bot, job)
    except ValueError, TelegramAPIError:
        await container.mongo.db["web_community_join_link_jobs"].update_one(
            {"_id": job["_id"]},
            {"$set": {"status": "failed", "error": "creation_rejected"}},
        )
        await message.reply(i18n.get("link-failed"))
        return
    await message.reply(
        i18n.get("link-created", url=private_url(code), label=parsed["label"])
    )


@router.message(Command("links"))
async def list_links(
    message: Message,
    bot: Bot,
    container: Container,
    i18n: I18nContext,
    db_user: User | None,
) -> None:
    """List this community's working links."""
    chat = await _owner_chat(message, bot, container, i18n, db_user)
    if not chat:
        return
    lines = []
    async for row in container.mongo.db["web_community_join_links"].find(
        {"community_id": chat.community_id, "enabled": True}
    ):
        if link_state(row) or not row.get("code"):
            continue
        used = len(row.get("used_by", []))
        limit = row.get("max_uses") or "∞"
        lines.append(f"{row['label']} · {private_url(row['code'])} · {used}/{limit}")
        if len(lines) == 30:
            break
    await message.reply("\n".join(lines) or i18n.get("links-empty"))


@router.message(Command("revokelink"))
async def revoke_link(
    message: Message,
    command: CommandObject,
    bot: Bot,
    container: Container,
    i18n: I18nContext,
    db_user: User | None,
) -> None:
    """Disable a link by its code or private address."""
    chat = await _owner_chat(message, bot, container, i18n, db_user)
    if not chat:
        return
    code = (command.args or "").strip().rstrip("/").rsplit("/", 1)[-1]
    result = await container.mongo.db["web_community_join_links"].update_one(
        {"community_id": chat.community_id, "code": code}, {"$set": {"enabled": False}}
    )
    await message.reply(
        i18n.get("link-revoked" if result.matched_count else "usage-revokelink")
    )
