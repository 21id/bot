from aiogram import Router

router = Router()


def register_sub_routers() -> Router:
    """Importing all needed sub-routers to add them into users router."""
    from app.bot.routers.user import (
        registration,
        approve_join,
        auth_approve,
        search,
        invite,
        menu,
        migration,
        language,
        mass_invite,
        web_account,
        web_signin,
        report,
        terminal_scan,
        room_qr,
        feedback,
        moderation,
    )
    from app.bot.routers.user.community_join.router import router as community_join

    routers = [
        community_join,
        web_account.router,
        web_signin.router,
        report.router,
        terminal_scan.router,
        room_qr.router,
        feedback.router,
        moderation.router,
        # Temporary: before registration, so mi_ deeplinks and states win
        mass_invite.register_filters(),
        approve_join.router,
        auth_approve.router,
        registration.router.register_filters(),
        menu.router.register_filters(),
        migration.router.register_filters(),
        language.register_filters(),
        search.router,
        invite.router,
    ]

    router.include_routers(*routers)

    return router


def register_filters() -> Router:
    """Importing all needed middlewares to add them into users router."""
    pass
