import asyncio
from pathlib import Path

from app.bootstrap import Container
from app.infrastructure.auth_channel.consumer import AuthRequestConsumer
from app.bot.middlewares.deletion_lock import lock_deleting_accounts
from app.bot.middlewares.error_handler import ErrorMiddleware
from app.bot.routers import register_handlers
from app.bot.commands import set_commands
from app.bot.workers import account_deletion as account_deletion_worker
from app.bot.workers import invitations as invitations_worker
from app.bot.workers import moderation as moderation_worker
from app.bot.routers.chat.community import worker as community_worker
from app.bot.routers.user.web_account import worker as web_account_worker
from app.bot.i18n.core import I18nCore
from app.bot.i18n.middleware import I18nMiddleware

from aiogram import Dispatcher, Bot
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.webhook.aiohttp_server import setup_application
from aiohttp import web

from app.bot.webhook import RotatingSecretHandler


async def main(
    botapi_token: str,
    container: Container,
    webhook_url: str,
    webhook_path: str,
    webhook_secret: str,
    webhook_secret_previous: str | None = None,
    listen_host: str = "0.0.0.0",
    listen_port: int = 8080,
) -> None:
    """Running Telegram bot via Bot API with Aiogram."""
    if botapi_token is None:
        raise Exception("BotAPI token is required")

    locales_dir = str(Path(__file__).parent / "locales")
    i18n_core = I18nCore(locales_dir=locales_dir)
    i18n_core.load()
    container.i18n_core = i18n_core

    storage = RedisStorage(redis=container.redis, state_ttl=86400, data_ttl=86400)

    dispatcher = Dispatcher(
        storage=storage, events_isolation=storage.create_isolation()
    )
    dispatcher.update.middleware(ErrorMiddleware(admin_id=container.admin_id))
    dispatcher.update.middleware(I18nMiddleware(i18n_core))
    dispatcher.update.middleware(lock_deleting_accounts)
    bot = Bot(token=botapi_token)

    register_handlers(dispatcher)

    consumer = AuthRequestConsumer(container=container, bot=bot)
    consumer_task = asyncio.create_task(consumer.run())
    web_account_task = asyncio.create_task(web_account_worker.run(container, bot))
    community_task = asyncio.create_task(community_worker.run(container, bot))
    deletion_task = asyncio.create_task(account_deletion_worker.run(container, bot))

    invitation_task = asyncio.create_task(invitations_worker.run(container))
    moderation_task = asyncio.create_task(moderation_worker.run(container, bot))

    runner: web.AppRunner | None = None
    try:
        app = web.Application()
        app.router.add_get("/healthz", lambda _: web.Response(text="ok"))
        RotatingSecretHandler(
            dispatcher=dispatcher,
            bot=bot,
            secret=webhook_secret,
            previous_secret=webhook_secret_previous,
            container=container,
        ).register(app, path=webhook_path)
        setup_application(app, dispatcher, bot=bot, container=container)

        runner = web.AppRunner(app)
        await runner.setup()
        await web.TCPSite(runner, listen_host, listen_port).start()

        await set_commands(bot, i18n_core, container.admin_id)
        # Registered on every startup so token/secret/URL rotation applies.
        await bot.set_webhook(
            url=webhook_url,
            secret_token=webhook_secret,
            allowed_updates=dispatcher.resolve_used_update_types(),
            drop_pending_updates=False,
        )
        print("Started webhook")
        await asyncio.Event().wait()
    finally:
        if runner is not None:
            await runner.cleanup()
        consumer_task.cancel()
        web_account_task.cancel()
        community_task.cancel()
        deletion_task.cancel()
        invitation_task.cancel()
        moderation_task.cancel()
        await asyncio.gather(
            consumer_task,
            web_account_task,
            community_task,
            deletion_task,
            invitation_task,
            moderation_task,
            return_exceptions=True,
        )
        await bot.session.close()
        await container.s21api_client.close()
        await container.mail_client.close()
        container.mongo.client.close()
        await container.redis.aclose()
        print("Stopped webhook")
