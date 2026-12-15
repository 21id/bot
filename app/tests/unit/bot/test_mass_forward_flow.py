import asyncio
from collections.abc import Iterator
from typing import Any
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.admin.callback import MassForwardCancel, MassForwardConfirm
from app.bot.routers.admin.handlers import mass_forward as mf
from app.bot.routers.admin.router import is_private_admin
from app.bot.routers.admin.states import AdminMassForwardStates

import pytest
from aiogram.enums import ChatType
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Message

ADMIN = 100


class _I18n:
    def get(self, key: str, **kwargs: Any) -> str:
        return key


def _message(
    chat_id: int = ADMIN,
    chat_type: ChatType = ChatType.PRIVATE,
    user_id: int = ADMIN,
) -> MagicMock:
    message = MagicMock(spec=Message)
    message.chat = SimpleNamespace(id=chat_id, type=chat_type)
    message.from_user = SimpleNamespace(id=user_id)
    message.message_id = 7
    message.answer = AsyncMock()
    message.reply = AsyncMock()
    message.edit_text = AsyncMock()
    return message


def _callback(message: MagicMock | None = None, user_id: int = ADMIN) -> MagicMock:
    callback = MagicMock(spec=CallbackQuery)
    callback.message = message or _message()
    callback.from_user = SimpleNamespace(id=user_id)
    callback.answer = AsyncMock()
    return callback


def _container(ids: tuple[int, ...] = (1, 2)) -> SimpleNamespace:
    return SimpleNamespace(
        admin_id=ADMIN,
        user_service=SimpleNamespace(
            linked_telegram_ids=AsyncMock(return_value=list(ids))
        ),
    )


@pytest.fixture
def state() -> FSMContext:
    return FSMContext(
        MemoryStorage(), StorageKey(bot_id=1, chat_id=ADMIN, user_id=ADMIN)
    )


@pytest.fixture(autouse=True)
def _reset(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(mf, "_running", False)
    monkeypatch.setattr(mf, "_lock", asyncio.Lock())
    yield
    for task in list(mf._tasks):
        task.cancel()


async def _prepare(
    state: FSMContext, container: SimpleNamespace
) -> tuple[str, MagicMock]:
    await state.set_state(AdminMassForwardStates.waiting_message)
    message = _message()
    await mf.receive_message(message, state, container, _I18n())
    markup = message.reply.await_args.kwargs["reply_markup"]
    token = markup.inline_keyboard[0][0].callback_data.split(":")[-1]
    return token, message


def test_admin_filter_denies_non_admin_and_non_private() -> None:
    container = _container()
    assert is_private_admin(_message(), container)
    assert not is_private_admin(_message(user_id=5), container)
    assert not is_private_admin(
        _message(chat_id=-1, chat_type=ChatType.GROUP), container
    )
    assert not is_private_admin(
        _callback(_message(chat_type=ChatType.SUPERGROUP)), container
    )
    assert not is_private_admin(_callback(user_id=5), container)


@pytest.mark.asyncio
async def test_preview_stores_token_and_does_not_send(state: FSMContext) -> None:
    container = _container((1, 2, 3))
    bot = MagicMock()
    token, message = await _prepare(state, container)
    assert await state.get_state() == AdminMassForwardStates.confirming.state
    assert (await state.get_data())["mass_forward_token"] == token
    assert len(token) == 16
    bot.forward_message.assert_not_called()


@pytest.mark.asyncio
async def test_preview_with_no_recipients_clears_state(state: FSMContext) -> None:
    await state.set_state(AdminMassForwardStates.waiting_message)
    message = _message()
    await mf.receive_message(message, state, _container(()), _I18n())
    assert await state.get_state() is None
    message.reply.assert_not_awaited()


@pytest.mark.asyncio
async def test_cancel_clears_state_and_blocks_confirm(
    state: FSMContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliver = AsyncMock()
    monkeypatch.setattr(mf, "deliver", deliver)
    container = _container()
    token, _ = await _prepare(state, container)

    cancel = _callback()
    await mf.cancel(cancel, MassForwardCancel(token=token), state, _I18n())
    assert await state.get_state() is None
    cancel.message.edit_text.assert_awaited_once()

    confirm = _callback()
    await mf.confirm(
        confirm, MassForwardConfirm(token=token), state, container, MagicMock(), _I18n()
    )
    assert confirm.answer.await_args.kwargs.get("show_alert") is True
    deliver.assert_not_called()
    assert not mf._tasks


@pytest.mark.asyncio
async def test_stale_cancel_keeps_newer_flow(state: FSMContext) -> None:
    container = _container()
    token, _ = await _prepare(state, container)
    stale = "0" * 16 if token != "0" * 16 else "1" * 16

    cancel = _callback()
    await mf.cancel(cancel, MassForwardCancel(token=stale), state, _I18n())
    assert cancel.answer.await_args.kwargs.get("show_alert") is True
    cancel.message.edit_text.assert_not_called()
    assert await state.get_state() == AdminMassForwardStates.confirming.state
    assert (await state.get_data())["mass_forward_token"] == token


@pytest.mark.asyncio
async def test_wrong_token_is_rejected_and_keeps_pending_state(
    state: FSMContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliver = AsyncMock()
    monkeypatch.setattr(mf, "deliver", deliver)
    container = _container()
    token, _ = await _prepare(state, container)
    wrong = "0" * 16 if token != "0" * 16 else "1" * 16

    callback = _callback()
    await mf.confirm(
        callback,
        MassForwardConfirm(token=wrong),
        state,
        container,
        MagicMock(),
        _I18n(),
    )
    assert callback.answer.await_args.kwargs.get("show_alert") is True
    assert await state.get_state() == AdminMassForwardStates.confirming.state
    assert not mf._running
    deliver.assert_not_called()


@pytest.mark.asyncio
async def test_confirm_from_non_admin_or_group_is_ignored(
    state: FSMContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    deliver = AsyncMock()
    monkeypatch.setattr(mf, "deliver", deliver)
    container = _container()
    token, _ = await _prepare(state, container)
    data = MassForwardConfirm(token=token)

    for callback in (
        _callback(user_id=5),
        _callback(_message(chat_id=-1, chat_type=ChatType.GROUP)),
    ):
        await mf.confirm(callback, data, state, container, MagicMock(), _I18n())
        callback.answer.assert_awaited_once_with()
    assert await state.get_state() == AdminMassForwardStates.confirming.state
    deliver.assert_not_called()


@pytest.mark.asyncio
async def test_double_confirmation_sends_once(
    state: FSMContext, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = asyncio.Event()
    calls: list[list[int]] = []

    async def fake_deliver(
        recipients: Any, forward: Any, **kwargs: Any
    ) -> SimpleNamespace:
        calls.append(list(recipients))
        await release.wait()
        return SimpleNamespace(sent=2, unreachable=0, failed=0, retries=0)

    monkeypatch.setattr(mf, "deliver", fake_deliver)
    container = _container((1, 2))
    token, _ = await _prepare(state, container)
    data = MassForwardConfirm(token=token)
    bot = MagicMock()

    first = _callback()
    await mf.confirm(first, data, state, container, bot, _I18n())
    second = _callback()
    await mf.confirm(second, data, state, container, bot, _I18n())

    assert second.answer.await_args.kwargs.get("show_alert") is True
    assert await state.get_state() is None
    first.message.edit_text.assert_awaited_once()
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(*mf._tasks)
    assert calls == [[1, 2]]
    assert not mf._running
    first.message.answer.assert_awaited_once()
