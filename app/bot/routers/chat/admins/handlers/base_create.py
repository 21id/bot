from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.chat.admins.router import router

from aiogram.types import Message
from aiogram.filters import Command


@router.message(Command(commands=["base_create"]))
async def base_create(
    message: Message, container: Container, i18n: I18nContext
) -> None:
    """Creating chat object in database."""
    chat = await container.chat_service.get_by_telegram_id(message.chat.id)

    if not chat or not chat.is_configured:
        await container.chat_service.register(message.chat.id, message.chat.title)

        text = i18n.get("chat-admin-created")
    else:
        text = i18n.get("chat-admin-exists")

    await message.reply(text)
