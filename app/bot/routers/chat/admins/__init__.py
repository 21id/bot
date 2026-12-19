from .router import router
from .handlers import (
    set_id_topic,
    base_create,
    list_settings,
    set_join_rules,
    set_join_description,
    set_join_link,
    set_title,
    set_chat_description,
    set_tribe,
    manual_mention,
    members_status,
)

from aiogram import Router


def register_filters() -> Router:
    """Importing all needed middlewares to add them into chat admins router."""
    from app.bot.filters.is_admin import IsAdmin

    # Applying filters to check if user is admin in a chat (group / supergroup)
    admin_in_community = IsAdmin(is_admin=True)

    router.message.filter(admin_in_community)
    router.callback_query.filter(admin_in_community)

    return router
