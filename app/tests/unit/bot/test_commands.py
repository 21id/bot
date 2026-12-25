from unittest.mock import AsyncMock

from app.bot.commands import set_commands


async def test_group_admins_can_discover_the_expelled_filter(i18n_core):
    bot = AsyncMock()

    await set_commands(bot, i18n_core, 1)

    names = {
        command.command
        for call in bot.set_my_commands.await_args_list
        if call.kwargs["scope"].type == "all_chat_administrators"
        for command in call.args[0]
    }
    assert "block_expelled" in names
