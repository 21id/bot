import re

from app.bootstrap import Container
from app.bot.routers.default.router import router

from aiogram import F
from aiogram.types import Message
from aiogram.filters import Command, CommandObject


@router.message(Command(commands=["set_pincode"]), F.chat.type == "private")
async def set_pincode(
    message: Message, command: CommandObject, container: Container
) -> None:
    """Setting an account migration pincode for a user (bot admin only)."""
    if message.from_user.id != container.admin_id:
        return

    args = (command.args or "").split()
    if len(args) != 2 or not re.fullmatch(r"\d{4,8}", args[1]):
        text = "Usage: /set_pincode <nickname> <4-8 digits>"
        await message.reply(text)
        return

    nickname, pincode = args[0].lower(), args[1]
    user = await container.user_service.get_by_nickname(nickname)

    if not user:
        await message.reply(f"User {nickname} not found!")
        return

    await container.user_service.set_pincode(str(user.id), pincode)
    await message.reply(f"Pincode set for {nickname}!")
