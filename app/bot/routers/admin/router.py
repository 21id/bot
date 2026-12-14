from app.bootstrap import Container

from aiogram import Router
from aiogram.enums import ChatType
from aiogram.types import CallbackQuery, Message

router = Router(name="admin")


def is_private_admin(event: Message | CallbackQuery, container: Container) -> bool:
    """Authorize the configured administrator in a direct chat with the bot."""
    message = event if isinstance(event, Message) else event.message
    user = event.from_user
    return (
        isinstance(message, Message)
        and message.chat.type == ChatType.PRIVATE
        and user is not None
        and user.id == container.admin_id == message.chat.id
    )


def register_filters() -> Router:
    """Protect all private administration messages and callbacks."""
    router.message.filter(is_private_admin)
    router.callback_query.filter(is_private_admin)
    return router
