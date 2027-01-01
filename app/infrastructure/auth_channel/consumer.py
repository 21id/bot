import asyncio
import json
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import sentry_sdk

from app.bot.i18n.core import I18nContext
from app.bootstrap import Container
from app.bot.routers.user.auth_approve.keyboard import push as push_kb
from app.domain.auth_request.models import (
    AuthOutcome,
    AuthRequest,
    AuthRequestType,
)
from app.domain.auth_request.signing import verify
from app.domain.user.user import is_staff_handle
from app.infrastructure.auth_channel.channel import (
    GROUP,
    REQUESTS_STREAM,
    done_key,
    push_key,
    sent_key,
)

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiosmtplib import SMTPException
from pydantic import ValidationError
from redis.exceptions import ResponseError

READ_BLOCK_MS = 2000
# No daylight saving there, so no zone database is needed
UZBEKISTAN = timezone(timedelta(hours=5))


class AuthRequestConsumer:
    """Consumes auth-api requests and delivers them to students."""

    consumer_name = "bot-1"

    def __init__(self, container: Container, bot: Bot) -> None:
        """Initialize consumer."""
        self.container = container
        self.bot = bot
        self._expiry_tasks: set[asyncio.Task[None]] = set()

    async def run(self) -> None:
        """Read the stream until cancelled."""
        try:
            while True:
                try:
                    # Re-ensured each pass: survives a Redis flush (NOGROUP)
                    await self._ensure_group()
                    await self._read_batch()
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    sentry_sdk.capture_exception(e)
                    await asyncio.sleep(2)
        finally:
            for task in self._expiry_tasks:
                task.cancel()

    async def _ensure_group(self) -> None:
        """Create the consumer group; an existing group is fine."""
        try:
            await self.container.redis.xgroup_create(
                REQUESTS_STREAM, GROUP, id="$", mkstream=True
            )
        except ResponseError as e:
            if "BUSYGROUP" not in str(e):
                raise

    async def _read_batch(self) -> None:
        """Read and process one batch of stream entries."""
        # redis-py return type is a RESP2/RESP3 union; RESP2 list shape here
        entries: Any = await self.container.redis.xreadgroup(
            GROUP,
            self.consumer_name,
            {REQUESTS_STREAM: ">"},
            count=10,
            # Below redis-py's 5 s socket timeout: a timed-out read can lose a request
            block=READ_BLOCK_MS,
        )
        for _, messages in entries:
            for message_id, fields in messages:
                await self._process(message_id, fields)

    async def _process(self, message_id: str, fields: dict[str, Any]) -> None:
        """Handle one stream entry and always XACK it."""
        try:
            await self.handle(fields.get("data", ""))
        except Exception as e:
            sentry_sdk.capture_exception(e)
        await self.container.redis.xack(REQUESTS_STREAM, GROUP, message_id)

    def _parse(self, raw: str, now: float) -> AuthRequest | None:
        """Verify and parse a raw message; None if it must be dropped."""
        try:
            payload = json.loads(raw)
            if not isinstance(payload, dict):
                raise ValueError("payload is not an object")
        except ValueError:
            sentry_sdk.add_breadcrumb(message="auth request: bad JSON", level="warning")
            return None

        if not verify(payload, self.container.auth_channel.secret):
            sentry_sdk.add_breadcrumb(message="auth request: bad sig", level="warning")
            return None

        try:
            request = AuthRequest.model_validate(payload)
        except ValidationError:
            sentry_sdk.add_breadcrumb(message="auth request: invalid", level="warning")
            return None

        supported = request.v == 1 or (
            request.v == 2 and request.type == AuthRequestType.PUSH_APPROVE
        )
        if not supported or request.expires_at <= now:
            sentry_sdk.add_breadcrumb(
                message="auth request: expired or unknown version", level="warning"
            )
            return None
        return request

    async def handle(self, raw: str, now: float | None = None) -> bool:
        """Verify, parse and dispatch a raw message; False if it was dropped."""
        now = time.time() if now is None else now
        request = self._parse(raw, now)
        if request is None:
            return False

        # Redelivery protection: never DM the same request twice
        ttl = max(1, int(request.expires_at - now))
        first = await self.container.redis.set(
            sent_key(request.attempt_id, request.type.value), 1, nx=True, ex=ttl
        )
        if not first:
            return False

        attempt = await self.container.communities.get_auth_attempt(request.attempt_id)
        if attempt and (
            attempt.get("status") != "pending"
            or attempt["user_id"] != request.user_id
            or await self.container.communities.student_cancelled(
                request.user_id, "auth", attempt["created_at"]
            )
        ):
            return False

        user = None
        if request.telegram_id is not None:
            user = await self.container.user_service.get_by_telegram_id(
                request.telegram_id
            )
        locale = request.locale or (user.language if user else None) or ""
        i18n = self.container.i18n_core.get_context(locale or "en")

        try:
            await self._dispatch(request, i18n, ttl)
        except Exception:
            # Let the web page offer a fallback now instead of timing out
            await self.container.auth_channel.emit(
                request.attempt_id, AuthOutcome.DELIVERY_FAILED
            )
            raise
        return True

    async def _dispatch(
        self, request: AuthRequest, i18n: I18nContext, ttl: int
    ) -> None:
        """Route a verified request to its delivery method."""
        by_email = (
            request.channel == "email" and request.type != AuthRequestType.PUSH_APPROVE
        )
        if by_email and not is_staff_handle(request.login):
            await self._otp_email(request, i18n)
        elif by_email or request.telegram_id is None:
            # Staff have no school mailbox; without Telegram there is nowhere to send
            await self.container.auth_channel.emit(
                request.attempt_id, AuthOutcome.DELIVERY_FAILED
            )
        elif request.type == AuthRequestType.PUSH_APPROVE:
            await self._push(request, i18n, ttl, request.telegram_id)
        else:
            await self._otp_telegram(request, i18n, request.telegram_id)

    async def _push(
        self, request: AuthRequest, i18n: I18nContext, ttl: int, telegram_id: int
    ) -> None:
        """Send the number-match approval message."""
        text = self._push_text(request, i18n)
        try:
            message = await self.bot.send_message(
                telegram_id,
                text=text,
                reply_markup=push_kb.get(i18n, request.attempt_id, request.numbers),
            )
        except TelegramAPIError as e:
            sentry_sdk.capture_exception(e)
            await self.container.auth_channel.emit(
                request.attempt_id, AuthOutcome.DELIVERY_FAILED
            )
            await self.container.communities.log_student_event(
                request.user_id,
                (
                    "auth_push"
                    if request.type == AuthRequestType.PUSH_APPROVE
                    else "auth_otp"
                ),
                "delivery_failed",
            )
            return

        await self.container.communities.log_student_event(
            request.user_id, "auth_push", "delivered"
        )
        await self.container.redis.set(
            push_key(request.attempt_id),
            json.dumps(
                {
                    "tg": telegram_id,
                    "subject": request.user_id,
                    "numbers": request.numbers,
                    "client": request.client_name,
                    "action": self._action_key(request) if request.action else "",
                    "v": request.v,
                    "mode": request.consent_mode,
                    "scopes": [
                        {"id": scope.id, "title": scope.title}
                        for scope in request.scopes
                    ],
                }
            ),
            ex=ttl,
        )
        task = asyncio.create_task(
            self._expire(request, message.message_id, i18n, ttl, telegram_id)
        )
        self._expiry_tasks.add(task)
        task.add_done_callback(self._expiry_tasks.discard)

    def _push_text(self, request: AuthRequest, i18n: I18nContext) -> str:
        """Describe who asks, from where and for what."""
        if request.action:
            return i18n.get(
                "auth-confirm-text",
                action=i18n.get(self._action_key(request)),
                device=request.device or request.device_hint or "—",
                place=", ".join(filter(None, (request.city, request.country))) or "—",
                ip=request.ip or "—",
                time=self._asked_at(request),
            )
        domain = f" ({request.client_domain})" if request.client_domain else ""
        if request.v == 1:
            return i18n.get(
                "auth-push-text",
                client_name=request.client_name,
                client_domain=domain,
                device=request.device_hint or "—",
            )
        extra = ""
        if request.app and not request.app.reviewed:
            extra += "\n" + i18n.get("auth-push-unreviewed")
        if request.scopes:
            extra += i18n.get(
                "auth-push-permissions",
                list="\n".join(f"• {scope.title}" for scope in request.scopes),
            )
        return i18n.get(
            "auth-push-text-v2",
            client_name=request.client_name,
            client_domain=domain,
            device=request.device or request.device_hint or "—",
            place=", ".join(filter(None, (request.city, request.country))) or "—",
            ip=request.ip or "—",
            extra=extra,
        )

    @staticmethod
    def _action_key(request: AuthRequest) -> str:
        """Name the text that says what is being approved."""
        return f"auth-action-{request.action.replace('_', '-')}"

    @staticmethod
    def _asked_at(request: AuthRequest) -> str:
        """When it was asked, for a message the student may open later."""
        return f"{datetime.now(UZBEKISTAN):%H:%M} (UTC+5)"

    async def _expire(
        self,
        request: AuthRequest,
        message_id: int,
        i18n: I18nContext,
        ttl: int,
        telegram_id: int,
    ) -> None:
        """Edit the push message into the expired state if nobody answered."""
        await asyncio.sleep(ttl)
        first = await self.container.redis.set(
            done_key(request.attempt_id), "expired", nx=True, ex=ttl
        )
        if not first:
            return
        try:
            await self.bot.edit_message_text(
                chat_id=telegram_id,
                message_id=message_id,
                text=(
                    i18n.get(
                        "auth-confirm-expired",
                        action=i18n.get(self._action_key(request)),
                    )
                    if request.action
                    else i18n.get("auth-push-expired", client_name=request.client_name)
                ),
                reply_markup=None,
            )
        except TelegramAPIError as e:
            sentry_sdk.capture_exception(e)

    async def _otp_telegram(
        self, request: AuthRequest, i18n: I18nContext, telegram_id: int
    ) -> None:
        """DM the code, report delivery."""
        try:
            await self.bot.send_message(
                telegram_id,
                text=(
                    i18n.get(
                        "auth-confirm-code",
                        action=i18n.get(self._action_key(request)),
                        device=request.device_hint or "—",
                        time=self._asked_at(request),
                        code=request.code,
                    )
                    if request.action
                    else i18n.get(
                        "auth-otp-text",
                        client_name=request.client_name,
                        code=request.code,
                    )
                ),
            )
        except TelegramAPIError as e:
            sentry_sdk.capture_exception(e)
            await self.container.auth_channel.emit(
                request.attempt_id, AuthOutcome.DELIVERY_FAILED
            )
            await self.container.communities.log_student_event(
                request.user_id,
                (
                    "auth_push"
                    if request.type == AuthRequestType.PUSH_APPROVE
                    else "auth_otp"
                ),
                "delivery_failed",
            )
            return
        await self.container.auth_channel.emit(
            request.attempt_id, AuthOutcome.DELIVERED
        )

    async def _otp_email(self, request: AuthRequest, i18n: I18nContext) -> None:
        """E-mail the code to the School 21 address, report delivery."""
        try:
            is_sent = await self.container.mail_client.send_from_template(
                to=f"{request.login}@student.21-school.ru",
                subject=i18n.get(
                    "auth-otp-email-subject", client_name=request.client_name
                ),
                template_name="auth_otp.html",
                context={
                    "lang": i18n.locale,
                    "username": request.login,
                    "code": request.code,
                    "title": i18n.get("auth-otp-email-title", username=request.login),
                    "body": i18n.get(
                        "auth-otp-email-body", client_name=request.client_name
                    ),
                    "warning": i18n.get("auth-otp-email-warning"),
                },
            )
        except (SMTPException, ValueError) as e:
            sentry_sdk.capture_exception(e)
            is_sent = False
        outcome = AuthOutcome.DELIVERED if is_sent else AuthOutcome.DELIVERY_FAILED
        await self.container.auth_channel.emit(request.attempt_id, outcome)
        await self.container.communities.log_student_event(
            request.user_id,
            "auth_otp",
            "delivered_email" if is_sent else "delivery_failed",
        )
