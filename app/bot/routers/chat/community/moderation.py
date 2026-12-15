from typing import Any, Awaitable, Callable

import sentry_sdk

from app.bootstrap import Container

from aiogram import BaseMiddleware, Bot
from aiogram.enums import ChatMemberStatus, ChatType, ContentType
from aiogram.exceptions import TelegramAPIError
from aiogram.types import Message, TelegramObject

SERVICE_MESSAGES = {
    ContentType.NEW_CHAT_MEMBERS,
    ContentType.LEFT_CHAT_MEMBER,
    ContentType.NEW_CHAT_TITLE,
    ContentType.NEW_CHAT_PHOTO,
    ContentType.DELETE_CHAT_PHOTO,
    ContentType.PINNED_MESSAGE,
}


class CommunityModerationMiddleware(BaseMiddleware):
    """Apply enabled protections before other group message handlers."""

    async def __call__(  # noqa: C901
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:  # noqa: ANN401
        """Remove selected service notices or excess messages from a non-admin."""
        if not isinstance(event, Message) or event.chat.type not in (
            ChatType.GROUP,
            ChatType.SUPERGROUP,
        ):
            return await handler(event, data)
        container: Container = data["container"]
        bot: Bot = data["bot"]
        chat_id = event.chat.id
        chat = await container.chat_service.get_by_telegram_id(chat_id)
        if not chat or not chat.is_configured:
            return await handler(event, data)
        settings = chat.moderation
        try:
            if event.content_type in SERVICE_MESSAGES:
                if settings.delete_service_messages:
                    await bot.delete_message(chat_id, event.message_id)
                return await handler(event, data)
            if (
                settings.anti_spam
                and event.from_user
                and not event.from_user.is_bot
                and not event.sender_chat
            ):
                rate_key = f"rl:community-flood:{chat_id}:{event.from_user.id}"
                async with container.redis.pipeline() as pipeline:
                    pipeline.incr(rate_key)
                    pipeline.expire(rate_key, 8, nx=True)
                    count, _ = await pipeline.execute()
                if count > 6:
                    member = await bot.get_chat_member(chat_id, event.from_user.id)
                    if member.status not in (
                        ChatMemberStatus.CREATOR,
                        ChatMemberStatus.ADMINISTRATOR,
                    ):
                        await bot.delete_message(chat_id, event.message_id)
                        return None
        except TelegramAPIError:
            sentry_sdk.add_breadcrumb(
                message="community message moderation failed", level="warning"
            )
        return await handler(event, data)
