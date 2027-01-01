import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

from app.bootstrap import Container
from app.bot.workers import broadcasts

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.methods import SendMessage
from aiogram.types import BufferedInputFile
from bson import ObjectId

METHOD = SendMessage(chat_id=1, text="x")


async def _student(container: Container, telegram_id: int, **fields) -> ObjectId:
    user_id = ObjectId()
    await container.mongo.users().insert_one(
        {
            "_id": user_id,
            "nickname": f"s{telegram_id}",
            "is_verified": True,
            "telegram_id": telegram_id,
            "campus": {"short_name": "21 Tashkent"},
            "wave_name": "24_03_TAS",
            "parallel": "Core program",
            "verified_at": datetime.now(UTC),
            **fields,
        }
    )
    return user_id


async def _broadcast(container: Container, _id: str = "b", **fields) -> None:
    await container.mongo.db["broadcasts"].insert_one(
        {
            "_id": _id,
            "texts": {"en": f"{_id}-en"},
            "button": None,
            "audience": {},
            "status": "sending",
            "sending": True,
            "is_default": False,
            "counts": {"total": 0, "delivered": 0, "failed": 0, "blocked": 0},
            **fields,
        }
    )


async def _default(container: Container, _id: str, position: int, **fields) -> None:
    await _broadcast(
        container,
        _id,
        status="draft",
        is_default=True,
        position=position,
        default_since=datetime.now(UTC) - timedelta(days=1),
        **fields,
    )


async def _drain(container: Container, bot: AsyncMock) -> None:
    while True:
        keys = await container.redis.keys("rl:broadcast*")
        if keys:
            await container.redis.delete(*keys)
        expanded = await broadcasts.expand_next(container)
        if not await broadcasts.send_next(container, bot) and not expanded:
            return
        # Welcomes are staggered by a second each
        await container.mongo.db["broadcast_deliveries"].update_many(
            {}, {"$set": {"available_at": datetime.now(UTC)}}
        )


def _sent(bot: AsyncMock) -> list[tuple[int, str]]:
    return [(c.args[0], c.kwargs["text"]) for c in bot.send_message.await_args_list]


async def _get(container: Container, _id: str = "b") -> dict:
    return await container.mongo.db["broadcasts"].find_one({"_id": _id})


async def test_two_workers_deliver_each_student_once(container: Container) -> None:
    for i in range(1, 6):
        await _student(container, i)
    await _broadcast(container)
    bot = AsyncMock()

    await asyncio.gather(_drain(container, bot), _drain(container, bot))
    await _drain(container, bot)

    assert sorted(chat for chat, _ in _sent(bot)) == [1, 2, 3, 4, 5]
    stored = await _get(container)
    assert stored["status"] == "sent"
    assert "sending" not in stored
    assert stored["counts"] == {"total": 5, "delivered": 5, "failed": 0, "blocked": 0}


async def test_restart_in_the_middle_never_repeats(container: Container) -> None:
    for i in (1, 2, 3):
        await _student(container, i)
    await _broadcast(container)
    bot = AsyncMock()
    bot.send_message.side_effect = [None, asyncio.CancelledError(), None]
    try:
        await _drain(container, bot)
    except asyncio.CancelledError:
        pass
    await _drain(container, bot)
    await container.mongo.db["broadcast_deliveries"].update_many(
        {"status": "processing"},
        {"$set": {"claimed_at": datetime.now(UTC) - timedelta(hours=1)}},
    )
    await broadcasts._recover(container)
    await _drain(container, bot)

    assert sorted(chat for chat, _ in _sent(bot)) == [1, 2, 3]
    stored = await _get(container)
    assert stored["status"] == "sent"
    assert stored["counts"] == {"total": 3, "delivered": 2, "failed": 1, "blocked": 0}


async def test_cancel_stops_what_is_pending(container: Container) -> None:
    for i in (1, 2, 3):
        await _student(container, i)
    await _broadcast(container)

    async def cancel(*_args, **_kwargs):
        await container.mongo.db["broadcasts"].update_one(
            {"_id": "b"}, {"$set": {"status": "canceled"}}
        )

    bot = AsyncMock()
    bot.send_message.side_effect = cancel
    await _drain(container, bot)

    bot.send_message.assert_awaited_once()
    assert (await _get(container))["status"] == "canceled"


async def test_retry_after_waits_and_then_delivers_once(container: Container) -> None:
    await _student(container, 1)
    await _broadcast(container)
    bot = AsyncMock()
    bot.send_message.side_effect = [
        TelegramRetryAfter(method=METHOD, message="flood", retry_after=600),
        None,
    ]
    await broadcasts.expand_next(container)
    await broadcasts.send_next(container, bot)

    assert 590 < await container.redis.ttl("rl:broadcast") <= 600
    assert not await broadcasts.send_next(container, bot)
    bot.send_message.assert_awaited_once()
    await _drain(container, bot)
    assert bot.send_message.await_count == 2
    assert (await _get(container))["counts"]["delivered"] == 1


async def test_blocked_student_is_skipped(container: Container) -> None:
    await _student(container, 1)
    await _student(container, 2, bot_blocked_at=datetime.now(UTC))
    await _broadcast(container)
    bot = AsyncMock()
    bot.send_message.side_effect = TelegramForbiddenError(
        method=METHOD, message="blocked"
    )
    await _drain(container, bot)

    bot.send_message.assert_awaited_once()
    user = await container.mongo.users().find_one({"telegram_id": 1})
    assert user["bot_blocked_at"]
    assert (await _get(container))["counts"]["blocked"] == 2


async def test_sign_in_notice_goes_first(container: Container) -> None:
    await _student(container, 1)
    await _broadcast(container)
    await container.mongo.db["web_delivery_outbox"].insert_one(
        {"kind": "signin_notice", "status": "pending"}
    )
    bot = AsyncMock()
    await _drain(container, bot)

    bot.send_message.assert_not_awaited()


async def test_audience_and_language_fallback(container: Container) -> None:
    await _student(container, 1, language="uz_new")
    await _student(container, 2, language="tg")
    await _student(container, 3, campus={"short_name": "21 Samarkand"})
    await _student(container, 4, wave_name="25_01_TAS")
    await _student(container, 5, parallel="I_TAS_1")
    await _broadcast(
        container,
        texts={"en": "en", "uz": "uz", "ru": "ru"},
        audience={
            "campuses": ["21 Tashkent"],
            "waves": ["24_03_TAS"],
            "parallels": ["core"],
        },
    )
    bot = AsyncMock()
    await _drain(container, bot)

    assert sorted(_sent(bot)) == [(1, "uz"), (2, "ru")]
    assert broadcasts.localized({"tg": "only"}, "en") == "only"


async def test_defaults_are_ordered_limited_and_once(container: Container) -> None:
    user_id = await _student(container, 1)
    for position in range(6, 0, -1):
        await _default(container, f"d{position}", position)
    await _default(container, "other", 0, audience={"campuses": ["21 Samarkand"]})
    bot = AsyncMock()

    await broadcasts.enqueue_welcome(container, {"_id": user_id})
    await broadcasts.enqueue_welcome(container, {"telegram_id": 1})
    await _drain(container, bot)
    await broadcasts.enqueue_welcome(container, {"_id": user_id})
    await _drain(container, bot)

    assert [text for _, text in _sent(bot)] == [f"d{i}-en" for i in range(1, 6)]


async def test_old_student_gets_no_default(container: Container) -> None:
    user_id = await _student(
        container, 1, verified_at=datetime.now(UTC) - timedelta(days=30)
    )
    await _default(container, "d", 1)
    await broadcasts.enqueue_welcome(container, {"_id": user_id})

    assert not await container.mongo.db["broadcast_deliveries"].count_documents({})


async def test_test_copy_goes_to_the_admin(container: Container) -> None:
    user_id = await _student(container, 999)
    await _broadcast(container, status="draft")
    await container.mongo.db["broadcast_tests"].insert_one(
        {
            "_id": "t",
            "broadcast_id": "b",
            "user_id": user_id,
            "status": "pending",
            "created_at": datetime.now(UTC),
        }
    )
    bot = AsyncMock()
    await _drain(container, bot)

    assert _sent(bot) == [(999, "b-en")]
    row = await container.mongo.db["broadcast_tests"].find_one({"_id": "t"})
    assert row["status"] == "done"


async def test_button_rows_and_the_uzbek_fallback(container: Container) -> None:
    await _student(container, 1, language="uz_new")
    rows = [
        [
            {"type": "web_app", "labels": {"uz": "Och"}, "url": "https://app.21id.uz"},
            {
                "type": "url",
                "labels": {"en": "Read"},
                "url": "https://example.org",
                "style": "danger",
            },
        ]
    ]
    await _broadcast(container, buttons=rows)
    bot = AsyncMock()

    await _drain(container, bot)

    [row] = bot.send_message.await_args.kwargs["reply_markup"].inline_keyboard
    assert (row[0].text, row[0].web_app.url) == ("Och", "https://app.21id.uz")
    assert (row[1].url, row[1].style) == ("https://example.org", "danger")


async def test_refused_emoji_icon_keeps_the_message(container: Container) -> None:
    await _student(container, 1)
    button = {
        "type": "url",
        "labels": {"en": "Go"},
        "url": "https://example.org",
        "icon_custom_emoji_id": "123",
    }
    await _broadcast(container, buttons=[[button]])
    bot = AsyncMock()
    bot.send_message.side_effect = [
        TelegramBadRequest(method=METHOD, message="DOCUMENT_INVALID"),
        None,
    ]

    await _drain(container, bot)

    first, second = bot.send_message.await_args_list
    assert first.kwargs["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id
    plain = second.kwargs["reply_markup"].inline_keyboard[0][0]
    assert (plain.text, plain.icon_custom_emoji_id) == ("Go", None)
    assert (await _get(container))["counts"]["delivered"] == 1


async def _image(container: Container, sha256: str) -> None:
    await container.mongo.db["broadcast_images"].replace_one(
        {"_id": "b"}, {"data": sha256.encode(), "sha256": sha256}, upsert=True
    )


def _photo_bot(file_id: str) -> AsyncMock:
    bot = AsyncMock()
    bot.send_photo.return_value = MagicMock(photo=[MagicMock(file_id=file_id)])
    return bot


async def test_photo_is_uploaded_once_and_reused(container: Container) -> None:
    await _student(container, 1)
    await _student(container, 2)
    button = {"type": "url", "labels": {"en": "Go"}, "url": "https://example.org"}
    await _broadcast(container, buttons=[[button]], image={"sha256": "one"})
    await _image(container, "one")
    bot = _photo_bot("file-1")

    await _drain(container, bot)

    first, second = bot.send_photo.await_args_list
    assert isinstance(first.kwargs["photo"], BufferedInputFile)
    assert first.kwargs["photo"].data == b"one"
    assert first.kwargs["caption"] == "b-en"
    assert first.kwargs["reply_markup"].inline_keyboard[0][0].text == "Go"
    assert second.kwargs["photo"] == "file-1"
    bot.send_message.assert_not_awaited()
    assert (await _get(container))["counts"]["delivered"] == 2


async def test_changed_image_is_uploaded_again(container: Container) -> None:
    await _student(container, 1)
    await _broadcast(
        container,
        image={"sha256": "two"},
        image_file_id="old",
        image_file_sha256="one",
    )
    await _image(container, "two")
    bot = _photo_bot("file-2")

    await _drain(container, bot)

    assert bot.send_photo.await_args.kwargs["photo"].data == b"two"
    stored = await _get(container)
    assert (stored["image_file_id"], stored["image_file_sha256"]) == ("file-2", "two")


async def test_missing_image_fails_without_sending_text(container: Container) -> None:
    await _student(container, 1)
    await _broadcast(container, image={"sha256": "one"})
    bot = AsyncMock()

    await _drain(container, bot)

    bot.send_message.assert_not_awaited()
    bot.send_photo.assert_not_awaited()
    row = await container.mongo.db["broadcast_deliveries"].find_one({})
    assert (row["status"], row["error_code"]) == ("failed", "image_missing")
