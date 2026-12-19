from app.bootstrap import Container
from app.bot.routers.chat.admins.router import router

from aiogram.types import Message
from aiogram.filters import Command, CommandObject


@router.message(Command(commands=["disable_tribe"]))
async def disable_tribe(message: Message, container: Container) -> None:
    """Removing tribe restriction from chat."""
    await container.chat_service.set_tribe(message.chat.id)

    text = "Successfully removed tribe restriction!"
    await message.reply(text)


@router.message(Command(commands=["set_tribe"]))
async def set_tribe(
    message: Message, command: CommandObject, container: Container
) -> None:
    """Setting tribe (coalition) name, which is allowed to join the chat."""
    tribe: str | None = command.args
    if not tribe:
        text = (
            "Invalid tribe!\nUse a coalition name\n\n"
            "For example: /set_tribe Capybaras"
        )
        await message.reply(text)
        return

    tribe = tribe.strip()

    await container.chat_service.set_tribe(message.chat.id, tribe)

    text = (
        f"Successfully set tribe to {tribe}!\n" "Join requests are checked against it."
    )
    await message.reply(text)
