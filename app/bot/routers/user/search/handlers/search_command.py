from app.bootstrap import Container
from app.bot.routers.user.search.router import router
from app.bot.filters.user_verified import UserVerified
from app.bot.routers.user.search.card import student_card
from app.bot.i18n.core import I18nContext
from app.domain.user.user import User

from aiogram import Bot
from aiogram.types import Message
from aiogram.filters import Command, CommandObject
from aiogram.enums import ChatType


async def _resolve(
    message: Message, args: str, container: Container
) -> tuple[User | None, bool]:
    """Find a student; also tell whether a Telegram account was the key."""
    users = container.user_service
    if args.startswith("@"):
        user_id = await container.notification_service.find_by_username(args[1:])
        return (await users.get_by_id(user_id) if user_id else None), True
    if args.isdecimal():
        return await users.get_by_telegram_id(int(args)), True
    if args:
        return await users.get_by_nickname(args.lower()), False
    reply = message.reply_to_message
    if reply and reply.from_user:
        return await users.get_by_telegram_id(reply.from_user.id), True
    return None, True


@router.message(Command(commands=["find", "search"]), UserVerified(verified=True))
async def search(
    message: Message,
    command: CommandObject,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
    db_user: User,
) -> None:
    """Find one student and offer what can be done about them."""
    args = (command.args or "").strip()
    if not args and not message.reply_to_message:
        await message.reply(i18n.get("search-usage"))
        return

    user, by_telegram = await _resolve(message, args, container)
    viewer_id = str(db_user.id)
    visibility = (
        await container.notification_service.visibility(viewer_id, user)
        if user
        else None
    )
    # A hidden Telegram account must not lead back to the student
    if (
        not user
        or not visibility
        or not visibility.searchable
        or (by_telegram and not visibility.telegram_linkable)
    ):
        await message.reply(i18n.get("search-not-found"))
        return

    text, keyboard = await student_card(
        container,
        bot,
        user,
        i18n,
        viewer_id=viewer_id,
        private=message.chat.type == ChatType.PRIVATE,
    )
    await message.answer(text=text, reply_markup=keyboard)


@router.message(Command(commands=["find", "search"]))
async def search_unverified(message: Message, i18n: I18nContext) -> None:
    """Search is never anonymous."""
    await message.reply(i18n.get("notify-not-registered"))
