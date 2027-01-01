"""Sign-in requests from the stream, startup validation and the webhook server."""

import asyncio
import json
import socket
import time
from unittest.mock import AsyncMock, MagicMock

from app import __main__ as entry
from app import bootstrap as wiring
from app.bot import bot as runtime
from app.bot.commands import ADMIN, LANGUAGES, set_commands
from app.domain.auth_request.signing import sign, verify
from app.infrastructure.auth_channel import consumer as consumer_module
from app.infrastructure.auth_channel.channel import REQUESTS_STREAM, RESULTS_STREAM

import aiohttp
import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiosmtplib import SMTPException

from .telegram import BOT_ID, Session, named

SECRET = "k" * 32


def request(**values) -> str:
    payload = {
        "v": 1,
        "type": "otp",
        "attempt_id": "a" * 32,
        "user_id": "b" * 24,
        "telegram_id": 42,
        "login": "nick",
        "client_name": "CoinPay",
        "client_domain": "coinpay.uz",
        "numbers": [11, 22, 33],
        "code": "123456",
        "device_hint": "Mac",
        "locale": "en",
        "expires_at": int(time.time()) + 120,
    } | values
    payload["sig"] = sign(payload, SECRET)
    return json.dumps(payload)


async def results(redis) -> list[dict]:
    rows = [json.loads(f["data"]) for _, f in await redis.xrange(RESULTS_STREAM)]
    assert all(verify(row, SECRET) for row in rows)
    return rows


@pytest.fixture
def consumer(telegram):
    return consumer_module.AuthRequestConsumer(telegram.container, telegram.bot)


async def test_code_is_sent_once_and_reported_delivered(telegram, consumer, redis):
    assert await consumer.handle(request())
    assert not await consumer.handle(request()), "a redelivery sends nothing"
    [message] = named(telegram.session.calls, "SendMessage")
    assert message.chat_id == 42 and "123456" in message.text
    assert [r["outcome"] for r in await results(redis)] == ["delivered"]


@pytest.mark.parametrize(
    "values", [{"telegram_id": None}, {}, {"type": "push_approve"}]
)
async def test_unreachable_student_is_reported(telegram, consumer, redis, values):
    telegram.session.errors["SendMessage"] = TelegramForbiddenError
    await consumer.handle(request(**values))
    assert [r["outcome"] for r in await results(redis)] == ["delivery_failed"]


@pytest.mark.parametrize(
    ("result", "outcome"),
    [
        (True, "delivered"),
        (False, "delivery_failed"),
        (SMTPException("down"), "delivery_failed"),
    ],
)
async def test_emailed_code_outcome(consumer, mailer, redis, result, outcome):
    if isinstance(result, Exception):
        mailer.send_from_template.side_effect = result
    else:
        mailer.send_from_template.return_value = result
    await consumer.handle(request(channel="email", telegram_id=None))
    assert mailer.send_from_template.await_args.kwargs["to"] == (
        "nick@student.21-school.ru"
    )
    assert [r["outcome"] for r in await results(redis)] == [outcome]


@pytest.mark.parametrize(
    "raw",
    ["not json", "[1]", request()[:-3] + 'x"}', request(attempt_id=5), request(v=9)],
)
async def test_untrusted_messages_send_nothing(telegram, consumer, redis, raw):
    assert not await consumer.handle(raw)
    assert not telegram.session.calls and not await results(redis)


async def test_unanswered_push_expires_once(telegram, consumer):
    telegram.session.errors["EditMessageText"] = TelegramBadRequest
    await consumer.handle(request(type="push_approve", expires_at=int(time.time()) + 2))
    [task] = consumer._expiry_tasks
    await task
    [edit] = named(telegram.session.calls, "EditMessageText")
    assert edit.text == telegram.text("auth-push-expired", client_name="CoinPay")


async def test_stream_is_consumed_and_acknowledged(telegram, consumer, redis):
    task = asyncio.create_task(consumer.run())
    try:
        async with asyncio.timeout(8):
            while not await redis.exists(REQUESTS_STREAM):
                await asyncio.sleep(0.02)
            await asyncio.sleep(0.1)
            await redis.xadd(REQUESTS_STREAM, {"data": request()})
            while not named(telegram.session.calls, "SendMessage"):
                await asyncio.sleep(0.02)
            while (await redis.xpending(REQUESTS_STREAM, "bot"))["pending"]:
                await asyncio.sleep(0.02)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_command_menus_cover_every_scope_despite_one_refusal(telegram, i18n_core):
    telegram.session.errors["SetMyCommands"] = lambda m: (
        TelegramBadRequest(method=m, message="chat not found")
        if getattr(m.scope, "chat_id", None) == 999
        else None
    )
    await set_commands(telegram.bot, i18n_core, 999)
    calls = named(telegram.session.calls, "SetMyCommands")
    assert len(calls) == 3 * len(LANGUAGES)
    assert [c.command for c in calls[-1].commands] == list(ADMIN)


GOOD = {
    "s21api_base_url": "http://s21",
    "s21api_auth_url": "http://auth",
    "s21api_auth_realm": "r",
    "s21api_login": "l",
    "s21api_password": "p",
    "botapi_token": "1:t",
    "admin_id": 999,
    "mongo_uri": "mongodb://x",
    "mongo_dbname": "d",
    "templates_basedir": "/t",
    "redis_host": "h",
    "redis_password": "p",
    "auth_channel_secret": SECRET,
    "webhook_base_url": "https://bot.example",
    "webhook_secret": "s" * 32,
    "webhook_secret_previous": "o" * 32,
}
SMTP = {
    "smtp_host": "h",
    "smtp_port": 25,
    "smtp_login": "l",
    "smtp_password": "p",
    "smtp_sender": "s@example.com",
}


@pytest.mark.parametrize(
    "broken",
    [
        {"s21api_login": ""},
        {"botapi_token": ""},
        {"admin_id": 0},
        {"mongo_uri": ""},
        {"redis_password": ""},
        {"auth_channel_secret": "short"},
        {"webhook_base_url": "http://insecure"},
        {"webhook_secret": "short"},
        {"webhook_secret_previous": "short"},
        {"templates_basedir": ""},
        {"smtp_host": ""},
    ],
)
async def test_startup_refuses_incomplete_or_insecure_settings(monkeypatch, broken):
    connect = AsyncMock()
    monkeypatch.setattr(entry, "bootstrap", connect)
    values = GOOD | SMTP | {"webhook_listen_host": "h", "webhook_listen_port": 1}
    with pytest.raises(Exception, match="(?i)required"):
        await entry.main(**(values | broken))
    connect.assert_not_awaited()


async def test_startup_registers_the_webhook_under_the_public_url(monkeypatch):
    start = AsyncMock()
    monkeypatch.setattr(entry, "bootstrap", AsyncMock(return_value="container"))
    monkeypatch.setattr(entry, "start_bot", start)
    await entry.main(
        **GOOD | SMTP,
        webhook_listen_host="127.0.0.1",
        webhook_listen_port=1,
    )
    assert start.await_args.kwargs["webhook_url"] == (
        "https://bot.example/telegram/webhook"
    )


async def test_bootstrap_migrates_and_wires_services(
    monkeypatch, mongo_url, redis_address, tmp_path
):
    class Redis(wiring.Redis):
        def __init__(self, **kwargs):
            kwargs.pop("password")
            super().__init__(port=redis_address[1], **kwargs)

    monkeypatch.setattr(wiring, "Redis", Redis)
    monkeypatch.setattr(wiring.S21APIClient, "from_credentials", AsyncMock())
    monkeypatch.setattr(wiring.MailerClient, "initialize", AsyncMock())
    values = {k: v for k, v in (GOOD | SMTP).items() if not k.startswith("webhook")}
    values.pop("botapi_token")
    values |= {
        "mongo_uri": mongo_url,
        "mongo_dbname": "test_bootstrap",
        "redis_host": redis_address[0],
        "templates_basedir": str(tmp_path),
    }
    container = await wiring.bootstrap(**values)
    try:
        assert await container.redis.ping()
        assert await container.mongo.db.list_collection_names()
        assert container.communities.db.name == "test_bootstrap"
        assert container.student_sync and container.terminal_logins
    finally:
        await container.mongo.client.drop_database("test_bootstrap")
        await container.redis.aclose()


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


async def test_webhook_server_serves_health_and_closes_everything(
    telegram, monkeypatch, redis
):
    session = Session()
    real_bot = runtime.Bot
    monkeypatch.setattr(
        runtime, "Bot", lambda token: real_bot(token=token, session=session)
    )
    # The production router tree is already attached to the test dispatcher
    monkeypatch.setattr(runtime, "register_handlers", lambda dispatcher: None)
    container = telegram.container
    container.s21api_client.close = AsyncMock()
    container.mail_client.close = AsyncMock()
    monkeypatch.setattr(container.redis, "aclose", AsyncMock())
    # Shutdown closes the clients; the fixtures still need the real ones
    mongo = MagicMock(db=container.mongo.db)
    assert container.communities and container.student_sync
    monkeypatch.setattr(container, "mongo", mongo)
    port = free_port()
    task = asyncio.create_task(
        runtime.main(
            botapi_token=f"{BOT_ID}:t",
            container=container,
            webhook_url="https://bot.example/telegram/webhook",
            webhook_path="/telegram/webhook",
            webhook_secret="s" * 32,
            listen_host="127.0.0.1",
            listen_port=port,
        )
    )
    try:
        async with asyncio.timeout(8):
            while not named(session.calls, "SetWebhook"):
                assert not task.done(), task.exception()
                await asyncio.sleep(0.02)
        async with aiohttp.ClientSession() as http:
            async with http.get(f"http://127.0.0.1:{port}/healthz") as response:
                assert response.status == 200
            url = f"http://127.0.0.1:{port}/telegram/webhook"
            async with http.post(url, json={"update_id": 1}) as response:
                assert response.status == 401
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert named(session.calls, "SetWebhook")[0].secret_token == "s" * 32
    container.s21api_client.close.assert_awaited_once()
    container.mail_client.close.assert_awaited_once()
    mongo.client.close.assert_called_once()


async def test_bot_needs_a_token(telegram):
    with pytest.raises(Exception, match="token"):
        await runtime.main(None, telegram.container, "u", "/p", "s")
