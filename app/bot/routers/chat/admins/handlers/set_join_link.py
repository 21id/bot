from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.chat.admins.router import router

from aiogram.types import Message
from aiogram.filters import Command, CommandObject


@router.message(Command(commands=["set_join_link"]))
async def set_join_link(
    message: Message,
    command: CommandObject,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Setting join link in chat settings."""
    join_link: str = command.args

    # Returning if no join link has been provided
    if not join_link:
        text = i18n.get("chat-admin-join-link-usage")
        await message.reply(text)

        return

    await container.chat_service.set_join_link(message.chat.id, join_link)

    text = i18n.get("chat-admin-join-link-set", link=join_link)
    await message.reply(text)
