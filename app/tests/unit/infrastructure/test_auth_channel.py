import json
import time
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.user.auth_approve.callback import AuthApprove
from app.domain.auth_request.models import AuthOutcome
from app.domain.auth_request.signing import canonical, sign, verify
from app.infrastructure.auth_channel.consumer import AuthRequestConsumer

import pytest

SECRET = "k" * 32


def make_request(**over: object) -> dict[str, Any]:
    """Signed push_approve request."""
    payload: dict[str, Any] = {
        "v": 1,
        "type": "push_approve",
        "attempt_id": "a" * 32,
        "user_id": "b" * 24,
        "telegram_id": 42,
        "login": "nick",
        "client_name": "CoinPay",
        "client_domain": "coinpay.uz",
        "numbers": [11, 22, 33],
        "device_hint": "Chrome on macOS",
        "locale": "en",
        "expires_at": int(time.time()) + 120,
    }
    payload.update(over)
    payload["sig"] = sign(payload, SECRET)
    return payload


def make_consumer(
    first: bool = True,
) -> tuple[AuthRequestConsumer, AsyncMock]:
    """Consumer with mocked container and bot."""
    container = MagicMock()
    container.auth_channel.secret = SECRET
    container.auth_channel.emit = AsyncMock()
    container.redis.set = AsyncMock(return_value=True if first else None)
    container.communities.get_auth_attempt = AsyncMock(return_value=None)
    container.communities.log_student_event = AsyncMock()
    container.user_service.get_by_telegram_id = AsyncMock(return_value=None)
    container.i18n_core.get_context.return_value = MagicMock(
        get=lambda key, **kw: key, locale="en"
    )
    send_message = AsyncMock(return_value=MagicMock(message_id=1))
    bot = MagicMock()
    bot.send_message = send_message
    return AuthRequestConsumer(container=container, bot=bot), send_message


def test_canonical_sorted_compact() -> None:
    """Canonical form sorts keys, drops sig, uses compact separators."""
    assert canonical({"b": "x", "a": 1, "sig": "zzz"}) == b'{"a":1,"b":"x"}'


def test_sign_verify_roundtrip() -> None:
    """Signature verifies, tampering and wrong secret fail."""
    payload = {"a": 1, "b": "x"}
    payload["sig"] = sign(payload, SECRET)
    assert verify(payload, SECRET)
    assert not verify({**payload, "a": 2}, SECRET)
    assert not verify(payload, "j" * 32)
    assert not verify({"a": 1}, SECRET)


def test_sign_matches_reference_hmac() -> None:
    """Independent HMAC computation over the canonical string."""
    import hashlib
    import hmac

    expected = hmac.new(SECRET.encode(), b'{"a":1,"b":"x"}', hashlib.sha256).hexdigest()
    assert sign({"a": 1, "b": "x"}, SECRET) == expected


def test_callback_data_parsing() -> None:
    """Callback data fits 64 bytes and parses back."""
    packed = AuthApprove(attempt_id="a" * 32, choice="42").pack()
    assert packed == f"aa:{'a' * 32}:42"
    assert len(packed.encode()) <= 64
    parsed = AuthApprove.unpack(f"aa:{'a' * 32}:x")
    assert parsed.attempt_id == "a" * 32 and parsed.choice == "x"


@pytest.mark.asyncio
async def test_expired_dropped() -> None:
    """Expired message isn't delivered."""
    consumer, send = make_consumer()
    raw = json.dumps(make_request(expires_at=int(time.time()) - 1))
    assert await consumer.handle(raw) is False
    send.assert_not_called()


@pytest.mark.asyncio
async def test_bad_sig_dropped() -> None:
    """Message with invalid sig is dropped."""
    consumer, send = make_consumer()
    payload = make_request()
    payload["client_name"] = "Evil"
    assert await consumer.handle(json.dumps(payload)) is False
    send.assert_not_called()


@pytest.mark.asyncio
async def test_push_delivered_once() -> None:
    """Valid push is sent; a redelivery is ignored (idempotency)."""
    consumer, send = make_consumer()
    raw = json.dumps(make_request())
    assert await consumer.handle(raw) is True
    send.assert_called_once()

    redelivered, send2 = make_consumer(first=False)
    assert await redelivered.handle(raw) is False
    send2.assert_not_called()
    for task in list(consumer._expiry_tasks):
        task.cancel()


@pytest.mark.asyncio
async def test_email_otp_without_telegram_delivered() -> None:
    """E-mail OTP for a user without Telegram is mailed, not dropped."""
    consumer, send = make_consumer()
    consumer.container.mail_client.send_from_template = AsyncMock(return_value=True)
    raw = json.dumps(
        make_request(type="otp", channel="email", code="123456", telegram_id=None)
    )
    assert await consumer.handle(raw) is True
    send.assert_not_called()
    consumer.container.mail_client.send_from_template.assert_awaited_once()
    consumer.container.auth_channel.emit.assert_awaited_once()


@pytest.mark.asyncio
async def test_email_otp_for_staff_is_reported_undelivered() -> None:
    """Staff have no school mailbox: nothing is mailed, even with Telegram linked."""
    consumer, send = make_consumer()
    consumer.container.mail_client.send_from_template = AsyncMock(return_value=True)
    raw = json.dumps(
        make_request(type="otp", channel="email", code="123456", login="adm_anna")
    )
    assert await consumer.handle(raw) is True
    consumer.container.mail_client.send_from_template.assert_not_awaited()
    send.assert_not_called()
    consumer.container.auth_channel.emit.assert_awaited_once_with(
        "a" * 32, AuthOutcome.DELIVERY_FAILED
    )


@pytest.mark.asyncio
async def test_second_tap_ignored() -> None:
    """Only the first tap emits a result."""
    from app.bot.routers.user.auth_approve.handlers.approve import approve

    container = MagicMock()
    container.auth_channel.emit = AsyncMock()
    container.redis.get = AsyncMock(
        return_value=json.dumps({"tg": 42, "numbers": [11, 22, 33], "client": "C"})
    )
    container.redis.ttl = AsyncMock(return_value=60)
    container.redis.set = AsyncMock(side_effect=[True, None])
    callback = MagicMock()
    callback.from_user.id = 42
    callback.message.edit_text = AsyncMock()
    callback.answer = AsyncMock()
    data = AuthApprove(attempt_id="a" * 32, choice="22")
    i18n = MagicMock(get=lambda key, **kw: key)

    await approve(callback, data, container, i18n)
    await approve(callback, data, container, i18n)

    container.auth_channel.emit.assert_called_once()
