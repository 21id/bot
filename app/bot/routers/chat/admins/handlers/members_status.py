import html

import sentry_sdk

from app.bootstrap import Container
from app.bot.routers.chat.admins.router import router
from app.domain.chat.member import ChatMember

from aiogram import Bot
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message
from aiogram.filters import Command

MAX_MESSAGE_LEN = 3900


def _format_member(member: ChatMember, nickname: str | None = None) -> str:
    """Render a tracked member as an HTML link with optional nickname."""
    name = member.full_name or member.username or str(member.user_id)
    label = f'<a href="tg://user?id={member.user_id}">{html.escape(name)}</a>'
    if member.username:
        label += f" (@{html.escape(member.username)})"
    if nickname:
        label += f" — {html.escape(nickname)}"
    return label


async def _send_chunks(message: Message, text: str) -> None:
    """Send a long HTML report split by lines."""
    chunk = ""
    for line in text.splitlines(keepends=True):
        if len(chunk) + len(line) > MAX_MESSAGE_LEN:
            await message.answer(chunk, parse_mode=ParseMode.HTML)
            chunk = ""
        chunk += line
    if chunk:
        await message.answer(chunk, parse_mode=ParseMode.HTML)


@router.message(Command(commands=["members_status", "members"]))
async def members_status(  # noqa: C901
    message: Message, container: Container, bot: Bot
) -> None:
    """Listing chat members and whether they are registered in 21ID."""
    chat = await container.chat_service.get_by_telegram_id(message.chat.id)
    if not chat:
        await message.reply("Chat isn't created! Use /base_create first.")
        return

    members: dict[int, ChatMember] = {
        member.user_id: member
        for member in await container.chat_service.get_members(message.chat.id)
    }

    # Admins are always visible via Bot API, even if their join wasn't tracked
    try:
        admins = await bot.get_chat_administrators(message.chat.id)
    except TelegramAPIError as e:
        sentry_sdk.capture_exception(e)
        admins = []
    for admin in admins:
        if admin.user.is_bot:
            continue
        members.setdefault(
            admin.user.id,
            ChatMember(
                chat_id=message.chat.id,
                user_id=admin.user.id,
                username=admin.user.username,
                full_name=admin.user.full_name,
            ),
        )

    title = html.escape(chat.title or message.chat.title or "")
    text = f"👥 Members status for <b>{title}</b>\n\n"

    if not members:
        text += (
            "ℹ️ No members tracked yet. The bot only sees members who joined "
            "or changed status after it was added to the group."
        )
        await _send_chunks(message, text)
        return

    registered: list[str] = []
    unregistered: list[str] = []
    for member in sorted(
        members.values(),
        key=lambda m: (m.full_name or m.username or str(m.user_id)).lower(),
    ):
        user = await container.user_service.get_by_telegram_id(member.user_id)
        if user and user.is_verified:
            registered.append(_format_member(member, user.nickname))
        else:
            unregistered.append(_format_member(member))

    text += f"✅ Registered in 21ID ({len(registered)}):\n"
    text += "\n".join(registered) if registered else "— none"
    text += f"\n\n❌ Not registered ({len(unregistered)}):\n"
    text += "\n".join(unregistered) if unregistered else "— none"
    text += (
        "\n\nℹ️ Members are tracked from joins and membership changes "
        "after the bot was added to the group."
    )

    await _send_chunks(message, text)
