from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.domain.user.user import User

from aiogram import Bot, F, Router
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.types import ChatMemberAdministrator, ChatMemberOwner, Message

router = Router(name="community")


@router.message(
    CommandStart(deep_link=True, magic=F.args.regexp(r"^c_[A-Za-z0-9_-]{32}$"))
)
async def attach_group(
    message: Message,
    command: CommandObject,
    bot: Bot,
    container: Container,
    i18n: I18nContext,
    db_user: User | None,
) -> None:
    """Attach a group only from its current verified Telegram owner."""
    if (
        not message.from_user
        or not command.args
        or not db_user
        or not db_user.is_verified
    ):
        return

    try:
        member = await bot.get_chat_member(message.chat.id, message.from_user.id)
    except TelegramAPIError:
        await message.answer(i18n.get("community-attach-failed"))
        return
    if member.status != ChatMemberStatus.CREATOR or message.sender_chat is not None:
        await message.answer(i18n.get("community-attach-failed"))
        return

    # The payload is already visible in the group. Bind it to the owner before
    # editing Telegram state or including anything in a response.
    attached = await container.communities.attach(
        command.args, db_user.id, message.chat.id, message.chat.title or ""
    )
    if attached:
        await sync_telegram_managers(container, bot, message.chat.id)
    await message.answer(
        i18n.get("community-attached" if attached else "community-attach-failed")
    )


@router.message(Command("community_announcements"))
async def announcement_consent(
    message: Message,
    command: CommandObject,
    container: Container,
    i18n: I18nContext,
    db_user: User | None,
) -> None:
    """Allow a student to choose whether announcements follow them after leaving."""
    chat = await container.chat_service.get_by_telegram_id(message.chat.id)
    if not db_user or not db_user.is_verified or not chat or not chat.community_id:
        return
    if command.args not in ("on", "off"):
        await message.reply(i18n.get("community-announcements-usage"))
        return
    opted_in = command.args == "on"
    if await container.communities.set_announcement_consent(
        chat.community_id, db_user.id, opted_in
    ):
        await message.reply(
            i18n.get(
                "community-announcements-on"
                if opted_in
                else "community-announcements-off"
            )
        )


def moderation_permission(
    member: ChatMemberOwner | ChatMemberAdministrator, action: str
) -> bool:
    """Apply Telegram's role permissions when authorizing automatic managers."""
    if isinstance(member, ChatMemberOwner):
        return True
    if action in {"promote", "demote"}:
        return member.can_promote_members is True
    if action in {"warn", "ban", "unban", "mute", "unmute"}:
        return member.can_restrict_members
    return (
        member.can_restrict_members
        or member.can_delete_messages
        or member.can_promote_members
    )


async def sync_telegram_managers(  # noqa: C901
    container: Container, bot: Bot, chat_id: int
) -> None:
    """Map eligible live Telegram administrators to verified student identities."""
    try:
        administrators = await bot.get_chat_administrators(chat_id)
    except TelegramAPIError:
        return
    student_ids = []
    restrict_ids = []
    owner_id = None
    for member in administrators:
        if (
            member.user.is_bot
            or not isinstance(member, (ChatMemberOwner, ChatMemberAdministrator))
            or not moderation_permission(member, "manage")
        ):
            continue
        user = await container.user_service.get_by_telegram_id(member.user.id)
        if user and user.is_verified:
            student_ids.append(str(user.id))
            if moderation_permission(member, "warn"):
                restrict_ids.append(str(user.id))
            if isinstance(member, ChatMemberOwner):
                owner_id = str(user.id)
    await container.communities.sync_managers(chat_id, student_ids, restrict_ids)
    if administrators:
        await container.communities.sync_owner(chat_id, owner_id)
