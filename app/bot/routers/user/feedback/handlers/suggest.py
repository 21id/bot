from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.feedback import keyboards as feedback_kb
from app.bot.routers.user.feedback.callback import SkipNote, StartSuggest
from app.bot.routers.user.feedback.delivery import admin_i18n
from app.bot.routers.user.feedback.router import student
from app.bot.routers.user.feedback.states import SuggestStates
from app.domain.community.suggestions import (
    NOTE_LIMIT,
    TITLE_LIMIT,
    Suggestions,
    parse_link,
)
from app.domain.user.user import User

import sentry_sdk
from aiogram import Bot, F
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, StateFilter
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message


@student.message(Command("suggest"))
@student.callback_query(StartSuggest.filter())
async def start_suggest(
    request: Message | CallbackQuery,
    container: Container,
    state: FSMContext,
    i18n: I18nContext,
    db_user: User | None = None,
) -> None:
    """Ask for the community title."""
    message = request
    if isinstance(request, CallbackQuery):
        await request.answer()
        message = request.message

    if not db_user or not db_user.is_verified:
        await message.answer(i18n.get("suggest-register-first"))
        return
    if await Suggestions(container.mongo.db).limit_reached(db_user.id):
        await message.answer(i18n.get("suggest-limit"))
        return

    await state.set_state(SuggestStates.title)
    await message.answer(
        i18n.get("suggest-title-prompt"), reply_markup=feedback_kb.cancel(i18n)
    )


@student.message(StateFilter(SuggestStates.title), F.text & ~F.text.startswith("/"))
async def title(message: Message, state: FSMContext, i18n: I18nContext) -> None:
    """Remember the title and ask for the link."""
    title_ = message.text.strip()
    if not title_ or len(title_) > TITLE_LIMIT:
        await message.answer(i18n.get("suggest-title-invalid", limit=TITLE_LIMIT))
        return

    await state.update_data(suggest_title=title_)
    await state.set_state(SuggestStates.link)
    await message.answer(
        i18n.get("suggest-link-prompt"), reply_markup=feedback_kb.cancel(i18n)
    )


@student.message(StateFilter(SuggestStates.link), F.text & ~F.text.startswith("/"))
async def link(
    message: Message, container: Container, state: FSMContext, i18n: I18nContext
) -> None:
    """Validate the link and ask for the note."""
    link_ = parse_link(message.text)
    if not link_:
        await message.answer(i18n.get("suggest-link-invalid"))
        return
    if await Suggestions(container.mongo.db).duplicate(link_):
        await message.answer(i18n.get("suggest-duplicate"))
        return

    await state.update_data(suggest_link=link_)
    await state.set_state(SuggestStates.note)
    await message.answer(
        i18n.get("suggest-note-prompt"), reply_markup=feedback_kb.note(i18n)
    )


@student.message(StateFilter(SuggestStates.note), F.text & ~F.text.startswith("/"))
@student.callback_query(StateFilter(SuggestStates.note), SkipNote.filter())
async def note(
    request: Message | CallbackQuery,
    container: Container,
    state: FSMContext,
    bot: Bot,
    i18n: I18nContext,
    db_user: User | None = None,
) -> None:
    """Save the suggestion and show it to the administrator."""
    note_ = ""
    message = request
    if isinstance(request, CallbackQuery):
        await request.answer()
        message = request.message
    else:
        note_ = request.text.strip()

    if not db_user or not db_user.is_verified:
        await state.set_state(None)
        await message.answer(i18n.get("suggest-register-first"))
        return
    if len(note_) > NOTE_LIMIT:
        await message.answer(i18n.get("suggest-note-too-long", limit=NOTE_LIMIT))
        return

    data = await state.get_data()
    await state.set_state(None)
    suggestions = Suggestions(container.mongo.db)
    if await suggestions.limit_reached(db_user.id):
        await message.answer(i18n.get("suggest-limit"))
        return
    if await suggestions.duplicate(data["suggest_link"]):
        await message.answer(i18n.get("suggest-duplicate"))
        return

    row = await suggestions.add(
        db_user.id, data["suggest_title"], data["suggest_link"], note_
    )
    await message.answer(i18n.get("suggest-sent"), reply_markup=feedback_kb.back(i18n))

    admin_texts = await admin_i18n(container)
    try:
        await bot.send_message(
            container.admin_id,
            admin_texts.get(
                "admin-suggest-new",
                author=db_user.nickname,
                title=row["title"],
                link=row["link"],
                note=row["note"] or "—",
            ),
            reply_markup=feedback_kb.review(admin_texts, row["_id"]),
        )
    except TelegramAPIError as e:
        # Still listed for review in the web admin
        sentry_sdk.capture_exception(e)
