import os
import uuid
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

from app.bootstrap import Container
from app.domain.chat.service import ChatService
from app.domain.mass_invite.service import MassInviteService
from app.domain.notification.service import NotificationService
from app.infrastructure.auth_channel.channel import AuthChannel
from app.domain.user.service import UserService
from app.domain.verification.service import VerificationService
from app.infrastructure.mongodb import migrations
from app.infrastructure.mongodb.client import MongoClient
from app.infrastructure.mongodb.repositories.chat import ChatRepository
from app.infrastructure.mongodb.repositories.mass_invite import MassInviteRepository
from app.infrastructure.mongodb.repositories.notification import NotificationRepository
from app.infrastructure.mongodb.repositories.user import UserRepository
from app.infrastructure.verification.email_otp import (
    EmailOtpProvider,
    MigrationOtpProvider,
)
from app.infrastructure.web_accounts import WebAccounts
from app.infrastructure.mailer.renderer import TemplateRenderer

import pytest
from redis.asyncio import Redis

from .telegram import Telegram

TEMPLATES = str(
    Path(__file__).parents[2] / "infrastructure" / "mailer" / "templates" / "rendered"
)


def _docker_available() -> bool:
    try:
        import docker

        docker.from_env().ping()
        return True
    except Exception:
        return False


@pytest.fixture(scope="session")
def docker_available() -> None:
    """Skip integration tests when Docker can't be reached."""
    if not _docker_available():
        pytest.skip("Docker is not available, skipping integration tests")


@pytest.fixture(scope="session")
def mongo_url(request):
    """TEST_MONGO_URL points at a running throwaway Mongo; else start one."""
    if url := os.environ.get("TEST_MONGO_URL"):
        yield url
        return
    request.getfixturevalue("docker_available")
    from testcontainers.mongodb import MongoDbContainer

    with MongoDbContainer("mongo:7") as container:
        yield container.get_connection_url()


@pytest.fixture(scope="session")
def redis_address(request):
    """TEST_REDIS_ADDRESS (host:port) of a throwaway Redis; else start one."""
    if address := os.environ.get("TEST_REDIS_ADDRESS"):
        host, port = address.rsplit(":", 1)
        yield host, int(port)
        return
    request.getfixturevalue("docker_available")
    from testcontainers.redis import RedisContainer

    with RedisContainer("redis:7") as container:
        yield (
            container.get_container_host_ip(),
            int(container.get_exposed_port(container.port)),
        )


@pytest.fixture
async def mongo(mongo_url):
    """Mongo client bound to a fresh database."""
    client = MongoClient(uri=mongo_url, db_name=f"test_{uuid.uuid4().hex[:12]}")
    yield client
    await client.client.drop_database(client.db.name)
    client.client.close()


@pytest.fixture
async def migrated_mongo(mongo):
    await migrations.run(mongo.db)
    return mongo


@pytest.fixture
async def redis(redis_address):
    host, port = redis_address
    r = Redis(host=host, port=port, decode_responses=True)
    await r.flushdb()
    yield r
    await r.flushdb()
    await r.aclose()


@pytest.fixture
def user_service(migrated_mongo) -> UserService:
    return UserService(repo=UserRepository(client=migrated_mongo))


@pytest.fixture
def mailer():
    m = MagicMock()
    m.send_from_template = AsyncMock(return_value=True)
    m.render = TemplateRenderer(TEMPLATES).render
    m.send_mail_html = AsyncMock(return_value=({}, "OK"))
    return m


@pytest.fixture
def verification_service(redis, mailer, user_service) -> VerificationService:
    return VerificationService(
        providers=[EmailOtpProvider(mail_client=mailer), MigrationOtpProvider()],
        redis=redis,
        user_service=user_service,
    )


@pytest.fixture
def container(
    user_service, verification_service, mailer, redis, migrated_mongo, i18n_core
) -> Container:
    """App container on real Mongo/Redis with mocked S21 API and mailer."""
    school = AsyncMock()
    return Container(
        user_service=user_service,
        chat_service=MagicMock(),
        verification_service=verification_service,
        mass_invite_service=MassInviteService(
            repo=MassInviteRepository(client=migrated_mongo)
        ),
        notification_service=NotificationService(
            repo=NotificationRepository(client=migrated_mongo)
        ),
        s21api_client=school,
        mail_client=mailer,
        redis=redis,
        auth_channel=AuthChannel(redis, "k" * 32),
        web_accounts=WebAccounts(migrated_mongo, user_service, school),
        mongo=migrated_mongo,
        admin_id=999,
        i18n_core=i18n_core,
    )


@pytest.fixture
def telegram(container, migrated_mongo):
    """The real router tree on real storage, with a recording Bot API."""
    container.chat_service = ChatService(
        repo=ChatRepository(client=migrated_mongo),
        user_service=container.user_service,
    )
    return Telegram(container)
