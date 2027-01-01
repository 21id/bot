from aiogram import Router

router = Router(name="chat")


def register_sub_routers() -> Router:
    """Importing all needed sub-routers to add them into users router."""
    from app.bot.routers.chat import admins, join

    from app.bot.routers.chat.community.router import router as community_router

    from app.bot.routers.chat.community.link_commands import router as link_router
    from app.bot.routers.chat.community.warnings import router as warning_router

    routers = [
        community_router,
        warning_router,
        link_router,
        admins.register_filters(),
        join.router,
    ]

    router.include_routers(*routers)

    return register_filters()


def register_filters() -> Router:
    """Importing all needed middlewares to add them into users router."""
    from app.bot.routers.chat.community.moderation import CommunityModerationMiddleware

    from aiogram import F

    is_chat = F.chat.type.in_({"group", "supergroup"})

    router.message.filter(is_chat)
    router.message.outer_middleware(CommunityModerationMiddleware())
    router.callback_query.filter(is_chat)
    router.chat_member.filter(is_chat)
    router.my_chat_member.filter(is_chat)

    return router
