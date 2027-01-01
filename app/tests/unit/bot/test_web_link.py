from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.user.web_account.handlers.link import link_telegram

from aiogram.filters import CommandObject


async def test_linking_names_the_profile_in_its_language(i18n, i18n_core):
    container = MagicMock(i18n_core=i18n_core)
    container.web_accounts.redeem_link = AsyncMock(return_value=True)
    container.user_service.get_by_telegram_id = AsyncMock(
        return_value=MagicMock(nickname="student", language="ru", id="1")
    )
    container.user_service.update_telegram_username = AsyncMock()
    container.communities.request_id_refresh = AsyncMock()
    message = AsyncMock()
    state = AsyncMock()
    state.get_value.return_value = None

    await link_telegram(
        message,
        CommandObject(args="link_token"),
        container,
        state,
        AsyncMock(),
        i18n,
    )

    assert message.reply.await_args.args[0] == i18n_core.get_context("ru").get(
        "web-link-confirmed", nickname="student"
    )
