"""Drive the real dispatcher with updates; only the Telegram Bot API is faked."""

from datetime import UTC, datetime
from itertools import count
from typing import Any

from app.bootstrap import Container
from app.bot.i18n.middleware import I18nMiddleware
from app.bot.middlewares.error_handler import ErrorMiddleware
from app.bot.routers import register_handlers
from app.bot.routers.admin.router import router as admin_router
from app.bot.routers.user.feedback.router import router as feedback_router
from app.domain.campus.campus import Campus
from app.domain.user.user import User

from aiogram import Bot, Dispatcher
from aiogram.client.session.base import BaseSession
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import SimpleEventIsolation
from aiogram.fsm.storage.redis import RedisStorage
from aiogram.methods import TelegramMethod
from aiogram.types import (
    ChatFullInfo,
    ChatInviteLink,
    ChatMemberAdministrator,
    ChatMemberLeft,
    ChatMemberMember,
    ChatMemberOwner,
    ChatMemberRestricted,
    File,
    Message,
    Update,
    User as TelegramUser,
)

BOT_ID = 42
BOT_USERNAME = "id21_bot"
GROUP = -100500

_dispatcher: Dispatcher | None = None


def dispatcher(container: Container) -> Dispatcher:
    """The production router tree; aiogram lets a router be attached only once."""
    global _dispatcher
    if _dispatcher is None:
        # Unit tests may have attached these two to a dispatcher of their own
        for router in (admin_router, feedback_router):
            router._parent_router = None
        _dispatcher = Dispatcher()
        _dispatcher.update.middleware(ErrorMiddleware(admin_id=container.admin_id))
        _dispatcher.update.middleware(I18nMiddleware(container.i18n_core))
        register_handlers(_dispatcher)
        for router in (admin_router, feedback_router):
            router._parent_router = None
    return _dispatcher


def person(user_id: int, username: str | None = None, **extra: Any) -> TelegramUser:
    is_bot = extra.pop("is_bot", user_id == BOT_ID)
    return TelegramUser(
        id=user_id, is_bot=is_bot, first_name="N", username=username, **extra
    )


def owner(user_id: int) -> ChatMemberOwner:
    return ChatMemberOwner(user=person(user_id), is_anonymous=False)


def administrator(user_id: int, **rights: bool) -> ChatMemberAdministrator:
    names = (
        name
        for name in ChatMemberAdministrator.model_fields
        if name.startswith("can_") or name == "is_anonymous"
    )
    fields = {name: False for name in names} | rights
    return ChatMemberAdministrator(user=person(user_id), **fields)


def member(user_id: int) -> ChatMemberMember:
    return ChatMemberMember(user=person(user_id))


def left(user_id: int) -> ChatMemberLeft:
    return ChatMemberLeft(user=person(user_id))


def restricted(user_id: int, **rights: bool) -> ChatMemberRestricted:
    names = (
        name
        for name in ChatMemberRestricted.model_fields
        if name.startswith("can_") or name == "is_member"
    )
    fields = {name: False for name in names} | rights
    return ChatMemberRestricted(user=person(user_id), until_date=0, **fields)


class Session(BaseSession):
    """Record every Bot API call and answer like Telegram would."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[TelegramMethod] = []
        self.members: dict[int, Any] = {}
        self.admins: list[Any] = []
        self.chats: dict[int, str] = {}
        self.file = b""
        # method name -> exception class, or a predicate returning one
        self.errors: dict[str, Any] = {}
        self._ids = count(1000)

    async def close(self) -> None:
        pass

    async def stream_content(self, *args: Any, **kwargs: Any):
        yield self.file

    async def make_request(self, bot: Bot, method: TelegramMethod, timeout=None) -> Any:
        self.calls.append(method)
        name = type(method).__name__
        error = self.errors.get(name)
        if error is not None and not isinstance(error, type):
            error = error(method)
        if error is not None:
            if error in (TelegramBadRequest, TelegramForbiddenError):
                raise error(method=method, message="refused")
            raise error
        return self._result(bot, method, name)

    def _result(self, bot: Bot, method: Any, name: str) -> Any:
        match name:
            case "GetMe":
                return person(BOT_ID, BOT_USERNAME)
            case "GetChatMember":
                return self.members.get(method.user_id) or member(method.user_id)
            case "GetChatAdministrators":
                return self.admins
            case "GetChat":
                kind = self.chats.get(method.chat_id, "supergroup")
                return ChatFullInfo(
                    id=method.chat_id,
                    type=kind,
                    title="Picked",
                    accent_color_id=0,
                    max_reaction_count=0,
                    accepted_gift_types={
                        "unlimited_gifts": False,
                        "limited_gifts": False,
                        "unique_gifts": False,
                        "premium_subscription": False,
                        "gifts_from_channels": False,
                    },
                )
            case "CreateChatInviteLink":
                return ChatInviteLink(
                    invite_link=f"https://t.me/+invite{next(self._ids):016d}",
                    creator=person(BOT_ID),
                    creates_join_request=True,
                    is_primary=False,
                    is_revoked=False,
                )
            case "GetFile":
                return File(file_id="f", file_unique_id="u", file_path="p")
        if name.startswith(("Send", "Edit", "Forward", "Copy")):
            chat_id = getattr(method, "chat_id", None) or 1
            return Message(
                message_id=next(self._ids),
                date=datetime.now(UTC),
                chat={"id": chat_id, "type": "private" if chat_id > 0 else "group"},
                text=getattr(method, "text", None),
            ).as_(bot)
        return True


class Telegram:
    """One bot plus helpers to send it updates and read what it did."""

    def __init__(self, container: Container) -> None:
        self.container = container
        self.session = Session()
        self.bot = Bot(token=f"{BOT_ID}:test", session=self.session)
        self.dp = dispatcher(container)
        storage = RedisStorage(redis=container.redis)
        self.dp.fsm.storage = storage
        self.dp.fsm.events_isolation = SimpleEventIsolation()
        self.storage = storage
        self._ids = count(1)

    def text(self, key: str, locale: str = "en", **params: Any) -> str:
        return self.container.i18n_core.get_context(locale).get(key, **params)

    def state(self, user_id: int, chat_id: int | None = None):
        from aiogram.fsm.context import FSMContext

        key = StorageKey(bot_id=BOT_ID, chat_id=chat_id or user_id, user_id=user_id)
        return FSMContext(storage=self.storage, key=key)

    async def feed(self, expect_error: bool = False, **event: Any) -> list:
        """Process one update and return the Bot API calls it caused."""
        start = len(self.session.calls)
        update = Update(update_id=next(self._ids), **event)
        await self.dp.feed_update(self.bot, update, container=self.container)
        calls = self.session.calls[start:]
        reports = [
            c.text
            for c in calls
            if getattr(c, "chat_id", None) == self.container.admin_id
            and "\nhandler: " in (getattr(c, "text", None) or "")
        ]
        assert bool(reports) is expect_error, reports
        return calls

    def _message(
        self, user_id: int, chat_id: int | None, fields: dict[str, Any]
    ) -> dict[str, Any]:
        chat_id = chat_id or user_id
        data: dict[str, Any] = {
            "message_id": next(self._ids),
            "date": datetime.now(UTC),
            "chat": {
                "id": chat_id,
                "type": "private" if chat_id > 0 else "supergroup",
                "title": None if chat_id > 0 else "Group",
            },
            "from": person(user_id, fields.pop("username", None)),
        }
        text = fields.get("text")
        if text and text.startswith("/"):
            data["entities"] = [
                {"type": "bot_command", "offset": 0, "length": len(text.split()[0])}
            ]
        return data | fields

    async def send(
        self,
        user_id: int,
        text: str | None = None,
        chat_id: int | None = None,
        expect_error: bool = False,
        **fields: Any,
    ) -> list:
        if text is not None:
            fields["text"] = text
        message = self._message(user_id, chat_id, fields)
        return await self.feed(expect_error, message=message)

    async def press(
        self,
        user_id: int,
        data: Any,
        chat_id: int | None = None,
        expect_error: bool = False,
    ) -> list:
        packed = data if isinstance(data, str) else data.pack()
        message = self._message(user_id, chat_id, {"text": "menu"})
        message["from"] = person(BOT_ID)
        query = {
            "id": str(next(self._ids)),
            "from": person(user_id),
            "chat_instance": "c",
            "data": packed,
            "message": message,
        }
        return await self.feed(expect_error, callback_query=query)

    async def student(self, telegram_id: int | None, nickname: str, **fields) -> User:
        """Store a verified student."""
        values = {
            "nickname": nickname,
            "wave_name": "24_03_TAS",
            "parallel": "Core program",
            "campus": Campus(uuid="c-uuid", short_name="TAS"),
            "is_verified": True,
            "telegram_id": telegram_id,
        } | fields
        await self.container.user_service.upsert(User(**values))
        stored = await self.container.user_service.get_by_nickname(nickname)
        assert stored
        return stored


def sent(calls: list, chat_id: int | None = None) -> list[str]:
    """Texts the bot sent or edited, optionally to one chat only."""
    return [
        c.text
        for c in calls
        if getattr(c, "text", None)
        and type(c).__name__ in ("SendMessage", "EditMessageText")
        and (chat_id is None or c.chat_id == chat_id)
    ]


def named(calls: list, name: str) -> list:
    return [c for c in calls if type(c).__name__ == name]
