import json
from unittest.mock import AsyncMock, MagicMock

from app.bot.i18n.core import I18nContext
from app.bot.routers.user.auth_approve.callback import AuthApprove
from app.bot.routers.user.auth_approve.handlers.approve import approve
from app.domain.auth_request.signing import verify
from app.infrastructure.auth_channel.channel import AuthChannel
from app.infrastructure.auth_channel.consumer import AuthRequestConsumer
from app.tests.unit.infrastructure.test_auth_channel import SECRET, make_request

from aiogram.types import Message
from fakeredis.aioredis import FakeRedis
from redis.asyncio import Redis

import pytest

ATTEMPT = "a" * 32


def v2_request(mode: str = "chat", **over: object) -> str:
    return json.dumps(
        make_request(
            v=2,
            ip="203.0.113.7",
            city="Tashkent",
            country="Uzbekistan",
            device="Safari on iOS",
            app={"name": "CoinPay", "domain": "coinpay.uz", "reviewed": False},
            scopes=[{"id": "email", "title": "Your e-mail", "sensitive": False}],
            consent_mode=mode,
            consent_url=None,
            **over,
        )
    )


def setup(redis: FakeRedis, i18n: I18nContext) -> tuple[MagicMock, AsyncMock]:
    container = MagicMock()
    container.redis = redis
    container.auth_channel = AuthChannel(redis, SECRET)
    container.communities.get_auth_attempt = AsyncMock(return_value=None)
    container.communities.log_student_event = AsyncMock()
    container.communities.student_cancelled = AsyncMock(return_value=False)
    container.user_service.get_by_telegram_id = AsyncMock(return_value=None)
    container.i18n_core.get_context.return_value = i18n
    bot = AsyncMock()
    bot.send_message.return_value = MagicMock(message_id=1)
    return container, bot


async def deliver(container: MagicMock, bot: AsyncMock, raw: str) -> str:
    consumer = AuthRequestConsumer(container=container, bot=bot)
    await consumer.handle(raw)
    for task in consumer._expiry_tasks:
        task.cancel()
    return bot.send_message.await_args.kwargs["text"] if bot.send_message.called else ""


async def tap(container: MagicMock, i18n: I18nContext, choice: str) -> AsyncMock:
    callback = MagicMock()
    callback.from_user.id = 42
    callback.message = MagicMock(spec=Message)
    callback.message.edit_text = AsyncMock()
    callback.answer = AsyncMock()
    data = AuthApprove(attempt_id=ATTEMPT, choice=choice)
    await approve(callback, data, container, i18n)
    return callback.message.edit_text


async def results(redis: FakeRedis) -> list[dict]:
    entries = await redis.xrange("21id:auth:results")
    payloads = [json.loads(fields["data"]) for _, fields in entries]
    assert all(verify(payload, SECRET) for payload in payloads)
    return payloads


@pytest.fixture
async def redis():
    async with FakeRedis(decode_responses=True) as client:
        yield client


async def test_v2_message_shows_origin_and_permissions(
    redis: FakeRedis, i18n: I18nContext
) -> None:
    container, bot = setup(redis, i18n)
    text = await deliver(container, bot, v2_request())
    for part in (
        "CoinPay",
        "coinpay.uz",
        "203.0.113.7",
        "Tashkent, Uzbekistan",
        "Safari on iOS",
        "Your e-mail",
        i18n.get("auth-push-unreviewed"),
    ):
        assert part in text


@pytest.mark.parametrize(
    ("answer", "consent", "granted"),
    [("a", "granted", ["email"]), ("d", "denied", [])],
)
async def test_chat_consent_publishes_one_result_after_the_answer(
    redis: FakeRedis,
    i18n: I18nContext,
    answer: str,
    consent: str,
    granted: list[str],
) -> None:
    container, bot = setup(redis, i18n)
    await deliver(container, bot, v2_request())

    await tap(container, i18n, "22")
    await tap(container, i18n, "33")
    assert await results(redis) == []
    await tap(container, i18n, answer)
    await tap(container, i18n, answer)

    [result] = await results(redis)
    assert (result["v"], result["outcome"], result["chosen"]) == (2, "chosen", 22)
    assert (result["consent"], result["granted_scopes"]) == (consent, granted)


@pytest.mark.parametrize(
    ("mode", "choice", "outcome", "consent"),
    [
        ("page", "22", "chosen", "page"),
        ("none", "22", "chosen", None),
        ("chat", "x", "not_me", None),
    ],
)
async def test_v2_immediate_results(
    redis: FakeRedis,
    i18n: I18nContext,
    mode: str,
    choice: str,
    outcome: str,
    consent: str | None,
) -> None:
    container, bot = setup(redis, i18n)
    await deliver(container, bot, v2_request(mode))
    await tap(container, i18n, choice)

    [result] = await results(redis)
    assert (result["outcome"], result["consent"]) == (outcome, consent)


async def test_v1_push_gets_a_v1_result_and_no_consent_taps(
    redis: FakeRedis, i18n: I18nContext
) -> None:
    container, bot = setup(redis, i18n)
    await deliver(container, bot, json.dumps(make_request()))
    await tap(container, i18n, "a")
    await tap(container, i18n, "22")

    [result] = await results(redis)
    assert result["v"] == 1 and "consent" not in result


@pytest.mark.parametrize(
    "over", [{"v": 3}, {"v": 2, "type": "otp"}, {"v": 2, "consent_mode": "auto"}]
)
async def test_unsupported_messages_are_dropped(
    redis: FakeRedis, i18n: I18nContext, over: dict
) -> None:
    container, bot = setup(redis, i18n)
    await deliver(container, bot, json.dumps(make_request(**over)))
    bot.send_message.assert_not_called()


async def test_not_me_still_works_after_the_number(
    redis: FakeRedis, i18n: I18nContext
) -> None:
    container, bot = setup(redis, i18n)
    await deliver(container, bot, v2_request())

    edit = await tap(container, i18n, "22")
    keyboard = edit.await_args.kwargs["reply_markup"].inline_keyboard
    assert keyboard[-1][0].callback_data == f"aa:{ATTEMPT}:x"
    await tap(container, i18n, "x")
    await tap(container, i18n, "a")

    [result] = await results(redis)
    assert (result["outcome"], result["chosen"], result["consent"]) == (
        "not_me",
        None,
        None,
    )


async def test_idle_read_ends_before_the_client_gives_up() -> None:
    """A read that outlives the socket timeout can lose the request it was sent."""
    container = MagicMock()
    container.redis = Redis()
    timeout = container.redis.connection_pool.make_connection().socket_timeout
    container.redis.xreadgroup = AsyncMock(return_value=[])

    await AuthRequestConsumer(container=container, bot=AsyncMock())._read_batch()

    assert container.redis.xreadgroup.await_args.kwargs["block"] / 1000 < timeout
