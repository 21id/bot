"""/roomqr: a short-lived personal QR for room cameras, issued by the web app.

The sender is the trusted Telegram user. The code, its image and the service token
are never logged or stored; the QR is rendered in memory and deletes itself.
"""

import asyncio
import os
import re

import aiohttp
import cv2
import numpy as np
from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import BufferedInputFile, Message

from app.bootstrap import Container
from app.bot.i18n.core import I18nContext

router = Router(name="room_qr")
PRIVATE = F.chat.type == "private"
CODE = re.compile(r"^21room:[A-Za-z0-9_-]{43}$")
COOLDOWN = 5.0
_last: dict[int, float] = {}
_tasks: set[asyncio.Task] = set()

TEXTS = {
    "en": {
        "caption": (
            "Show this QR to the room camera. It works once and expires in {s} s; "
            "the message will be deleted."
        ),
        "denied": "Room QR is available to verified students only.",
        "failed": "Could not create a room QR right now. Try again later.",
        "wait": "Please wait a few seconds.",
    },
    "ru": {
        "caption": (
            "Покажите этот QR камере комнаты. Он одноразовый и действует {s} с; "
            "сообщение будет удалено."
        ),
        "denied": "QR для комнат доступен только верифицированным студентам.",
        "failed": "Сейчас не удалось создать QR. Попробуйте позже.",
        "wait": "Подождите несколько секунд.",
    },
    "uz": {
        "caption": (
            "Bu QR kodni xona kamerasiga ko'rsating. U bir marta ishlaydi va "
            "{s} soniyada tugaydi; xabar o'chiriladi."
        ),
        "denied": "Xona QR kodi faqat tasdiqlangan talabalar uchun.",
        "failed": "Hozir QR yaratib bo'lmadi. Keyinroq urinib ko'ring.",
        "wait": "Bir necha soniya kuting.",
    },
    "uz_new": {
        "caption": (
            "Bu QR kodni xona kamerasiga körsating. U bir marta işlaydi va "
            "{s} soniyada tugaydi; xabar öçiriladi."
        ),
        "denied": "Xona QR kodi faqat tasdiqlangan talabalar uçun.",
        "failed": "Hozir QR yaratib bölmadi. Keyinroq urinib köring.",
        "wait": "Bir neça soniya kuting.",
    },
    "tg": {
        "caption": (
            "Ин QR-ро ба камераи ҳуҷра нишон диҳед. Он як бор кор мекунад ва "
            "пас аз {s} сония тамом мешавад; паём нест карда мешавад."
        ),
        "denied": "QR-и ҳуҷра танҳо барои донишҷӯёни тасдиқшуда аст.",
        "failed": "Ҳоло QR сохта нашуд. Баъдтар кӯшиш кунед.",
        "wait": "Якчанд сония интизор шавед.",
    },
}


def text(i18n: I18nContext, key: str, **kw: object) -> str:
    """Format the room QR message in the sender's locale."""
    table = TEXTS.get(str(i18n.locale), TEXTS["en"])
    return table[key].format(**kw)


class Unavailable(Exception):
    """Not configured, not eligible or the web app failed."""


async def issue_code(telegram_id: int) -> tuple[str, int]:
    """Ask the web app for a personal code; fail closed on any irregularity."""
    origin = os.environ.get("ROOM_IDENTITY_URL", "").rstrip("/")
    token = os.environ.get("ROOM_BOT_TOKEN", "")
    if len(token) < 32 or not origin.startswith(
        ("https://", "http://localhost", "http://127.0.0.1")
    ):
        raise Unavailable
    timeout = aiohttp.ClientTimeout(total=6)
    try:
        async with aiohttp.ClientSession(timeout=timeout) as http:
            async with http.post(
                origin + "/api/room-identity/issue",
                json={"telegram_id": telegram_id},
                headers={"Authorization": "Bearer " + token},
                allow_redirects=False,
            ) as response:
                if response.status != 200:
                    raise Unavailable
                data = await response.json(content_type=None)
    except aiohttp.ClientError, TimeoutError, ValueError:
        raise Unavailable from None
    code = data.get("code") if isinstance(data, dict) else None
    ttl = data.get("expires_in") if isinstance(data, dict) else None
    if (
        not isinstance(code, str)
        or not CODE.match(code)
        or type(ttl) is not int
        or not 1 <= ttl <= 120
    ):
        raise Unavailable
    return code, ttl


def render(code: str) -> bytes:
    """PNG bytes of the QR, built in memory."""
    image = cv2.QRCodeEncoder.create().encode(code)
    image = cv2.resize(image, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)
    image = cv2.copyMakeBorder(image, 48, 48, 48, 48, cv2.BORDER_CONSTANT, value=255)
    ok, png = cv2.imencode(".png", np.ascontiguousarray(image))
    if not ok:
        raise Unavailable
    return png.tobytes()


async def _expire(message: Message, delay: float) -> None:
    await asyncio.sleep(delay)
    try:
        await message.delete()
    except Exception:  # already deleted or too old: nothing else to do
        pass


@router.message(PRIVATE, Command("roomqr"))
async def room_qr(message: Message, container: Container, i18n: I18nContext) -> None:
    """Send verified students a protected, short-lived room QR."""
    sender = message.from_user
    if sender is None or sender.is_bot:
        return
    loop_time = asyncio.get_running_loop().time()
    if loop_time - _last.get(sender.id, -COOLDOWN) < COOLDOWN:
        await message.answer(text(i18n, "wait"))
        return
    _last[sender.id] = loop_time
    user = await container.user_service.get_by_telegram_id(sender.id)
    if user is None or user.is_verified is not True:
        await message.answer(text(i18n, "denied"))
        return
    try:
        code, ttl = await issue_code(sender.id)
        photo = BufferedInputFile(render(code), filename="room-qr.png")
    except Unavailable:
        await message.answer(text(i18n, "failed"))
        return
    sent = await message.answer_photo(
        photo, caption=text(i18n, "caption", s=ttl), protect_content=True
    )
    task = asyncio.create_task(_expire(sent, ttl))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
