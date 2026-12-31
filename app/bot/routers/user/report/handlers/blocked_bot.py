from app.bootstrap import Container
from app.bot.routers.user.report.router import router

from aiogram import F
from aiogram.enums import ChatMemberStatus
from aiogram.types import ChatMemberUpdated


@router.my_chat_member(F.chat.type == "private")
async def bot_membership(event: ChatMemberUpdated, container: Container) -> None:
    """Remember when a student blocks or unblocks the bot."""
    await container.notification_service.set_bot_blocked(
        event.chat.id, event.new_chat_member.status == ChatMemberStatus.KICKED
    )
