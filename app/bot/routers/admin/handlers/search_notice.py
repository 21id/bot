from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.admin.router import router
from app.bot.workers import search_notice

from aiogram.filters import Command, CommandObject
from aiogram.types import Message


@router.message(Command("search_notice"))
async def search_notice_command(
    message: Message, command: CommandObject, container: Container, i18n: I18nContext
) -> None:
    """Start, stop or inspect the student search notice campaign."""
    action = (command.args or "").strip()
    if action == "start":
        await search_notice.start(container, container.admin_id)
        text = i18n.get("search-notice-started")
    elif action == "stop":
        await search_notice.stop(container)
        text = i18n.get("search-notice-stopped")
    elif action == "status":
        progress = await search_notice.progress(container)
        text = i18n.get("search-notice-status", **progress)
    else:
        text = i18n.get("search-notice-usage")
    await message.answer(text)
