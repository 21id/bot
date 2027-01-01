"""Essential broadcasts, images of app messages and official cards."""

import asyncio
from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

from app.bootstrap import Container
from app.bot.routers.user.web_account import delivery
from app.bot.workers import broadcasts, moderation

from aiogram.exceptions import TelegramForbiddenError
from aiogram.methods import SendMessage
from aiogram.types import (
    BufferedInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from bson import ObjectId

METHOD = SendMessage(chat_id=1, text="x")
IMAGE = {"sha256": "abc", "width": 10, "height": 10}


async def _person(container: Container, nickname: str, **fields) -> ObjectId:
    user_id = ObjectId()
    await container.mongo.users().insert_one(
        {
            "_id": user_id,
            "nickname": nickname,
            "is_verified": True,
            "verified_at": datetime.now(UTC),
            **fields,
        }
    )
    return user_id


async def _essential(container: Container) -> None:
    await container.mongo.db["broadcasts"].insert_one(
        {
            "_id": "b",
            "title": "Notice",
            "texts": {"en": "Read this"},
            "audience": {},
            "delivery_class": "essential",
            "status": "sending",
            "sending": True,
            "is_default": False,
            "buttons": [
                [
                    {
                        "type": "url",
                        "url": "https://example.org/x",
                        "labels": {"en": "Open"},
                    }
                ]
            ],
            "counts": {"total": 0, "delivered": 0, "failed": 0, "blocked": 0},
        }
    )


async def _drain(container: Container, bot: AsyncMock) -> None:
    while True:
        keys = await container.redis.keys("rl:broadcast*")
        if keys:
            await container.redis.delete(*keys)
        worked = await broadcasts.expand_next(container)
        worked = await broadcasts.email_next(container) or worked
        if not await broadcasts.send_next(container, bot) and not worked:
            return


def _mailed(container: Container) -> list[str]:
    return [
        c.kwargs["to"] for c in container.mail_client.send_mail_html.await_args_list
    ]


async def _row(container: Container, user_id: ObjectId) -> dict:
    return await container.mongo.db["broadcast_deliveries"].find_one(
        {"user_id": user_id}
    )


async def test_essential_reaches_linked_blocked_and_unlinked(
    container: Container,
) -> None:
    await _person(container, "linked", telegram_id=1)
    await _person(container, "blocked", telegram_id=2, bot_blocked_at=datetime.now(UTC))
    await _person(container, "refuses", telegram_id=3)
    await _person(container, "unlinked")
    staff = await _person(container, "adm_boss", account_type="adm")
    await _essential(container)
    bot = AsyncMock()

    async def send(chat_id, **_kwargs):
        if chat_id == 3:
            raise TelegramForbiddenError(method=METHOD, message="blocked")

    bot.send_message.side_effect = send
    await _drain(container, bot)

    assert sorted(_mailed(container)) == [
        "blocked@student.21-school.ru",
        "refuses@student.21-school.ru",
        "unlinked@student.21-school.ru",
    ]
    letter = container.mail_client.send_mail_html.await_args.kwargs
    assert letter["subject"] == "Notice"
    assert "Open: https://example.org/x" in letter["message_text"]
    assert await _row(container, staff) is None
    stored = await container.mongo.db["broadcasts"].find_one({"_id": "b"})
    assert stored["status"] == "sent"
    assert (stored["counts"]["delivered"], stored["counts"]["emailed"]) == (1, 3)


async def test_daily_cap_waits_for_the_next_day(
    container: Container, monkeypatch
) -> None:
    monkeypatch.setenv("ESSENTIAL_EMAIL_DAILY_LIMIT", "1")
    for name in ("anna", "boris"):
        await _person(container, name)
    await _essential(container)
    bot = AsyncMock()

    await _drain(container, bot)
    assert len(_mailed(container)) == 1
    stored = await container.mongo.db["broadcasts"].find_one({"_id": "b"})
    # The waiting letter does not keep the next broadcast from starting
    assert stored["status"] == "sending"
    assert "sending" not in stored

    await container.redis.delete(f"rl:essential-email:{datetime.now(UTC):%Y-%m-%d}")
    await _drain(container, bot)
    assert len(set(_mailed(container))) == 2


async def test_a_crash_during_a_letter_never_repeats_it(
    container: Container,
) -> None:
    anna = await _person(container, "anna")
    await _essential(container)
    container.mail_client.send_mail_html.side_effect = asyncio.CancelledError()
    bot = AsyncMock()
    try:
        await _drain(container, bot)
    except asyncio.CancelledError:
        pass
    container.mail_client.send_mail_html.side_effect = None
    await container.mongo.db["broadcast_deliveries"].update_many(
        {}, {"$set": {"claimed_at": datetime.now(UTC) - timedelta(hours=1)}}
    )
    await broadcasts._recover(container)
    await _drain(container, bot)

    assert len(_mailed(container)) == 1
    assert (await _row(container, anna))["error_code"] == "unconfirmed"


async def _app_message(container: Container, **fields) -> None:
    await container.mongo.db["web_apps"].insert_one(
        {
            "_id": "ny",
            "name": "New Year",
            "status": "approved",
            "special_scopes": ["messages:moderated"],
            "mini": {"slug": "new-year", "status": "approved"},
        }
    )
    await container.mongo.db["moderated_messages"].insert_one(
        {
            "_id": "m",
            "app_id": "ny",
            "status": "approved",
            "signed": True,
            "decided_at": datetime.now(UTC),
            "created_at": datetime.now(UTC),
            **fields,
        }
    )


async def _store_image(container: Container) -> None:
    await container.mongo.db["message_images"].insert_one(
        {"_id": "m", "data": b"jpeg", "sha256": "abc"}
    )


async def _deliver_cards(container: Container, bot: AsyncMock) -> None:
    while True:
        await container.redis.delete("rl:broadcast")
        worked = await moderation.expand_next(container)
        if not await moderation.send_next(container, bot) and not worked:
            return


def _photo_bot() -> AsyncMock:
    bot = AsyncMock()
    bot.send_photo.return_value = MagicMock(message_id=1)
    bot.send_photo.return_value.photo[-1].file_id = "file"
    return bot


def _official(author: ObjectId, value: str | None = None) -> dict:
    audience = {"type": "all"} | ({"value": value} if value else {})
    return {
        "author_id": author,
        "audience": audience,
        "from_name": "Rector",
        "text": "Happy New Year",
        "texts": {"en": "Happy New Year", "ru": "С Новым годом", "uz": "Yangi yil"},
        "image": IMAGE,
    }


async def test_official_card_in_every_language_with_one_upload(
    container: Container,
) -> None:
    author = await _person(container, "author", telegram_id=1, language="en")
    for chat, language in ((2, "ru"), (3, "uz"), (4, "uz_new"), (5, "tg")):
        await _person(container, f"s{chat}", telegram_id=chat, language=language)
    await _app_message(container, **_official(author))
    await _store_image(container)
    bot = _photo_bot()

    await _deliver_cards(container, bot)
    await _deliver_cards(container, bot)

    calls = {c.args[0]: c.kwargs for c in bot.send_photo.await_args_list}
    assert bot.send_photo.await_count == 5
    for chat, language, text in (
        (1, "en", "Happy New Year"),
        (2, "ru", "С Новым годом"),
        (3, "uz", "Yangi yil"),
        (4, "uz_new", "Yangi yil"),
        (5, "tg", "С Новым годом"),
    ):
        header = container.i18n_core.get_context(language).get(
            "moderated-header-official", sender="Rector"
        )
        assert calls[chat]["caption"] == f"{header}\n\n{text}"
        assert calls[chat]["protect_content"] is True
        assert calls[chat]["reply_markup"]
    uploads = [
        c
        for c in bot.send_photo.await_args_list
        if isinstance(c.kwargs["photo"], BufferedInputFile)
    ]
    assert len(uploads) == 1


async def test_a_test_card_goes_to_the_author_only(container: Container) -> None:
    author = await _person(container, "author", telegram_id=1)
    await _person(container, "other", telegram_id=2)
    await _app_message(container, **_official(author, "test"))
    await _store_image(container)
    bot = _photo_bot()

    await _deliver_cards(container, bot)

    assert [c.args[0] for c in bot.send_photo.await_args_list] == [1]


async def test_missing_image_fails_the_message(container: Container) -> None:
    author = await _person(container, "author", telegram_id=1)
    await _app_message(container, **_official(author))
    bot = AsyncMock()

    await _deliver_cards(container, bot)
    await moderation.finish_messages(container)

    bot.send_photo.assert_not_awaited()
    bot.send_message.assert_not_awaited()
    stored = await container.mongo.db["moderated_messages"].find_one({"_id": "m"})
    assert (stored["status"], stored["reason"]) == ("failed", "image_missing")


async def test_deleting_in_the_middle_stops_the_rest(container: Container) -> None:
    author = await _person(container, "author", telegram_id=1)
    await _person(container, "other", telegram_id=2)
    await _app_message(container, **_official(author))
    await _store_image(container)
    bot = _photo_bot()

    async def delete(*_args, **_kwargs):
        await container.mongo.db["moderated_messages"].update_one(
            {"_id": "m"},
            {"$set": {"status": "removed"}, "$unset": {"image": "", "texts": ""}},
        )
        return bot.send_photo.return_value

    bot.send_photo.side_effect = delete
    await _deliver_cards(container, bot)

    assert bot.send_photo.await_count == 1


async def test_an_unknown_audience_does_not_block_the_queue(
    container: Container,
) -> None:
    author = await _person(container, "author", telegram_id=1)
    await _app_message(container, **_official(author, "test"))
    await _store_image(container)
    await container.mongo.db["moderated_messages"].insert_one(
        {
            "_id": "new-kind",
            "app_id": "ny",
            "status": "approved",
            "audience": {"type": "planet"},
            "decided_at": datetime.now(UTC) - timedelta(days=1),
        }
    )
    bot = _photo_bot()

    await _deliver_cards(container, bot)

    assert bot.send_photo.await_count == 1
    stored = await container.mongo.db["moderated_messages"].find_one(
        {"_id": "new-kind"}
    )
    assert (stored["status"], stored["reason"]) == ("failed", "unknown_audience")


async def test_the_moderator_sees_the_photo_with_the_buttons(
    container: Container,
) -> None:
    author = await _person(container, "author", telegram_id=1, wave_name="w")
    await _app_message(
        container,
        author_id=author,
        author_nickname="author",
        status="pending",
        audience={"type": "wave", "value": "w"},
        text="Thanks",
        image=IMAGE,
    )
    await _store_image(container)
    container.moderation_admin_id = 500
    bot = _photo_bot()

    assert await moderation.prompt_next(container, bot)

    sent = bot.send_photo.await_args.kwargs
    assert "Thanks" in sent["caption"]
    assert len(sent["reply_markup"].inline_keyboard[0]) == 2


async def test_delegated_message_is_a_photo_with_caption_and_buttons(
    container: Container,
) -> None:
    await container.mongo.db["delegated_messages"].insert_one(
        {"_id": "m", "image": IMAGE}
    )
    await _store_image(container)
    markup = InlineKeyboardMarkup(
        inline_keyboard=[[InlineKeyboardButton(text="Open", callback_data="x")]]
    )
    row = {"_id": "o", "kind": "delegated_message", "message_id": "m"}
    bot = _photo_bot()

    await delivery._send_delivery(container, bot, row, "claim", 7, "Hi", markup)

    sent = bot.send_photo.await_args.kwargs
    assert (sent["caption"], sent["reply_markup"]) == ("Hi", markup)
    assert sent["protect_content"] is True


async def test_a_card_to_everyone_waits_for_the_moderator(
    container: Container,
) -> None:
    author = await _person(container, "author", telegram_id=1)
    await _person(container, "other", telegram_id=2)
    fields = _official(author) | {"status": "pending"}
    fields["texts"] = {code: code * 400 for code in ("en", "ru", "uz", "uz_new", "tg")}
    await _app_message(container, **fields)
    await _store_image(container)
    container.moderation_admin_id = 500
    bot = _photo_bot()

    await _deliver_cards(container, bot)
    bot.send_photo.assert_not_awaited()

    assert await moderation.prompt_next(container, bot)

    bot.send_photo.assert_awaited_once()
    messages = [c.kwargs for c in bot.send_message.await_args_list]
    shown = "".join(m["text"] for m in messages)
    assert all(text in shown for text in fields["texts"].values())
    assert "Rector" in messages[0]["text"] and "2" in messages[0]["text"]
    assert len(messages) > 1
    assert all(len(m["text"]) <= 4096 for m in messages)
    assert [bool(m.get("reply_markup")) for m in messages][-1] is True
    assert not any(m.get("reply_markup") for m in messages[:-1])
