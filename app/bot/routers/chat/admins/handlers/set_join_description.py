from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.chat.admins.router import router

from aiogram.types import Message
from aiogram.filters import Command, CommandObject


@router.message(Command(commands=["disable_join_desc"]))
async def disable_description(
    message: Message, container: Container, i18n: I18nContext
) -> None:
    """Setting description to None, if admin chose to disable it."""
    # Setting description on join to None
    await container.chat_service.set_join_desc(message.chat.id)

    text = i18n.get("chat-admin-description-removed")
    await message.reply(text)


@router.message(Command(commands=["set_join_desc"]))
async def set_description(
    message: Message,
    command: CommandObject,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Setting description to command argument."""
    description: str = command.args

    # Setting description on join to None
    await container.chat_service.set_join_desc(message.chat.id, description)

    text = i18n.get("chat-admin-description-set", text=description)
    await message.reply(text)
