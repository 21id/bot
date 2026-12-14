from app.bootstrap import Container

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.types import CallbackQuery, Message

router = Router(name="mass_invite")


def is_owner(event: Message | CallbackQuery, container: Container) -> bool:
    """Filter passing only the bot owner (ADMIN_ID)."""
    return event.from_user is not None and event.from_user.id == container.admin_id


def register_filters() -> Router:
    """Import handlers to register them and return router."""
    from .handlers import create, redeem  # noqa: F401

    router.message.filter(F.chat.type == ChatType.PRIVATE)
    return router
