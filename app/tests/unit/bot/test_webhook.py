import pytest
from aiogram import Dispatcher
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from app.bot.webhook import RotatingSecretHandler, validate_secret

CUR = "c" * 40
OLD = "o" * 40
HDR = "X-Telegram-Bot-Api-Secret-Token"


async def test_rotating_handler_accepts_current_and_previous_only() -> None:
    from aiogram import Bot

    bot = Bot(token="1:" + "A" * 35)
    h = RotatingSecretHandler(
        dispatcher=Dispatcher(), bot=bot, secret=CUR, previous_secret=OLD
    )
    assert h.verify_secret(CUR, bot)
    assert h.verify_secret(OLD, bot)
    assert not h.verify_secret("x" * 40, bot)
    h2 = RotatingSecretHandler(dispatcher=Dispatcher(), bot=bot, secret=CUR)
    assert not h2.verify_secret(OLD, bot)
    await bot.session.close()


@pytest.mark.parametrize("bad", [None, "", "short", "a b" * 20, "é" * 40])
def test_validate_secret_rejects_weak(bad: str | None) -> None:
    with pytest.raises(ValueError):
        validate_secret(bad, "X")


async def test_endpoint_rejects_missing_or_wrong_secret() -> None:
    from aiogram import Bot

    bot = Bot(token="1:" + "A" * 35)
    app = web.Application()
    RotatingSecretHandler(dispatcher=Dispatcher(), bot=bot, secret=CUR).register(
        app, path="/telegram/webhook"
    )
    async with TestClient(TestServer(app)) as c:
        r = await c.post("/telegram/webhook", json={"update_id": 1})
        assert r.status == 401
        r = await c.post("/telegram/webhook", json={"update_id": 1}, headers={HDR: OLD})
        assert r.status == 401
    await bot.session.close()
