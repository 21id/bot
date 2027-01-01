import asyncio
from os import getenv

from app.bootstrap import bootstrap
from app.bot.bot import main as start_bot
from app.utilities.telemetry import sanitize_event

import sentry_sdk

from app.bot.webhook import validate_secret


def _check_webhook(base_url: str, secret: str, secret_previous: str | None) -> None:
    """Validate webhook URL and secrets."""
    if not (base_url or "").startswith("https://"):
        raise Exception("WEBHOOK_BASE_URL (https://...) is required")
    validate_secret(secret, "WEBHOOK_SECRET_TOKEN")
    if secret_previous:
        validate_secret(secret_previous, "WEBHOOK_SECRET_TOKEN_PREVIOUS")


def _check_params(
    *,
    s21api_base_url: str,
    s21api_auth_url: str,
    s21api_auth_realm: str,
    s21api_login: str,
    s21api_password: str,
    botapi_token: str,
    admin_id: int,
    mongo_uri: str,
    mongo_dbname: str,
    templates_basedir: str,
    smtp: list[str | int],
    redis_host: str,
    redis_password: str,
    auth_channel_secret: str,
    webhook_base_url: str,
    webhook_secret: str,
    webhook_secret_previous: str | None,
) -> None:
    """Validate required startup parameters."""
    s21 = [
        s21api_base_url,
        s21api_auth_url,
        s21api_login,
        s21api_password,
        s21api_auth_realm,
    ]
    if not all(s21):
        raise Exception("Base and Auth URLs, credentials and auth realm are required")
    if not all([botapi_token, admin_id]):
        raise Exception("Bot API token and Admin TG ID are required")
    if not all([mongo_uri, mongo_dbname]):
        raise Exception("Mongo URI and DB name are required")
    if not all([redis_host, redis_password]):
        raise Exception("Redis host and password are required")
    if len((auth_channel_secret or "").encode()) < 32:
        raise Exception("Auth channel secret (min. 32 bytes) is required")
    _check_webhook(webhook_base_url, webhook_secret, webhook_secret_previous)
    if not templates_basedir:
        raise Exception("Templates base directory is required")
    if not all(smtp):
        raise Exception("SMTP params is required")


def moderation_admin_id(value: str | None) -> int | None:
    """Read MODERATION_ADMIN_ID: None when unset, 0 when it cannot be used.

    A wrong value only switches moderation off; the bot still starts.
    """
    if not value:
        return None
    if value.isascii() and value.isdigit() and int(value):
        return int(value)
    error = "MODERATION_ADMIN_ID is not a Telegram ID: moderation is disabled"
    sentry_sdk.capture_message(error, level="error")
    print(error)
    return 0


async def main(
    s21api_base_url: str,
    s21api_auth_url: str,
    s21api_auth_realm: str,
    s21api_login: str,
    s21api_password: str,
    botapi_token: str,
    admin_id: int,
    mongo_uri: str,
    mongo_dbname: str,
    templates_basedir: str,
    smtp_host: str,
    smtp_port: int,
    smtp_login: str,
    smtp_password: str,
    smtp_sender: str,
    redis_host: str,
    redis_password: str,
    auth_channel_secret: str,
    webhook_base_url: str,
    webhook_secret: str,
    webhook_secret_previous: str | None,
    webhook_listen_host: str,
    webhook_listen_port: int,
    moderation_admin_id: int | None = None,
) -> None:
    """Logging in School 21 API and starting the Telegram bot."""
    _check_params(
        s21api_base_url=s21api_base_url,
        s21api_auth_url=s21api_auth_url,
        s21api_auth_realm=s21api_auth_realm,
        s21api_login=s21api_login,
        s21api_password=s21api_password,
        botapi_token=botapi_token,
        admin_id=admin_id,
        mongo_uri=mongo_uri,
        mongo_dbname=mongo_dbname,
        templates_basedir=templates_basedir,
        smtp=[smtp_host, smtp_port, smtp_login, smtp_password, smtp_sender],
        redis_host=redis_host,
        redis_password=redis_password,
        auth_channel_secret=auth_channel_secret,
        webhook_base_url=webhook_base_url,
        webhook_secret=webhook_secret,
        webhook_secret_previous=webhook_secret_previous,
    )

    container = await bootstrap(
        mongo_uri=mongo_uri,
        mongo_dbname=mongo_dbname,
        s21api_base_url=s21api_base_url,
        s21api_auth_url=s21api_auth_url,
        s21api_auth_realm=s21api_auth_realm,
        s21api_login=s21api_login,
        s21api_password=s21api_password,
        templates_basedir=templates_basedir,
        smtp_host=smtp_host,
        smtp_port=smtp_port,
        smtp_login=smtp_login,
        smtp_password=smtp_password,
        smtp_sender=smtp_sender,
        redis_host=redis_host,
        redis_password=redis_password,
        auth_channel_secret=auth_channel_secret,
        admin_id=admin_id,
        moderation_admin_id=moderation_admin_id,
    )

    webhook_path = "/telegram/webhook"
    await start_bot(
        botapi_token=botapi_token,
        container=container,
        webhook_url=webhook_base_url.rstrip("/") + webhook_path,
        webhook_path=webhook_path,
        webhook_secret=webhook_secret,
        webhook_secret_previous=webhook_secret_previous,
        listen_host=webhook_listen_host,
        listen_port=webhook_listen_port,
    )


if __name__ == "__main__":
    if getenv("SENTRY_DSN"):
        sentry_sdk.init(
            dsn=getenv("SENTRY_DSN"),
            environment=getenv("ENVIRONMENT", "production"),
            traces_sample_rate=0,
            profiles_sample_rate=0,
            send_default_pii=False,
            include_local_variables=False,
            max_breadcrumbs=0,
            before_send=sanitize_event,
        )

    # Integer params check (before casting)
    for int_env, default in (
        ("ADMIN_ID", None),
        ("SMTP_PORT", None),
        ("WEBHOOK_LISTEN_PORT", "8080"),
    ):
        if not (getenv(int_env) or default or "").isdigit():
            raise Exception(f"{int_env} env variable is required and must be integer")

    s21api_base_url_ = getenv("S21API_BASE_URL")
    s21api_auth_url_ = getenv("S21API_AUTH_URL")
    s21api_auth_realm_ = getenv("S21API_AUTH_REALM")
    s21api_login_ = getenv("S21API_LOGIN")
    s21api_password_ = getenv("S21API_PASSWORD")
    botapi_token_ = getenv("BOTAPI_TOKEN")
    admin_id_ = int(getenv("ADMIN_ID"))
    mongo_uri_ = getenv("MONGO_URI")
    mongo_dbname_ = getenv("MONGO_DB_NAME")
    templates_basedir_ = getenv("TEMPLATES_BASEDIR")
    smtp_host_ = getenv("SMTP_HOST")
    smtp_port_ = int(getenv("SMTP_PORT"))
    smtp_login_ = getenv("SMTP_LOGIN")
    smtp_password_ = getenv("SMTP_PASSWORD")
    smtp_sender_ = getenv("SMTP_SENDER")
    redis_host_ = getenv("REDIS_HOST")
    redis_password_ = getenv("REDIS_PASSWORD")
    auth_channel_secret_ = getenv("AUTH_CHANNEL_SECRET")

    webhook_listen_port_ = int(getenv("WEBHOOK_LISTEN_PORT") or "8080")

    asyncio.run(
        main(
            s21api_base_url=s21api_base_url_,
            s21api_auth_url=s21api_auth_url_,
            s21api_auth_realm=s21api_auth_realm_,
            s21api_login=s21api_login_,
            s21api_password=s21api_password_,
            botapi_token=botapi_token_,
            admin_id=admin_id_,
            mongo_uri=mongo_uri_,
            mongo_dbname=mongo_dbname_,
            templates_basedir=templates_basedir_,
            smtp_host=smtp_host_,
            smtp_port=smtp_port_,
            smtp_login=smtp_login_,
            smtp_password=smtp_password_,
            smtp_sender=smtp_sender_,
            redis_host=redis_host_,
            redis_password=redis_password_,
            auth_channel_secret=auth_channel_secret_,
            webhook_base_url=getenv("WEBHOOK_BASE_URL"),
            webhook_secret=getenv("WEBHOOK_SECRET_TOKEN"),
            webhook_secret_previous=getenv("WEBHOOK_SECRET_TOKEN_PREVIOUS") or None,
            webhook_listen_host=getenv("WEBHOOK_LISTEN_HOST", "0.0.0.0"),
            webhook_listen_port=webhook_listen_port_,
            moderation_admin_id=moderation_admin_id(getenv("MODERATION_ADMIN_ID")),
        )
    )
