import re
from hmac import compare_digest

from aiogram import Bot, Dispatcher
from aiogram.webhook.aiohttp_server import SimpleRequestHandler

_SECRET_RE = re.compile(r"[A-Za-z0-9_-]{32,256}")


def validate_secret(secret: str | None, name: str) -> str:
    """Telegram allows 1-256 chars of A-Z a-z 0-9 _ -; we require >= 32."""
    if not secret or not _SECRET_RE.fullmatch(secret):
        raise ValueError(f"{name} is required: 32-256 chars of [A-Za-z0-9_-]")
    return secret


class RotatingSecretHandler(SimpleRequestHandler):
    """Webhook handler accepting current and, during rotation, previous secret."""

    def __init__(
        self,
        dispatcher: Dispatcher,
        bot: Bot,
        secret: str,
        previous_secret: str | None = None,
        container: object | None = None,
    ) -> None:
        """Accept current `secret` and optional `previous_secret`."""
        super().__init__(
            dispatcher=dispatcher,
            bot=bot,
            handle_in_background=True,
            secret_token=secret,
            container=container,
        )
        self._accepted = [secret.encode()] + (
            [previous_secret.encode()] if previous_secret else []
        )

    def verify_secret(self, telegram_secret_token: str, bot: Bot) -> bool:
        """Constant-time check against all accepted secrets."""
        given = telegram_secret_token.encode()
        ok = False
        for s in self._accepted:  # no early exit
            ok |= compare_digest(given, s)
        return ok
