from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.chat.community.identity import render_id_post

import pytest


def _setup(shared: bool, private_forwards: bool = False):
    container = MagicMock()
    container.notification_service.sharing = AsyncMock(
        return_value={"telegram": shared}
    )
    bot = AsyncMock()
    bot.me.return_value = SimpleNamespace(username="id_21_bot")
    bot.get_chat.return_value = SimpleNamespace(has_private_forwards=private_forwards)
    user = SimpleNamespace(
        id="1",
        nickname="ollivanb",
        telegram_id=42,
        wave_name="26_12_SKD",
        campus=SimpleNamespace(short_name="21 Samarkand"),
    )
    i18n = SimpleNamespace(get=lambda key, **_: key)
    return container, bot, user, i18n


@pytest.mark.parametrize(
    ("shared", "private_forwards", "linked", "telegram_button"),
    [
        (True, False, True, True),
        (True, True, True, False),
        (False, False, False, False),
    ],
)
async def test_id_post_links(
    shared: bool, private_forwards: bool, linked: bool, telegram_button: bool
) -> None:
    text, keyboard = await render_id_post(*_setup(shared, private_forwards))

    urls = [button.url for row in keyboard.inline_keyboard for button in row]
    assert ("tg://user?id=42" in text) is linked
    assert ("tg://user?id=42" in urls) is telegram_button
    assert urls[-1] == "https://t.me/id_21_bot?start=student_ollivanb"
