from unittest.mock import AsyncMock, MagicMock

from app.bot.routers.user.terminal_scan.callback import TerminalDecision
from app.bot.routers.user.terminal_scan.decode import decode_qr
from app.infrastructure.terminal_login import TerminalLogins, parse_link, scan_digest

UUID = "3f2b8c1e-9a4d-4e6f-8b7a-1c2d3e4f5a6b"


def test_parse_link_accepts_only_canonical_origin() -> None:
    assert parse_link(f" https://auth.21id.uz/auth/scan#{UUID} ") == UUID
    assert parse_link(f"https://evil.example/auth/scan#{UUID}") is None
    assert parse_link(f"http://auth.21id.uz/auth/scan#{UUID}") is None
    assert parse_link(f"https://auth.21id.uz/auth/scan#{UUID.upper()}") is None
    assert parse_link("https://auth.21id.uz/auth/scan#short") is None


def test_qr_photo_round_trip() -> None:
    import cv2
    import numpy as np

    link = f"https://auth.21id.uz/auth/scan#{UUID}"
    code = cv2.QRCodeEncoder.create().encode(link)
    image = cv2.copyMakeBorder(code, 20, 20, 20, 20, cv2.BORDER_CONSTANT, value=255)
    image = cv2.resize(image, None, fx=4, fy=4, interpolation=cv2.INTER_NEAREST)
    data = cv2.imencode(".png", image)[1].tobytes()
    assert decode_qr(data) == link
    assert decode_qr(b"not an image") is None
    assert isinstance(np.zeros(1), np.ndarray)


async def test_decide_is_atomic_and_bound_to_live_terminal_record() -> None:
    mongo = MagicMock()
    records = AsyncMock()
    mongo.db = {"auth_qr": records}
    records.update_one.return_value = MagicMock(modified_count=1)
    logins = TerminalLogins(mongo)
    handle = scan_digest(UUID)[:32]
    assert await logins.decide(handle, 7, "a" * 24, True)
    query, update = records.update_one.await_args.args
    assert query["purpose"] == "terminal"
    assert query["state"] == "pending"
    assert "$gt" in query["expires_at"]
    assert update["$set"] == {
        "state": "approved",
        "subject": "a" * 24,
        "telegram_id": 7,
    }
    assert not await logins.decide("bad.*", 7, "a" * 24, True)
    assert len(TerminalDecision(action="a", handle=handle).pack()) <= 64
