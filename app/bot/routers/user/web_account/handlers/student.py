from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.search.card import student_card
from app.bot.routers.user.web_account.router import router

from aiogram import Bot, F
from aiogram.enums import ChatType
from aiogram.filters import CommandObject, CommandStart
from aiogram.types import Message


@router.message(
    CommandStart(deep_link=True, magic=F.args.startswith("student_")),
    F.chat.type == ChatType.PRIVATE,
)
async def open_student(
    message: Message,
    command: CommandObject,
    container: Container,
    bot: Bot,
    i18n: I18nContext,
) -> None:
    """Show the card behind a group's "Open student profile" button."""
    users = container.user_service
    if message.from_user is None:
        return
    viewer = await users.get_by_telegram_id(message.from_user.id)
    if not viewer or not viewer.is_verified:
        await message.answer(i18n.get("notify-not-registered"))
        return
    nickname = (command.args or "").removeprefix("student_").lower()
    student = await users.get_by_nickname(nickname)
    visibility = (
        await container.notification_service.visibility(str(viewer.id), student)
        if student
        else None
    )
    if not student or not visibility or not visibility.searchable:
        await message.answer(i18n.get("search-not-found"))
        return
    text, keyboard = await student_card(
        container, bot, student, i18n, viewer_id=str(viewer.id), private=True
    )
    await message.answer(text=text, reply_markup=keyboard)
