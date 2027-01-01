from app.bootstrap import Container
from app.domain.chat.chat import Chat
from app.domain.user.user import User

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError


async def welcome_dm(
    container: Container, bot: Bot, chat: Chat, user: User, telegram_id: int
) -> None:
    """Welcome a student once per join, in their own language.

    Approval and the membership update both report the same join.
    """
    if not await container.redis.set(
        f"rl:community-welcome-dm:{chat.chat_id}:{telegram_id}", 1, nx=True, ex=60
    ):
        return
    i18n = container.i18n_core.get_context(user.language or "en")
    text = i18n.get("chat-join-welcome", nickname=user.nickname, chat_title=chat.title)
    if chat.desc_on_join:
        text += i18n.get("chat-join-message", text=chat.desc_on_join)
    try:
        await bot.send_message(telegram_id, text=text)
    except TelegramAPIError:
        # User hasn't started the bot or blocked it.
        pass
