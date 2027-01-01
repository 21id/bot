"""A locked account does nothing in the bot but sign in to the portal."""

from datetime import UTC, datetime
from unittest.mock import AsyncMock

from aiogram.types import Update
from app.bootstrap import Container
from app.bot.middlewares.deletion_lock import LOCKED, lock_deleting_accounts

import pytest


def update(**kind: object) -> Update:
    return Update.model_validate({"update_id": 1, **kind})


def message(text: str) -> Update:
    who = {"id": 42, "is_bot": False, "first_name": "A"}
    chat = {"id": 42, "type": "private"}
    return update(
        message={"message_id": 1, "date": 0, "chat": chat, "from": who, "text": text}
    )


@pytest.mark.parametrize(
    "text,locked,passes",
    [("/menu", True, False), ("/start si_a_b", True, True), ("/menu", False, True)],
)
async def test_locked_account(
    container: Container,
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    locked: bool,
    passes: bool,
) -> None:
    await container.mongo.db["user"].insert_one(
        {
            "telegram_id": 42,
            "nickname": "leaving",
            "deletion_locked_at": datetime.now(UTC) if locked else None,
        }
    )
    answer = AsyncMock()
    monkeypatch.setattr("aiogram.types.Message.answer", answer)
    handler = AsyncMock()
    await lock_deleting_accounts(handler, message(text), {"container": container})
    assert handler.await_count == passes
    if not passes:
        answer.assert_awaited_once_with(LOCKED["en"])


async def test_buttons_are_refused_and_groups_are_left_alone(
    container: Container, monkeypatch: pytest.MonkeyPatch
) -> None:
    await container.mongo.db["user"].insert_one(
        {"telegram_id": 42, "nickname": "leaving", "deletion_locked_at": 1}
    )
    answer = AsyncMock()
    monkeypatch.setattr("aiogram.types.CallbackQuery.answer", answer)
    handler = AsyncMock()
    who = {"id": 42, "is_bot": False, "first_name": "A"}
    query = {"id": "q", "from": who, "chat_instance": "c", "data": "menu"}
    data = {"container": container}
    await lock_deleting_accounts(handler, update(callback_query=query), data)
    handler.assert_not_awaited()
    answer.assert_awaited_once_with(LOCKED["en"], show_alert=True)
    chat = {"id": -1, "type": "supergroup", "title": "g"}
    group = update(message={"message_id": 2, "date": 0, "chat": chat, "from": who})
    await lock_deleting_accounts(handler, group, data)
    handler.assert_awaited_once()
