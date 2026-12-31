from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.web_signin.callback import (
    WebSignInAnswer,
    WebSignInDeny,
)
from app.bot.routers.user.web_signin.keyboard import answer as answer_kb
from app.bot.routers.user.web_signin.router import router
from app.bot.routers.user.web_signin.states import WebSignInStates
from app.domain.user.user import User

from aiogram import F
from aiogram.exceptions import TelegramForbiddenError
from aiogram.filters import CommandObject, CommandStart, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from aiogram.types import User as TelegramUser

# Requests one Telegram account may open in ten minutes
OPENS = 10


def _i18n(
    container: Container,
    i18n: I18nContext,
    db_user: User | None,
    person: TelegramUser,
) -> I18nContext:
    """Use the app's language before the student has chosen one."""
    code = person.language_code
    if db_user is None and code in container.i18n_core.available_locales:
        chosen: I18nContext = container.i18n_core.get_context(code)
        return chosen
    return i18n


@router.message(CommandStart(deep_link=True, magic=F.args.startswith("si_")))
async def open_request(
    message: Message,
    command: CommandObject,
    container: Container,
    i18n: I18nContext,
    db_user: User | None = None,
) -> None:
    """Show what a portal sign-in asks for and ask to confirm it."""
    person = message.from_user
    if person is None or command.args is None:
        return
    i18n = _i18n(container, i18n, db_user, person)

    key = f"rl:web-signin:{person.id}"
    await container.redis.set(key, 0, nx=True, ex=600)
    if await container.redis.incr(key) > OPENS:
        seconds = await container.redis.ttl(key)
        await message.answer(i18n.get("rate-limited", seconds=seconds))
        return

    row = await container.web_signins.claim(command.args, person.id, person.username)
    if not row:
        await message.answer(i18n.get("web-signin-unavailable"))
        return

    if db_user and db_user.nickname:
        shared = i18n.get("web-signin-sends", nickname=db_user.nickname)
    else:
        shared = i18n.get("web-signin-sends-telegram")
    asked = i18n.get(
        "web-signin-request", app=row["app"] or "21ID", device=row["origin"]
    )
    if row["place"]:
        asked += "\n" + i18n.get("web-signin-place", place=row["place"])
    try:
        await message.answer(
            f"{asked}\n\n{shared}\n\n{i18n.get('web-signin-press')}",
            reply_markup=answer_kb.get(i18n, row["_id"], row["choices"]),
            parse_mode=None,
        )
    except TelegramForbiddenError:
        await container.web_signins.move(
            row["_id"], person.id, "opened", {"state": "blocked"}
        )


@router.callback_query(WebSignInAnswer.filter())
async def answer_request(
    callback: CallbackQuery,
    callback_data: WebSignInAnswer,
    container: Container,
    state: FSMContext,
    i18n: I18nContext,
    db_user: User | None = None,
) -> None:
    """Confirm with the number the page shows, or refuse."""
    if not isinstance(callback.message, Message):
        return
    person = callback.from_user
    i18n = _i18n(container, i18n, db_user, person)
    signins = container.web_signins
    key = callback_data.key
    row = await signins.rows.find_one({"_id": key, "telegram_id": person.id})

    confirmed = False
    if row and callback_data.pick != row["number"]:
        refused = await signins.move(key, person.id, "opened", {"state": "refused"})
        text = i18n.get("web-signin-refused" if refused else "web-signin-unavailable")
    else:
        # An account, a record made from a public chat or a registration left half-way
        student = await state.get_value("student") or {}
        nickname = db_user.nickname if db_user else student.get("login")
        if nickname:
            registered = bool(db_user and db_user.is_verified)
            confirmed = await signins.confirm(
                key, person.id, "opened", nickname, registered
            )
            text = i18n.get(
                "web-signin-continue" if confirmed else "web-signin-unavailable"
            )
        elif await signins.move(
            key, person.id, "opened", {"state": "nickname", "asked": True}
        ):
            await state.set_state(WebSignInStates.nickname)
            await state.update_data(web_signin=key)
            text = i18n.get("web-signin-nickname")
        else:
            text = i18n.get("web-signin-unavailable")

    await callback.answer()
    await callback.message.edit_text(
        text,
        parse_mode=None,
        reply_markup=answer_kb.deny(i18n, key) if confirmed else None,
    )


@router.callback_query(WebSignInDeny.filter())
async def deny_request(
    callback: CallbackQuery,
    callback_data: WebSignInDeny,
    container: Container,
    i18n: I18nContext,
    db_user: User | None = None,
) -> None:
    """End the request and whatever it signed in, after one confirmation."""
    if not isinstance(callback.message, Message):
        return
    person = callback.from_user
    i18n = _i18n(container, i18n, db_user, person)
    signins = container.web_signins
    key = callback_data.key
    markup = None
    if not await signins.rows.find_one({"_id": key, "telegram_id": person.id}):
        text = "web-signin-unavailable"
    elif callback_data.sure == 0:
        text, markup = "web-signin-not-me-ask", answer_kb.deny_sure(i18n, key)
    elif callback_data.sure == 2:
        text, markup = "web-signin-continue", answer_kb.deny(i18n, key)
    else:
        outcome = await signins.deny(key, person.id, i18n.locale)
        text = {
            "undoing": "web-signin-undoing",
            "ended": "web-signin-denied",
            "handling": "web-signin-handling",
            None: "web-signin-unavailable",
        }[outcome]
    await callback.answer()
    await callback.message.edit_text(i18n.get(text), reply_markup=markup)


@router.message(StateFilter(WebSignInStates.nickname), ~F.text.startswith("/"))
async def nickname(
    message: Message,
    container: Container,
    state: FSMContext,
    i18n: I18nContext,
    db_user: User | None = None,
) -> None:
    """Take the typed nickname as a claim; the page proves it by school email."""
    person = message.from_user
    if person is None:
        return
    i18n = _i18n(container, i18n, db_user, person)
    text = (message.text or "").strip()
    if not (text.isascii() and text.isalpha() and len(text) <= 8):
        await message.answer(i18n.get("nickname-invalid"))
        return
    key = await state.get_value("web_signin")
    done = await container.web_signins.confirm(str(key), person.id, "nickname", text)
    await state.set_state(None)
    await message.answer(
        i18n.get("web-signin-continue" if done else "web-signin-unavailable"),
        reply_markup=answer_kb.deny(i18n, str(key)) if done else None,
    )
