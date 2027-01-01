from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from app.infrastructure.auth_channel.channel import AuthChannel
from app.domain.chat.service import ChatService
from app.domain.mass_invite.service import MassInviteService
from app.domain.notification.service import NotificationService
from app.infrastructure.mongodb import migrations
from app.infrastructure.mongodb.client import MongoClient
from app.infrastructure.mongodb.repositories.chat import ChatRepository
from app.infrastructure.mongodb.repositories.community import CommunityRepository
from app.infrastructure.mongodb.repositories.mass_invite import MassInviteRepository
from app.infrastructure.mongodb.repositories.notification import NotificationRepository
from app.infrastructure.mailer.client import MailerClient
from app.infrastructure.mailer.renderer import TemplateRenderer
from app.infrastructure.s21.v1.models.auth.credentials import Credentials
from app.infrastructure.s21.v1.client import S21APIClient
from app.infrastructure.mongodb.repositories.user import UserRepository
from app.domain.user.service import UserService
from app.domain.user.sync import StudentSync
from app.domain.verification.service import VerificationService
from app.infrastructure.verification.email_otp import (
    EmailOtpProvider,
    MigrationOtpProvider,
)
from app.infrastructure.terminal_login import TerminalLogins
from app.infrastructure.web_accounts import WebAccounts
from app.infrastructure.web_signins import WebSignins

from redis.asyncio import Redis


@dataclass
class Container:
    """Services of 21ID app."""

    user_service: UserService
    chat_service: ChatService
    verification_service: VerificationService
    mass_invite_service: MassInviteService
    notification_service: NotificationService
    s21api_client: S21APIClient
    mail_client: MailerClient
    redis: Redis
    auth_channel: AuthChannel
    web_accounts: WebAccounts
    mongo: MongoClient
    admin_id: int
    i18n_core: Any = field(default=None)
    moderation_admin_id: int | None = None

    @cached_property
    def communities(self) -> CommunityRepository:
        """Community management storage shared with the web API."""
        return CommunityRepository(self.mongo)

    @cached_property
    def student_sync(self) -> StudentSync:
        """Platform refresh of stored students."""
        return StudentSync(self.user_service, self.s21api_client, self.communities)

    @cached_property
    def web_signins(self) -> WebSignins:
        """Portal requests to sign in with Telegram."""
        return WebSignins(self.mongo)

    @cached_property
    def terminal_logins(self) -> TerminalLogins:
        """Terminal sign-in records shared with the auth API."""
        return TerminalLogins(self.mongo)


async def bootstrap(
    *,
    mongo_uri: str,
    mongo_dbname: str,
    s21api_base_url: str,
    s21api_auth_url: str,
    s21api_auth_realm: str,
    s21api_login: str,
    s21api_password: str,
    templates_basedir: str,
    smtp_host: str,
    smtp_port: int,
    smtp_login: str,
    smtp_password: str,
    smtp_sender: str,
    redis_host: str,
    redis_password: str,
    auth_channel_secret: str,
    admin_id: int,
    moderation_admin_id: int | None = None,
) -> Container:
    """Initialize infra (database) -> repos (db mappers) -> services (providers)."""
    # - - - Infrastructure - - -
    redis = Redis(
        host=redis_host,
        password=redis_password,
        socket_connect_timeout=2,
        decode_responses=True,
    )
    await redis.ping()

    mongo = MongoClient(uri=mongo_uri, db_name=mongo_dbname)

    # Checking Mongo connection (raises on failure) and applying migrations
    await mongo.client.admin.command("ping")
    await migrations.run(mongo.db)

    s21api_client = await S21APIClient.from_credentials(
        base_url=s21api_base_url,
        auth_url=s21api_auth_url,
        auth_realm=s21api_auth_realm,
        credentials=Credentials(
            login=s21api_login,
            password=s21api_password,
        ),
    )

    template_renderer = TemplateRenderer(templates_dir=templates_basedir)

    mailer = await MailerClient.initialize(
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        login=smtp_login,
        password=smtp_password,
        sender=smtp_sender,
        template_renderer=template_renderer,
    )

    # - - - Repositories - - -
    user_repo = UserRepository(client=mongo)
    chat_repo = ChatRepository(client=mongo)
    mass_invite_repo = MassInviteRepository(client=mongo)
    notification_repo = NotificationRepository(client=mongo)

    # - - - - Services - - - -
    user_service = UserService(repo=user_repo)
    chat_service = ChatService(repo=chat_repo, user_service=user_service)
    mass_invite_service = MassInviteService(repo=mass_invite_repo)
    verification_service = VerificationService(
        providers=[EmailOtpProvider(mail_client=mailer), MigrationOtpProvider()],
        redis=redis,
        user_service=user_service,
        activity=CommunityRepository(mongo),
    )

    return Container(
        user_service=user_service,
        chat_service=chat_service,
        verification_service=verification_service,
        mass_invite_service=mass_invite_service,
        notification_service=NotificationService(repo=notification_repo),
        s21api_client=s21api_client,
        mail_client=mailer,
        redis=redis,
        auth_channel=AuthChannel(redis=redis, secret=auth_channel_secret),
        web_accounts=WebAccounts(mongo, user_service, s21api_client),
        mongo=mongo,
        admin_id=admin_id,
        moderation_admin_id=moderation_admin_id,
    )
