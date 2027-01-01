from aiogram import Dispatcher


def register_handlers(dispatcher: Dispatcher) -> None:
    """Importing all needed sub-routers to add them into dispatcher."""
    from app.bot.routers import admin, user
    from app.bot.routers.chat.router import (
        register_sub_routers as register_chat_routers,
    )
    from app.bot.routers.default.router import router as default_router

    routers = [
        admin.register_filters(),
        default_router,
        register_chat_routers(),
        user.register_sub_routers(),
    ]

    dispatcher.include_routers(*routers)
