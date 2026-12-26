import html

from app.bootstrap import Container
from app.bot.routers.chat.admins.router import router
from app.bot.i18n.core import I18nContext

from aiogram.types import Message
from aiogram.filters import Command, CommandObject
from aiogram.enums import ParseMode

from app.bot.routers.chat.community.identity import render_id_post


@router.message(Command(commands=["manual_mention"]))
async def manual_mention(
    message: Message,
    command: CommandObject,
    container: Container,
    i18n: I18nContext,
) -> None:
    """Sending 'id message' in chat."""
    nickname = (command.args or "").strip().lstrip("@").lower()

    user = await container.user_service.get_by_nickname(nickname)

    # Invited-but-unregistered users are treated as non-existent
    if not user or user.is_invited:
        await message.reply(
            i18n.get("manual-mention-not-found", nickname=html.escape(nickname))
        )
        return

    if message.bot is None:
        return
    owner_i18n = container.i18n_core.get_context(user.language or "en")
    text, keyboard = await render_id_post(container, message.bot, user, owner_i18n)
    post = await message.answer(
        text=text, reply_markup=keyboard, parse_mode=ParseMode.HTML
    )
    chat = await container.chat_service.get_by_telegram_id(message.chat.id)
    if chat and chat.community_id:
        await container.communities.store_id_post(
            chat.community_id, user.id, message.chat.id, post.message_id
        )
