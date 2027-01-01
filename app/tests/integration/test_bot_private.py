"""Private-chat features: migration, administration, feedback, search and sign-in."""

from datetime import UTC, datetime, timedelta

from app.bot.routers.admin.callback import (
    AddChat,
    AdminMenu,
    ChatPage,
    RemoveChat,
    SelectChat,
)
from app.bot.routers.user.feedback.callback import (
    CancelFeedback,
    HelpReply,
    ReviewSuggestion,
    SkipNote,
    StartHelp,
    StartSuggest,
)
from app.bot.routers.user.feedback.delivery import send_result
from app.bot.routers.user.feedback.worker import drain
from app.bot.routers.user.invite.callback import InviteStudent
from app.bot.routers.user.language.callback import ChooseLanguage, SetLanguage
from app.bot.routers.user.menu.callback import (
    AccountMigration,
    Menu,
    SetAppNotices,
    SetSharing,
    Settings,
    ToggleSharing,
)
from app.bot.routers.user.migration.callback import MigrateConfirm
from app.bot.routers.user.search.callback import (
    AskStudent,
    DelegatedReply,
    PeerReply,
    SendNotification,
)
from app.bot.routers.user.terminal_scan.callback import TerminalDecision
from app.infrastructure.s21.v1.models.responses.student import ParticipantV1DTO
from app.infrastructure.terminal_login import scan_digest

import pytest
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from bson import ObjectId

from .telegram import BOT_ID, GROUP, left, named, sent

ME, OTHER, NEW, ADMIN = 1001, 2002, 3003, 999


def answers(calls) -> list[str]:
    return [c.text for c in named(calls, "AnswerCallbackQuery")]


def shared(user_id: int, request_id: int = 1) -> dict:
    return {"users_shared": {"request_id": request_id, "users": [{"user_id": user_id}]}}


def school_student(login: str) -> ParticipantV1DTO:
    return ParticipantV1DTO(
        login=login,
        className="24_03_TAS",
        parallelName="Core program",
        status="ACTIVE",
        campus={"id": "c-uuid", "shortName": "TAS"},
    )


@pytest.fixture
async def me(telegram):
    return await telegram.student(ME, "me")


# - - - moving an account to another Telegram account - - -


async def confirm_up_to(telegram, rounds: int):
    await telegram.press(ME, AccountMigration())
    calls = await telegram.send(ME, **shared(NEW))
    assert sent(calls) == [telegram.text("account-migration-confirm-1")]
    for _ in range(rounds):
        calls = await telegram.press(ME, MigrateConfirm(confirmed=True))
    return calls


async def test_three_confirmations_move_the_account(telegram, me, migrated_mongo):
    calls = await confirm_up_to(telegram, 3)

    users = telegram.container.user_service
    assert str((await users.get_by_telegram_id(NEW)).id) == str(me.id)
    assert await users.get_by_telegram_id(ME) is None
    assert sent(calls) == [telegram.text("account-migration-success")]
    pending = await migrated_mongo.db["student_pending_migrations"].find_one()
    assert pending["status"] == "done"


@pytest.mark.parametrize("round_", [0, 1, 2])
async def test_declining_any_round_keeps_the_account(
    telegram, me, migrated_mongo, round_
):
    await confirm_up_to(telegram, round_)

    calls = await telegram.press(ME, MigrateConfirm(confirmed=False))

    assert sent(calls) == [telegram.text("account-migration-cancelled")]
    owner = await telegram.container.user_service.get_by_nickname("me")
    assert owner.telegram_id == ME
    pending = await migrated_mongo.db["student_pending_migrations"].find_one()
    assert pending["status"] == "cancelled"


async def test_target_that_is_taken_or_self_is_refused(telegram, me):
    await telegram.press(ME, AccountMigration())
    calls = await telegram.send(ME, **shared(ME))
    assert sent(calls) == [telegram.text("account-migration-self-error")]
    await telegram.student(OTHER, "other")
    calls = await telegram.send(ME, **shared(OTHER))
    assert sent(calls) == [telegram.text("account-migration-taken")]
    assert await telegram.state(ME).get_state() is None


async def test_target_registering_during_confirmation_blocks_the_move(telegram, me):
    await confirm_up_to(telegram, 2)
    await telegram.student(NEW, "newbie")

    calls = await telegram.press(ME, MigrateConfirm(confirmed=True))

    assert sent(calls) == [telegram.text("account-migration-taken")]
    owner = await telegram.container.user_service.get_by_nickname("me")
    assert owner.telegram_id == ME


async def test_cancellation_from_the_web_stops_the_move(telegram, me, migrated_mongo):
    await confirm_up_to(telegram, 2)
    await migrated_mongo.db["student_cancellations"].insert_one(
        {
            "subject": ObjectId(str(me.id)),
            "kind": "migration",
            "created_at": datetime.now(UTC) + timedelta(seconds=1),
        }
    )

    calls = await telegram.press(ME, MigrateConfirm(confirmed=True))

    assert sent(calls) == [telegram.text("account-migration-cancelled")]
    owner = await telegram.container.user_service.get_by_nickname("me")
    assert owner.telegram_id == ME


async def test_cancel_command_ends_a_migration(telegram, me, migrated_mongo):
    await confirm_up_to(telegram, 1)
    calls = await telegram.send(ME, "/cancel")
    assert sent(calls) == [telegram.text("cancel-success")]
    pending = await migrated_mongo.db["student_pending_migrations"].find_one()
    assert pending["status"] == "cancelled"
    calls = await telegram.send(ME, "/cancel")
    assert sent(calls) == [telegram.text("cancel-nothing")]


# - - - menu, language and settings - - -


async def test_menu_language_and_settings(telegram, me):
    calls = await telegram.send(ME, "/menu")
    assert sent(calls) == [telegram.text("menu-greeting", nickname="me")]
    calls = await telegram.press(ME, Menu())
    assert sent(calls) == [telegram.text("menu-greeting", nickname="me")]

    calls = await telegram.press(ME, ChooseLanguage(back_to="settings"))
    assert sent(calls) == [telegram.text("language-select-text")]
    calls = await telegram.press(ME, SetLanguage(locale="ru", back_to="settings"))
    assert sent(calls) == [telegram.text("settings-text", "ru")]
    stored = await telegram.container.user_service.get_by_telegram_id(ME)
    assert stored.language == "ru"
    calls = await telegram.press(ME, SetLanguage(locale="en"))
    assert sent(calls) == [telegram.text("welcome-text")]

    service = telegram.container.notification_service
    await telegram.press(ME, SetSharing(kind="phone", shared=True))
    await telegram.press(ME, SetAppNotices(enabled=False))
    assert (await service.sharing(str(me.id)))["phone"] is True
    assert await service.app_notices(str(me.id)) is False
    calls = await telegram.press(ME, ToggleSharing(kind="phone"))
    assert (await service.sharing(str(me.id)))["phone"] is True
    assert sent(calls) == [telegram.text("settings-text")]
    calls = await telegram.press(ME, Settings())
    assert sent(calls) == [telegram.text("settings-text")]


# - - - administration - - -


async def test_only_the_administrator_manages_chats(telegram, me):
    for calls in (
        await telegram.send(ME, "/admin"),
        await telegram.press(ME, ChatPage()),
    ):
        assert telegram.text("admin-chat-menu") not in sent(calls)
    calls = await telegram.send(ADMIN, "/admin")
    assert sent(calls) == [telegram.text("admin-chat-menu")]
    calls = await telegram.press(ADMIN, AdminMenu())
    assert sent(calls) == [telegram.text("admin-chat-menu")]


async def pick(telegram, chat_id: int, request_id: int | None = None):
    await telegram.press(ADMIN, AddChat())
    expected = await telegram.state(ADMIN).get_value("admin_chat_request_id")
    return await telegram.send(
        ADMIN,
        chat_shared={
            "request_id": expected if request_id is None else request_id,
            "chat_id": chat_id,
        },
    )


async def test_administrator_adds_pages_and_removes_a_chat(telegram):
    chats = telegram.container.chat_service
    calls = await telegram.press(ADMIN, ChatPage())
    assert sent(calls) == [telegram.text("admin-chat-list-empty")]

    calls = await pick(telegram, GROUP)
    assert sent(calls) == [telegram.text("admin-chat-added", title="Picked")]
    chat = await chats.get_by_telegram_id(GROUP)
    for n in range(11):
        await chats.register(-200 - n, f"Extra {n}")

    calls = await telegram.press(ADMIN, ChatPage())
    keyboard = named(calls, "EditMessageText")[0].reply_markup.inline_keyboard
    labels = [row[0].text for row in keyboard]
    assert telegram.text("btn-admin-chat-next") in labels and len(labels) == 12
    calls = await telegram.press(ADMIN, ChatPage(page=1))
    keyboard = named(calls, "EditMessageText")[0].reply_markup.inline_keyboard
    assert telegram.text("btn-admin-chat-previous") in [r[0].text for r in keyboard]

    calls = await telegram.press(ADMIN, SelectChat(chat_id=GROUP, page=0))
    assert sent(calls) == [telegram.text("admin-chat-confirm-remove", title="Picked")]
    stale = RemoveChat(chat_id=GROUP, record_id="0" * 24)
    calls = await telegram.press(ADMIN, stale)
    assert sent(calls) == [telegram.text("admin-chat-missing")]
    assert await chats.get_by_telegram_id(GROUP)
    calls = await telegram.press(
        ADMIN, RemoveChat(chat_id=GROUP, record_id=str(chat.id))
    )
    assert sent(calls) == [telegram.text("admin-chat-removed")]
    assert await chats.get_by_telegram_id(GROUP) is None
    calls = await telegram.press(ADMIN, SelectChat(chat_id=GROUP, page=0))
    assert answers(calls) == [telegram.text("admin-chat-missing")]


@pytest.mark.parametrize("problem", ["expired", "gone", "channel", "left"])
async def test_unusable_group_is_not_added(telegram, problem):
    if problem == "gone":
        telegram.session.errors["GetChat"] = TelegramBadRequest
    elif problem == "channel":
        telegram.session.chats[GROUP] = "channel"
    elif problem == "left":
        telegram.session.members[BOT_ID] = left(BOT_ID)

    calls = await pick(telegram, GROUP, -5 if problem == "expired" else None)

    key = "admin-chat-picker-expired" if problem == "expired" else None
    assert sent(calls) == [telegram.text(key or "admin-chat-unavailable")]
    assert await telegram.container.chat_service.get_by_telegram_id(GROUP) is None


async def test_picker_is_cancelled_and_not_opened_over_another_flow(telegram):
    await telegram.press(ADMIN, AddChat())
    calls = await telegram.send(ADMIN, "/cancel")
    assert sent(calls) == [telegram.text("cancel-success")]
    await telegram.state(ADMIN).set_state("Other:busy")
    calls = await telegram.press(ADMIN, AddChat())
    assert answers(calls) == [telegram.text("admin-chat-action-busy")]


# - - - help and community suggestions - - -


async def test_help_question_reaches_the_admin_and_the_reply_returns(telegram, me):
    calls = await telegram.send(ME, "/help", username="meme")
    assert sent(calls) == [telegram.text("help-prompt")]
    calls = await telegram.send(ME, "x" * 3001)
    assert sent(calls) == [telegram.text("help-too-long", limit=3000)]
    calls = await telegram.send(ME, "Why?", username="meme")
    assert "Why?" in sent(calls, ADMIN)[0] and "me · @meme" in sent(calls, ADMIN)[0]
    assert sent(calls, ME) == [telegram.text("help-sent")]

    await telegram.press(ADMIN, HelpReply(user_id=ME, lang="en"))
    calls = await telegram.send(ADMIN, "y" * 3501)
    assert sent(calls) == [telegram.text("help-too-long", limit=3500)]
    calls = await telegram.send(ADMIN, "Because.")
    assert sent(calls, ME) == [telegram.text("help-reply", text="Because.")]
    assert sent(calls, ADMIN) == [telegram.text("admin-help-sent")]
    assert await telegram.state(ADMIN).get_state() is None


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (TelegramForbiddenError, "blocked"),
        (TelegramBadRequest, "blocked"),
        (TelegramRetryAfter, "failed"),
    ],
)
async def test_undeliverable_reply_is_reported_to_the_admin(
    telegram, me, error, outcome
):
    await telegram.press(ADMIN, HelpReply(user_id=ME, lang="en"))
    extra = {"retry_after": 1} if error is TelegramRetryAfter else {}
    telegram.session.errors["SendMessage"] = lambda m: (
        error(method=m, message="no", **extra) if m.chat_id == ME else None
    )

    calls = await telegram.send(ADMIN, "Hello")

    assert telegram.text(f"admin-help-{outcome}") in sent(calls, ADMIN)
    # A temporary failure lets the admin resend without pressing the button again
    state = await telegram.state(ADMIN).get_state()
    assert bool(state) is (outcome == "failed")
    stored = await telegram.container.user_service.get_by_telegram_id(ME)
    assert bool(stored.bot_blocked_at) is (error is TelegramForbiddenError)


async def test_questions_are_limited_per_hour_and_failures_kept(telegram, me):
    for n in range(3):
        await telegram.press(ME, StartHelp())
        await telegram.send(ME, f"q{n}")
    await telegram.press(ME, StartHelp())
    calls = await telegram.send(ME, "q4")
    assert sent(calls) == [telegram.text("help-limit")]

    await telegram.press(OTHER, StartHelp())
    telegram.session.errors["SendMessage"] = lambda m: (
        TelegramBadRequest(method=m, message="no") if m.chat_id == ADMIN else None
    )
    calls = await telegram.send(OTHER, "q")
    assert sent(calls, OTHER) == [telegram.text("help-failed")]
    calls = await telegram.press(OTHER, CancelFeedback())
    assert sent(calls) == [telegram.text("feedback-cancelled")]


async def suggest(telegram, title="Chess", link="https://t.me/chess_club", note="Fun"):
    await telegram.send(ME, "/suggest")
    await telegram.send(ME, title)
    await telegram.send(ME, link)
    if note is None:
        return await telegram.press(ME, SkipNote())
    return await telegram.send(ME, note)


def suggestion_id(calls) -> str:
    message = next(c for c in named(calls, "SendMessage") if c.chat_id == ADMIN)
    data = message.reply_markup.inline_keyboard[0][0].callback_data
    return ReviewSuggestion.unpack(data).id


async def test_suggestion_is_validated_then_approved_once(telegram, me):
    calls = await telegram.send(OTHER, "/suggest")
    assert telegram.text("suggest-register-first") in sent(calls)
    await telegram.press(ME, StartSuggest())
    calls = await telegram.send(ME, "t" * 500)
    assert sent(calls)[0].startswith(
        telegram.text("suggest-title-invalid", limit="§").split("§")[0]
    )
    await telegram.send(ME, "Chess")
    calls = await telegram.send(ME, "http://evil.example")
    assert sent(calls) == [telegram.text("suggest-link-invalid")]
    await telegram.send(ME, "https://t.me/chess_club")
    calls = await telegram.send(ME, "n" * 5000)
    assert sent(calls)[0].startswith(
        telegram.text("suggest-note-too-long", limit="§").split("§")[0]
    )
    calls = await telegram.send(ME, "Fun")
    assert sent(calls, ME) == [telegram.text("suggest-sent")]
    row = suggestion_id(calls)

    approve = ReviewSuggestion(approve=True, id=row)
    calls = await telegram.press(ADMIN, approve)
    assert sent(calls, ME) == [
        telegram.text("suggest-approved", title="Chess", reason="—")
    ]
    assert sent(calls, ADMIN) == [telegram.text("admin-suggest-saved")]
    calls = await telegram.press(ADMIN, approve)
    assert answers(calls) == [telegram.text("admin-suggest-reviewed")]
    assert not sent(calls, ME)

    await telegram.send(ME, "/suggest")
    await telegram.send(ME, "Again")
    calls = await telegram.send(ME, "https://t.me/chess_club")
    assert sent(calls) == [telegram.text("suggest-duplicate")]


async def test_suggestion_is_rejected_with_a_reason(telegram, me):
    calls = await suggest(telegram, note=None)
    row = suggestion_id(calls)
    await telegram.press(ADMIN, ReviewSuggestion(approve=False, id=row))
    calls = await telegram.send(ADMIN, "r" * 2000)
    assert not sent(calls, ME)
    calls = await telegram.send(ADMIN, "Off topic")
    assert sent(calls, ME) == [
        telegram.text("suggest-rejected", title="Chess", reason="Off topic")
    ]
    await telegram.press(ADMIN, ReviewSuggestion(approve=False, id=row))
    calls = await telegram.send(ADMIN, "Again")
    assert sent(calls) == [telegram.text("admin-suggest-reviewed")]


async def test_result_is_retried_after_a_temporary_failure(
    telegram, me, migrated_mongo
):
    calls = await suggest(telegram)
    telegram.session.errors["SendMessage"] = lambda m: (
        TelegramRetryAfter(method=m, message="slow", retry_after=1)
        if m.chat_id == ME
        else None
    )
    await telegram.press(ADMIN, ReviewSuggestion(approve=True, id=suggestion_id(calls)))

    del telegram.session.errors["SendMessage"]
    start = len(telegram.session.calls)
    await drain(telegram.container, telegram.bot)

    assert sent(telegram.session.calls[start:], ME) == [
        telegram.text("suggest-approved", title="Chess", reason="—")
    ]
    assert await send_result(telegram.container, telegram.bot) is None


# - - - invitations and inline search - - -


async def inline(telegram, user: int, query: str) -> list:
    calls = await telegram.feed(
        inline_query={
            "id": "q",
            "from": {"id": user, "is_bot": False, "first_name": "N"},
            "query": query,
            "offset": "",
        }
    )
    return named(calls, "AnswerInlineQuery")[0].results


async def test_inline_search_only_answers_verified_students(telegram):
    [result] = await inline(telegram, ME, "other")
    assert result.id == "register"


async def test_inline_search_finds_students_and_offers_invites(telegram, me, mailer):
    school = telegram.container.s21api_client
    school.get_student_workplace_by_nickname.return_value = None
    await telegram.student(OTHER, "other")
    [result] = await inline(telegram, ME, "othe")
    assert result.title == telegram.text("inline-title", nickname="other")
    assert telegram.text("inline-awp-out", nickname="other") in (
        result.input_message_content.message_text
    )

    school.get_student_by_nickname.return_value = None
    [result] = await inline(telegram, ME, "ghost")
    assert result.id == "none"

    school.get_student_by_nickname.return_value = school_student("newbie")
    school.get_student_workplace_by_nickname.side_effect = OSError("down")
    [result] = await inline(telegram, ME, "newbie")
    button = result.reply_markup.inline_keyboard[0][0]
    assert button.callback_data == InviteStudent(invited_login="newbie").pack()

    calls = await telegram.press(ME, button.callback_data)
    assert answers(calls) == [telegram.text("invite-sent", nickname="newbie")]
    invited = await telegram.container.user_service.get_by_nickname("newbie")
    mail = mailer.send_mail_html.await_args.kwargs
    assert not invited.is_verified
    assert mail["to"] == "newbie@student.21-school.ru"
    assert f"start={invited.invite_otp}" in mail["message_html"]
    assert "me has invited you" in mail["message_html"]

    [result] = await inline(telegram, ME, "newbie")
    assert result.reply_markup is None or (
        telegram.text("inline-student-already-invited")
        in result.input_message_content.message_text
    )
    calls = await telegram.press(ME, InviteStudent(invited_login="newbie"))
    assert answers(calls) == [telegram.text("invite-already-exists")]


@pytest.mark.parametrize("problem", ["stranger", "unknown", "unsent", "smtp"])
async def test_invitation_that_cannot_be_sent_stores_nothing(telegram, mailer, problem):
    school = telegram.container.s21api_client
    school.get_student_by_nickname.return_value = (
        None if problem == "unknown" else school_student("newbie")
    )
    if problem == "unsent":
        mailer.send_mail_html.return_value = ({"x": (550, "no")}, "")
    elif problem == "smtp":
        mailer.send_mail_html.side_effect = OSError("down")
    if problem != "stranger":
        await telegram.student(ME, "me")

    calls = await telegram.press(ME, InviteStudent(invited_login="newbie"))

    expected = (
        telegram.text("invite-not-verified")
        if problem == "stranger"
        else telegram.text("invite-failed", nickname="newbie")
    )
    assert answers(calls) == [expected]
    assert await telegram.container.user_service.get_by_nickname("newbie") is None
    if problem != "stranger":
        calls = await telegram.press(ME, InviteStudent(invited_login="newbie"))
        assert answers(calls)[0].startswith(
            telegram.text("rate-limited", seconds="§").split("§")[0]
        )


# - - - finding and messaging students - - -


async def test_find_resolves_nickname_username_id_and_contact(telegram, me):
    await telegram.student(OTHER, "other", telegram_username="Oth")
    for query in ("other", "@oth", "Oth", str(OTHER)):
        calls = await telegram.send(ME, f"/find {query}")
        assert "other" in sent(calls)[0]
    calls = await telegram.send(ME, "/find ghost")
    assert sent(calls) == [telegram.text("search-not-found")]
    calls = await telegram.send(ME, "/find", chat_id=GROUP)
    assert sent(calls) == [telegram.text("search-usage")]
    calls = await telegram.send(ME, "/find")
    assert sent(calls) == [telegram.text("search-choose")]
    calls = await telegram.send(ME, **shared(OTHER, 2))
    assert named(calls, "DeleteMessage")
    assert telegram.text("search-contact-found") in sent(calls)
    calls = await telegram.send(ME, **shared(NEW, 2))
    assert sent(calls) == [telegram.text("search-contact-not-found")]
    calls = await telegram.send(NEW, "/find other")
    assert sent(calls) == [telegram.text("notify-not-registered")]
    calls = await telegram.send(ME, "/start student_other")
    assert "other" in sent(calls)[0]
    calls = await telegram.send(ME, "/start student_ghost")
    assert sent(calls) == [telegram.text("search-not-found")]


def result_of(telegram, key: str, **params) -> str:
    return telegram.text(f"peer-result-{key}", **params)


async def test_notification_is_delivered_with_its_reply_buttons(telegram, me):
    other = await telegram.student(OTHER, "other")
    calls = await telegram.press(ME, AskStudent(kind="notify", nickname="other"))
    message = named(calls, "SendMessage")[0]
    assert message.chat_id == OTHER and "me" in message.text
    assert answers(calls) == [result_of(telegram, "delivered", nickname="other")]
    [action] = {
        PeerReply.unpack(button.callback_data).action_id
        for row in message.reply_markup.inline_keyboard
        for button in row
        if button.callback_data and button.callback_data.startswith("pa:")
    }

    calls = await telegram.press(OTHER, PeerReply(op="seen", action_id=action))
    assert sent(calls, ME) == [telegram.text("peer-seen", nickname="other")]
    calls = await telegram.press(OTHER, PeerReply(op="seen", action_id=action))
    assert answers(calls) == [telegram.text("peer-seen-already")]
    calls = await telegram.press(OTHER, PeerReply(op="share", action_id=action))
    assert sent(calls, ME)
    assert answers(calls) == [telegram.text("peer-shared", nickname="me")]
    calls = await telegram.press(OTHER, PeerReply(op="share", action_id=action))
    assert answers(calls) == [telegram.text("peer-shared-already")]

    calls = await telegram.press(OTHER, PeerReply(op="report", action_id=action))
    reports = telegram.container.mongo.db["peer_reports"]
    assert await reports.count_documents({"sender_id": ObjectId(str(me.id))}) == 1
    calls = await telegram.press(OTHER, PeerReply(op="block", action_id=action))
    assert answers(calls) == [telegram.text("peer-blocked")]
    service = telegram.container.notification_service
    assert await service.is_blocked(str(other.id), str(me.id))

    await telegram.container.redis.flushdb()
    calls = await telegram.press(ME, SendNotification(nickname="other"))
    assert answers(calls) == [result_of(telegram, "unavailable", nickname="other")]
    assert not sent(calls, OTHER)

    calls = await telegram.press(NEW, PeerReply(op="seen", action_id=action))
    assert answers(calls) == [telegram.text("peer-action-gone")]


async def test_refused_notifications_reach_nobody(telegram, me):
    for nickname, key in (("ghost", "not-found"), ("me", "self")):
        calls = await telegram.press(ME, AskStudent(kind="notify", nickname=nickname))
        assert answers(calls) == [result_of(telegram, key, nickname="me")]
    calls = await telegram.press(NEW, AskStudent(kind="notify", nickname="me"))
    assert answers(calls) == [telegram.text("notify-not-registered")]
    await telegram.student(OTHER, "other")
    telegram.session.errors["SendMessage"] = TelegramForbiddenError
    calls = await telegram.press(ME, AskStudent(kind="notify", nickname="other"))
    assert answers(calls) == [result_of(telegram, "unreachable", nickname="other")]
    stored = await telegram.container.user_service.get_by_telegram_id(OTHER)
    assert stored.bot_blocked_at


async def test_app_message_can_be_reported_or_blocked(telegram, me, migrated_mongo):
    sender = await telegram.student(OTHER, "other")
    app_id = "a" * 12
    await migrated_mongo.db["delegated_messages"].insert_one(
        {
            "_id": "m1",
            "to_user_id": ObjectId(str(me.id)),
            "from_user_id": ObjectId(str(sender.id)),
            "app_id": app_id,
        }
    )
    service = telegram.container.notification_service
    await telegram.press(ME, DelegatedReply(op="report", message_id="m1"))
    assert await migrated_mongo.db["peer_reports"].count_documents({}) == 1
    calls = await telegram.press(ME, DelegatedReply(op="app", message_id="m1"))
    assert answers(calls) == [telegram.text("app-blocked")]
    assert await service.is_blocked(str(me.id), str(ObjectId()), app_id)
    await telegram.press(ME, DelegatedReply(op="user", message_id="m1"))
    assert await service.is_blocked(str(me.id), str(sender.id))
    calls = await telegram.press(OTHER, DelegatedReply(op="user", message_id="m1"))
    assert answers(calls) == [telegram.text("peer-action-gone")]


# - - - terminal sign-in by QR link - - -

TOKEN = "12345678-1234-4234-9234-123456789012"
LINK = f"https://auth.21id.uz/auth/scan#{TOKEN}"


async def pending_scan(mongo):
    await mongo.db["auth_qr"].insert_one(
        {
            "purpose": "terminal",
            "state": "pending",
            "scan": scan_digest(TOKEN),
            "name": "CLI",
            "domain": "cli.21id.uz",
            "device": "Mac",
            "expires_at": datetime.now(UTC) + timedelta(minutes=5),
        }
    )


@pytest.mark.parametrize(
    ("action", "state", "key"),
    [
        ("a", "approved", "terminal-scan-approved"),
        ("d", "denied", "terminal-scan-denied"),
    ],
)
async def test_terminal_link_is_decided_by_a_verified_student(
    telegram, me, migrated_mongo, action, state, key
):
    await pending_scan(migrated_mongo)
    calls = await telegram.send(ME, LINK)
    handle = scan_digest(TOKEN)[:32]
    assert "CLI" in sent(calls)[0]
    decision = TerminalDecision(action=action, handle=handle)

    calls = await telegram.press(NEW, decision)
    assert (await migrated_mongo.db["auth_qr"].find_one())["state"] == "pending"
    calls = await telegram.press(ME, decision)

    record = await migrated_mongo.db["auth_qr"].find_one()
    assert record["state"] == state and sent(calls) == [telegram.text(key)]
    assert record.get("subject") == (str(me.id) if action == "a" else None)
    calls = await telegram.press(ME, decision)
    assert sent(calls) == [telegram.text("terminal-scan-expired")]


async def test_terminal_scan_refuses_strangers_and_dead_links(telegram, me):
    calls = await telegram.send(NEW, LINK)
    assert sent(calls) == [telegram.text("terminal-scan-invalid")]
    calls = await telegram.send(ME, LINK)
    assert sent(calls) == [telegram.text("terminal-scan-expired")]
    calls = await telegram.send(ME, "/scan")
    assert sent(calls) == [telegram.text("terminal-scan-prompt")]
    telegram.session.file = b"not an image"
    calls = await telegram.send(
        ME,
        photo=[{"file_id": "f", "file_unique_id": "u", "width": 1, "height": 1}],
    )
    assert sent(calls) == [telegram.text("terminal-scan-invalid")]
