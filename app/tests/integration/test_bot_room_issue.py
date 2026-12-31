"""/roomqr asks the web app for a code and fails closed on anything irregular."""

from app.bot.routers.user import room_qr

import pytest
from aiohttp import web

TOKEN = "t" * 32
CODE = "21room:" + "a" * 43


@pytest.fixture
async def portal(monkeypatch):
    """A local stand-in for the web app; `reply` chooses what it answers."""
    seen = []
    reply = {"status": 200, "body": {"code": CODE, "expires_in": 30}}

    async def issue(request):
        seen.append((request.headers["Authorization"], await request.json()))
        if isinstance(reply["body"], str):
            return web.Response(status=reply["status"], text=reply["body"])
        return web.json_response(reply["body"], status=reply["status"])

    app = web.Application()
    app.router.add_post("/api/room-identity/issue", issue)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    port = runner.addresses[0][1]
    monkeypatch.setenv("ROOM_IDENTITY_URL", f"http://127.0.0.1:{port}")
    monkeypatch.setenv("ROOM_BOT_TOKEN", TOKEN)
    yield reply, seen
    await runner.cleanup()


async def test_code_is_requested_for_the_telegram_sender(portal):
    _, seen = portal
    assert await room_qr.issue_code(42) == (CODE, 30)
    assert seen == [("Bearer " + TOKEN, {"telegram_id": 42})]


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (403, {"code": CODE, "expires_in": 30}),
        (302, ""),
        (200, "not json"),
        (200, ["list"]),
        (200, {"code": "other", "expires_in": 30}),
        (200, {"code": CODE, "expires_in": 3600}),
        (200, {"code": CODE, "expires_in": True}),
        (200, {"code": CODE}),
    ],
)
async def test_irregular_answers_issue_nothing(portal, status, body):
    reply, _ = portal
    reply.update(status=status, body=body)
    with pytest.raises(room_qr.Unavailable):
        await room_qr.issue_code(42)


@pytest.mark.parametrize(
    ("url", "token"),
    [("http://evil.example", TOKEN), ("https://app.example", "short"), ("", TOKEN)],
)
async def test_unsafe_configuration_sends_no_request(monkeypatch, url, token):
    monkeypatch.setenv("ROOM_IDENTITY_URL", url)
    monkeypatch.setenv("ROOM_BOT_TOKEN", token)
    with pytest.raises(room_qr.Unavailable):
        await room_qr.issue_code(42)


async def test_unreachable_web_app_is_unavailable(monkeypatch):
    monkeypatch.setenv("ROOM_IDENTITY_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("ROOM_BOT_TOKEN", TOKEN)
    with pytest.raises(room_qr.Unavailable):
        await room_qr.issue_code(42)
