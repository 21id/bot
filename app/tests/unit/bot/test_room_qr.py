from unittest.mock import AsyncMock, MagicMock

import cv2
import numpy as np
import pytest

from app.bot.routers.user import room_qr

CODE = "21room:" + "A" * 43


def i18n(locale: str = "en") -> MagicMock:
    mock = MagicMock()
    mock.locale = locale
    return mock


def message(user_id: int = 7) -> MagicMock:
    m = MagicMock()
    m.from_user = MagicMock(id=user_id, is_bot=False)
    m.answer = AsyncMock()
    m.answer_photo = AsyncMock(return_value=MagicMock(delete=AsyncMock()))
    return m


def container(verified: bool | None) -> MagicMock:
    c = MagicMock()
    user = None if verified is None else MagicMock(is_verified=verified)
    c.user_service.get_by_telegram_id = AsyncMock(return_value=user)
    return c


@pytest.fixture(autouse=True)
def fresh(monkeypatch) -> None:
    room_qr._last.clear()
    monkeypatch.setattr(room_qr.asyncio, "sleep", AsyncMock())


def test_rendered_qr_decodes_to_the_code() -> None:
    png = room_qr.render(CODE)
    image = cv2.imdecode(np.frombuffer(png, np.uint8), cv2.IMREAD_COLOR)
    assert cv2.QRCodeDetector().detectAndDecode(image)[0] == CODE


async def test_verified_student_gets_protected_photo(monkeypatch) -> None:
    monkeypatch.setattr(room_qr, "issue_code", AsyncMock(return_value=(CODE, 60)))
    m = message()
    await room_qr.room_qr(m, container(True), i18n("ru"))
    room_qr.issue_code.assert_awaited_once_with(7)
    assert m.answer_photo.await_args.kwargs["protect_content"] is True
    assert CODE not in m.answer_photo.await_args.kwargs["caption"]


async def test_unverified_or_unknown_never_calls_web_app(monkeypatch) -> None:
    issue = AsyncMock()
    monkeypatch.setattr(room_qr, "issue_code", issue)
    for state in (False, None):
        room_qr._last.clear()
        m = message()
        await room_qr.room_qr(m, container(state), i18n())
        m.answer_photo.assert_not_called()
    issue.assert_not_called()


async def test_service_failure_fails_closed_without_image(monkeypatch) -> None:
    monkeypatch.setattr(
        room_qr, "issue_code", AsyncMock(side_effect=room_qr.Unavailable)
    )
    m = message()
    await room_qr.room_qr(m, container(True), i18n())
    m.answer_photo.assert_not_called()
    m.answer.assert_awaited_once()


async def test_cooldown_blocks_rapid_repeats(monkeypatch) -> None:
    issue = AsyncMock(return_value=(CODE, 60))
    monkeypatch.setattr(room_qr, "issue_code", issue)
    await room_qr.room_qr(message(), container(True), i18n())
    await room_qr.room_qr(message(), container(True), i18n())
    assert issue.await_count == 1


async def test_issue_code_requires_configuration(monkeypatch) -> None:
    monkeypatch.delenv("ROOM_BOT_TOKEN", raising=False)
    monkeypatch.setenv("ROOM_IDENTITY_URL", "https://example.invalid")
    with pytest.raises(room_qr.Unavailable):
        await room_qr.issue_code(7)
    monkeypatch.setenv("ROOM_BOT_TOKEN", "t" * 40)
    monkeypatch.setenv("ROOM_IDENTITY_URL", "http://example.invalid")
    with pytest.raises(room_qr.Unavailable):
        await room_qr.issue_code(7)


def test_every_bot_language_has_its_own_texts() -> None:
    assert set(room_qr.TEXTS) == {"en", "ru", "uz", "uz_new", "tg"}
    assert room_qr.text(i18n("uz_new"), "wait") == "Bir neça soniya kuting."
    assert room_qr.text(i18n("unknown"), "wait") == room_qr.TEXTS["en"]["wait"]
