import asyncio
from pathlib import Path

from app.bootstrap import Container
from app.infrastructure.auth_channel.consumer import AuthRequestConsumer
from app.bot.middlewares.error_handler import ErrorMiddleware
from app.bot.routers import register_handlers
from app.bot.routers.chat.community import worker as community_worker
from app.bot.routers.user.web_account import worker as web_account_worker
from app.bot.i18n.core import I18nCore
from app.bot.i18n.middleware import I18nMiddleware

from aiogram import Dispatcher, Bot
from aiogram.fsm.storage.redis import RedisStorage


async def main(botapi_token: str, container: Container) -> None:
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
    bot = Bot(token=botapi_token)

    register_handlers(dispatcher)

    consumer = AuthRequestConsumer(container=container, bot=bot)
    consumer_task = asyncio.create_task(consumer.run())
    web_account_task = asyncio.create_task(web_account_worker.run(container, bot))
    community_task = asyncio.create_task(community_worker.run(container, bot))

    try:
        print("Started polling")
        await dispatcher.start_polling(bot, container=container)
    finally:
        consumer_task.cancel()
        web_account_task.cancel()
        community_task.cancel()
        await asyncio.gather(
            consumer_task, web_account_task, community_task, return_exceptions=True
        )
        await bot.session.close()
        await container.s21api_client.close()
        await container.mail_client.close()
        container.mongo.client.close()
        await container.redis.aclose()
        print("Stopped polling")
