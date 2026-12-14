from collections.abc import Iterator
from contextlib import contextmanager
from functools import partial
from typing import Any
from unittest.mock import AsyncMock, Mock, patch

from app.infrastructure.s21.v1.client import S21APIClient
from app.infrastructure.s21.v1.models.auth.credentials import Credentials
from app.infrastructure.s21.v1.models.auth.session import Session
from app.infrastructure.s21.v1.models.errors.client_error import S21ClientError

import pytest
from aiohttp import ClientResponse
from aiohttp.abc import AbstractStreamWriter
from aioresponses import aioresponses
from yarl import URL

BASE = "https://api.test/services/21-school/api"
AUTH = "https://auth.test"
REALM = "School21"
TOKEN_URL = f"{AUTH}/auth/realms/{REALM}/protocol/openid-connect/token"
STUDENT_URL = f"{BASE}/v1/participants/jdoe"
STUDENT = {
    "login": "jdoe",
    "className": "24_03_TAS",
    "parallelName": "Core program",
    "expValue": 100,
    "level": 1,
    "expToNextLevel": 300,
    "status": "ACTIVE",
    "campus": {"id": "c-uuid", "shortName": "TAS"},
}


class _MockResponse(ClientResponse):
    def __init__(self, method: str, url: URL, **kwargs: Any) -> None:
        # aioresponses 0.7.9 still omits the aiohttp 3.14 stream writer.
        super().__init__(
            method, url, stream_writer=Mock(spec=AbstractStreamWriter), **kwargs
        )


@contextmanager
def _responses() -> Iterator[Any]:
    with aioresponses() as mock:
        with patch.object(mock, "add", partial(mock.add, response_class=_MockResponse)):
            yield mock


@pytest.fixture
async def client():
    """Client with an existing session and password credentials."""
    c = S21APIClient(
        base_url=BASE,
        auth_url=AUTH,
        auth_realm=REALM,
        credentials=Credentials(login="bot", password="pw"),
        session=Session(access_token="old", refresh_token="refresh"),
    )
    yield c
    await c.close()


@pytest.fixture(autouse=True)
def no_sleep():
    """Skip retry back-off."""
    with patch("app.infrastructure.s21.v1.client.asyncio.sleep", AsyncMock()):
        yield


def test_requires_https():
    with pytest.raises(ValueError):
        S21APIClient(
            base_url="http://x", auth_url=AUTH, auth_realm=REALM, credentials=None
        )


async def test_get_student_ok_lowercases_nickname(client):
    with _responses() as m:
        m.get(STUDENT_URL, payload=STUDENT)
        student = await client.get_student_by_nickname("JDoe")
    assert student.login == "jdoe"
    assert student.campus.short_name == "TAS"


async def test_get_student_not_found(client):
    with _responses() as m:
        m.get(STUDENT_URL, status=404)
        assert await client.get_student_by_nickname("jdoe") is None


async def test_401_relogins_with_refresh_token(client):
    with _responses() as m:
        m.get(STUDENT_URL, status=401)
        m.post(TOKEN_URL, payload={"access_token": "new", "refresh_token": "r2"})
        m.get(STUDENT_URL, payload=STUDENT)
        student = await client.get_student_by_nickname("jdoe")

        token_calls = [k for k in m.requests if str(k[1]) == TOKEN_URL]
        body = m.requests[token_calls[0]][0].kwargs["data"]
    assert student.login == "jdoe"
    assert client.session.access_token == "new"
    assert body["grant_type"] == "refresh_token"


async def test_401_falls_back_to_password_login(client):
    with _responses() as m:
        m.get(STUDENT_URL, status=401)
        m.post(TOKEN_URL, status=400, body="invalid_grant")
        m.post(TOKEN_URL, payload={"access_token": "pw-new", "refresh_token": "r"})
        m.get(STUDENT_URL, payload=STUDENT)
        await client.get_student_by_nickname("jdoe")
    assert client.session.access_token == "pw-new"


async def test_401_twice_raises(client):
    with _responses() as m:
        m.get(STUDENT_URL, status=401)
        m.post(TOKEN_URL, payload={"access_token": "new", "refresh_token": "r2"})
        m.get(STUDENT_URL, status=401)
        with pytest.raises(S21ClientError):
            await client.get_student_by_nickname("jdoe")


async def test_relogin_skipped_when_token_already_refreshed(client):
    client.session = Session(access_token="fresh", refresh_token="r")
    with _responses():
        # No token endpoint registered: any login attempt would fail
        await client.relogin(expired_token="old")
    assert client.session.access_token == "fresh"


async def test_500_retried_once(client):
    with _responses() as m:
        m.get(STUDENT_URL, status=500)
        m.get(STUDENT_URL, payload=STUDENT)
        student = await client.get_student_by_nickname("jdoe")
    assert student.login == "jdoe"


async def test_500_twice_raises_api_side_error(client):
    with _responses() as m:
        m.get(STUDENT_URL, status=500)
        m.get(STUDENT_URL, status=502)
        with pytest.raises(S21ClientError) as exc:
            await client.get_student_by_nickname("jdoe")
        assert len(m.requests[("GET", URL(STUDENT_URL))]) == 2
    assert "School 21 API side" in exc.value.client_message
    assert exc.value.support_details["status"] == 502


async def test_429_raises_rate_limit_error(client):
    with _responses() as m:
        m.get(STUDENT_URL, status=429, payload={"message": "slow down"})
        with pytest.raises(S21ClientError) as exc:
            await client.get_student_by_nickname("jdoe")
    assert "429" in exc.value.client_message


async def test_403_raises(client):
    upstream_message = "upstream-only detail"
    with _responses() as m:
        m.get(STUDENT_URL, status=403, payload={"message": upstream_message})
        with pytest.raises(S21ClientError) as exc:
            await client.get_student_by_nickname("jdoe")
    assert upstream_message not in exc.value.client_message
    assert exc.value.support_details == {"status": 403}


async def test_lookalike_api_origin_is_rejected(client: S21APIClient) -> None:
    with _responses() as m:
        with pytest.raises(ValueError, match="configured API origin"):
            await client.get("https://api.test.invalid/v1/participants/jdoe")
        assert not m.requests


async def test_workstation_empty_body_is_none(client):
    with _responses() as m:
        m.get(f"{STUDENT_URL}/workstation", status=200, body="")
        assert await client.get_student_workplace_by_nickname("jdoe") is None


async def test_workstation_ok(client):
    with _responses() as m:
        m.get(
            f"{STUDENT_URL}/workstation",
            payload={"clusterId": 1, "clusterName": "oasis", "row": "a", "number": 3},
        )
        ws = await client.get_student_workplace_by_nickname("jdoe")
    assert ws.clusterName == "oasis"


async def test_login_invalid_credentials(client):
    with _responses() as m:
        m.post(TOKEN_URL, status=401)
        with pytest.raises(S21ClientError) as exc:
            await client.login(login="a", password="b")
    assert exc.value.notify_user is False


async def test_login_missing_tokens(client):
    with _responses() as m:
        m.post(TOKEN_URL, payload={"access_token": "only"})
        with pytest.raises(S21ClientError):
            await client.login(login="a", password="b")


async def test_login_rejects_redirects(client: S21APIClient) -> None:
    location = "https://other.test/token"
    with _responses() as m:
        m.post(TOKEN_URL, status=307, headers={"Location": location})
        m.post(location, payload={"access_token": "a", "refresh_token": "r"})
        with pytest.raises(S21ClientError) as exc:
            await client.login(login="a", password="b")
        assert exc.value.support_details == {"message": "Unknown auth error (code 307)"}
        assert ("POST", URL(location)) not in m.requests


async def test_from_credentials_logs_in():
    with _responses() as m:
        m.post(TOKEN_URL, payload={"access_token": "a", "refresh_token": "r"})
        c = await S21APIClient.from_credentials(
            BASE, AUTH, REALM, Credentials(login="bot", password="pw")
        )
    assert c.session.access_token == "a"
    await c.close()
