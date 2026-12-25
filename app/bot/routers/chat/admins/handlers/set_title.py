from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.chat.admins.router import router

from aiogram.types import Message
from aiogram.filters import Command, CommandObject


@router.message(Command(commands=["set_title"]))
async def set_title(
    message: Message,
    command: CommandObject,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Setting title to command argument."""
    title: str = command.args

    # Setting title on join
    await container.chat_service.set_title(message.chat.id, title)

    text = i18n.get("chat-admin-title-set", title=title)
    await message.reply(text)
