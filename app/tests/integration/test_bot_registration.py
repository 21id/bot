"""Registration, verification and account migration through the real router tree."""

from datetime import UTC, datetime, timedelta

from app.bot.routers.user.menu.callback import Menu
from app.bot.routers.user.registration.callback import (
    ChangeNickname,
    RegistrationMenu,
    SendMigrationOtpEmail,
    StartRegistration,
)
from app.bot.routers.user.registration.states import RegistrationStates
from app.domain.user.status import StudentStatus
from app.domain.verification.method import VerificationMethod
from app.infrastructure.s21.v1.models.responses.student import ParticipantV1DTO

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError

from .telegram import GROUP, named, sent

TG, NEW_TG, ADMIN = 1001, 2002, 999


def participant(login="jdoe", parallel="Core program", status=StudentStatus.ACTIVE):
    return ParticipantV1DTO(
        login=login,
        className="24_03_TAS",
        parallelName=parallel,
        status=status,
        campus={"id": "c-uuid", "shortName": "TAS"},
    )


def code_of(mailer) -> str:
    return mailer.send_from_template.await_args.kwargs["context"]["code"]


async def ask_for_code(telegram, user=TG, nickname="jdoe"):
    telegram.container.s21api_client.get_student_by_nickname.return_value = participant(
        nickname
    )
    await telegram.press(user, StartRegistration())
    return await telegram.send(user, nickname)


async def test_new_student_registers_with_the_emailed_code(telegram, mailer):
    calls = await telegram.send(TG, "/start")
    assert sent(calls) == [telegram.text("welcome-text")]

    calls = await telegram.press(TG, StartRegistration())
    assert sent(calls) == [telegram.text("start-nickname-prompt")]

    calls = await telegram.send(TG, "not a nickname!")
    assert sent(calls) == [telegram.text("nickname-invalid")]

    calls = await ask_for_code(telegram)
    state = telegram.state(TG)
    assert await state.get_state() == RegistrationStates.verification.state

    calls = await telegram.send(TG, "abc")
    assert sent(calls) == [telegram.text("verification-invalid-format")]

    wrong = "000000" if code_of(mailer) != "000000" else "111111"
    calls = await telegram.send(TG, wrong)
    assert sent(calls) == [
        telegram.text("verification-wrong-code", code=wrong, remaining=9)
    ]
    assert not await telegram.container.user_service.get_by_telegram_id(TG)

    calls = await telegram.send(TG, code_of(mailer))
    stored = await telegram.container.user_service.get_by_telegram_id(TG)
    assert stored.nickname == "jdoe" and stored.is_verified
    assert sent(calls, TG) == [telegram.text("verification-success", nickname="jdoe")]
    assert sent(calls, ADMIN) == ["NEW jdoe (24_03_TAS, TAS)"]
    assert await state.get_state() is None


async def test_exhausted_code_returns_to_the_nickname_step(telegram, mailer):
    await ask_for_code(telegram)
    state = telegram.state(TG)
    await state.update_data(is_joining_chat=True, chat_id=GROUP, chat_title="Group")
    telegram.session.errors["DeclineChatJoinRequest"] = TelegramBadRequest
    wrong = "000000" if code_of(mailer) != "000000" else "111111"
    calls = []
    for _ in range(12):
        calls = await telegram.send(TG, wrong)
        if await state.get_state() != RegistrationStates.verification.state:
            break
    assert await state.get_state() == RegistrationStates.nickname.state
    assert sent(calls) == [
        telegram.text("verification-exhausted", nickname="jdoe")
        + telegram.text("verification-exhausted-join-extra")
    ]
    assert named(calls, "DeclineChatJoinRequest")[0].user_id == TG
    assert await state.get_data() == {}


async def test_change_nickname_cancels_the_waiting_code(telegram, mailer):
    await ask_for_code(telegram)
    code = code_of(mailer)

    calls = await telegram.press(TG, ChangeNickname())

    assert sent(calls) == [telegram.text("start-nickname-prompt")]
    subject = f"registration:{TG}:jdoe"
    service = telegram.container.verification_service
    assert not await service.check(VerificationMethod.EMAIL_OTP, subject, code)


async def test_menu_button_leaves_registration_but_keeps_the_language(telegram):
    await ask_for_code(telegram)
    state = telegram.state(TG)
    await state.update_data(language="ru")

    calls = await telegram.press(TG, RegistrationMenu())

    assert sent(calls) == [telegram.text("welcome-text", "ru")]
    assert await state.get_data() == {"language": "ru"}
    assert await state.get_state() is None


async def test_start_in_a_group_only_points_to_private_chat(telegram):
    calls = await telegram.send(TG, "/start", chat_id=GROUP)
    assert sent(calls) == [telegram.text("welcome-in-group-text")]


@pytest.mark.parametrize(
    ("failure", "key"),
    [
        ("unknown", "nickname-not-found"),
        ("unsent", "nickname-email-unreachable"),
        ("smtp", "nickname-email-error"),
    ],
)
async def test_nickname_step_reports_why_no_code_was_sent(
    telegram, mailer, failure, key
):
    school = telegram.container.s21api_client
    school.get_student_by_nickname.return_value = (
        None if failure == "unknown" else participant()
    )
    if failure == "unsent":
        mailer.send_from_template.return_value = False
    elif failure == "smtp":
        mailer.send_from_template.side_effect = OSError("smtp down")
    await telegram.press(TG, StartRegistration())

    calls = await telegram.send(TG, "JDoe")

    params = {} if failure == "smtp" else {"nickname": "jdoe"}
    assert sent(calls) == [telegram.text(key, **params)]
    assert await telegram.state(TG).get_state() == RegistrationStates.nickname.state


async def test_code_requests_are_rate_limited(telegram):
    await ask_for_code(telegram)
    await telegram.press(TG, ChangeNickname())

    calls = await telegram.send(TG, "jdoe")

    assert sent(calls)[0].startswith(
        telegram.text("rate-limited", seconds="§").split("§")[0]
    )


async def test_platform_blocked_and_unexpected_students_are_refused(telegram, mailer):
    school = telegram.container.s21api_client
    await telegram.press(TG, StartRegistration())
    school.get_student_by_nickname.return_value = participant(
        status=StudentStatus.BLOCKED
    )
    await telegram.send(TG, "jdoe", expect_error=True)
    school.get_student_by_nickname.return_value = participant("other")
    await telegram.send(TG, "jdoe", expect_error=True)
    mailer.send_from_template.assert_not_awaited()


async def test_web_only_account_must_link_from_the_profile(telegram):
    await telegram.student(None, "jdoe")
    await telegram.press(TG, StartRegistration())

    calls = await telegram.send(TG, "jdoe")

    assert sent(calls) == [telegram.text("web-link-use-profile")]


async def join_from_button(telegram, *, parallel="Core program", **settings):
    chats = telegram.container.chat_service
    await chats.register(GROUP, "Group")
    for name, value in settings.items():
        await getattr(chats, name)(GROUP, value)
    telegram.container.s21api_client.get_student_by_nickname.return_value = participant(
        parallel=parallel
    )
    data = StartRegistration(approve_join=True, join_chat_id=GROUP)
    await telegram.press(TG, data)
    return await telegram.send(TG, "jdoe")


async def test_join_button_admits_after_verification(telegram, mailer):
    await join_from_button(telegram)

    calls = await telegram.send(TG, code_of(mailer))

    assert named(calls, "ApproveChatJoinRequest")[0].chat_id == GROUP
    assert sent(calls, ADMIN) == ["NEW jdoe (24_03_TAS, TAS) && joins Picked"]


async def test_join_button_declines_a_track_the_chat_excludes(telegram):
    telegram.session.errors["DeclineChatJoinRequest"] = TelegramBadRequest

    calls = await join_from_button(telegram, parallel="Intensive")

    assert named(calls, "DeclineChatJoinRequest")
    assert sent(calls)[0] == telegram.text(
        "nickname-chat-denied",
        nickname="jdoe",
        chat_title="Picked",
        intensive="❌",
        core="✅",
    )


async def test_join_button_for_an_unconfigured_chat_is_declined(telegram):
    telegram.container.s21api_client.get_student_by_nickname.return_value = (
        participant()
    )
    telegram.session.errors["DeclineChatJoinRequest"] = TelegramBadRequest
    await telegram.press(TG, StartRegistration(approve_join=True, join_chat_id=GROUP))

    calls = await telegram.send(TG, "jdoe")

    assert named(calls, "DeclineChatJoinRequest")
    assert telegram.text("chat-not-configured", chat_title="Picked") in sent(calls)


@pytest.mark.parametrize("refusal", ["policy", "telegram"])
async def test_verified_student_who_cannot_be_admitted_is_told(
    telegram, mailer, refusal
):
    await join_from_button(telegram)
    if refusal == "policy":
        # The chat stopped admitting this track while the code was on its way
        await telegram.container.chat_service.set_allow_core(GROUP, False)
    else:
        telegram.session.errors["ApproveChatJoinRequest"] = TelegramBadRequest

    calls = await telegram.send(TG, code_of(mailer))

    assert telegram.text("verification-join-error") in sent(calls, TG)
    assert bool(named(calls, "DeclineChatJoinRequest")) is (refusal == "policy")


async def test_code_cannot_take_over_another_telegram_account(telegram, mailer):
    await ask_for_code(telegram)
    await telegram.student(NEW_TG, "jdoe")

    calls = await telegram.send(TG, code_of(mailer))

    assert sent(calls) == [
        telegram.text("verification-nickname-taken", nickname="jdoe")
    ]
    owner = await telegram.container.user_service.get_by_nickname("jdoe")
    assert owner.telegram_id == NEW_TG


async def test_code_for_a_telegram_account_already_in_use_is_refused(telegram, mailer):
    await ask_for_code(telegram)
    await telegram.student(TG, "other", is_verified=False)
    await telegram.student(None, "jdoe", is_verified=False)

    calls = await telegram.send(TG, code_of(mailer))

    assert sent(calls) == [telegram.text("join-invite-already-registered")]
    jdoe = await telegram.container.user_service.get_by_nickname("jdoe")
    assert not jdoe.is_verified


async def test_invite_link_verifies_the_invited_student(telegram):
    await telegram.student(
        None,
        "guest",
        is_verified=False,
        invite_otp="a" * 32,
        invite_expires_at=datetime.now(UTC) + timedelta(days=1),
    )

    calls = await telegram.send(TG, "/start " + "f" * 32)
    assert sent(calls) == [telegram.text("join-invite-not-found")]

    calls = await telegram.send(TG, "/start " + "a" * 32)
    assert sent(calls) == [telegram.text("join-invite-success", nickname="guest")]
    stored = await telegram.container.user_service.get_by_telegram_id(TG)
    assert stored.is_verified and stored.nickname == "guest"


async def test_invite_link_from_a_registered_account_is_refused(telegram):
    await telegram.student(TG, "me", is_verified=False)
    await telegram.student(
        None,
        "guest",
        is_verified=False,
        invite_otp="a" * 32,
        invite_expires_at=datetime.now(UTC) + timedelta(days=1),
    )

    calls = await telegram.send(TG, "/start " + "a" * 32)

    assert sent(calls) == [telegram.text("join-invite-already-registered")]
    guest = await telegram.container.user_service.get_by_nickname("guest")
    assert not guest.is_verified


# - - - claiming an account from another Telegram account - - -


async def start_claim(telegram, nickname="jdoe"):
    owner = await telegram.student(TG, nickname)
    await telegram.press(NEW_TG, StartRegistration())
    calls = await telegram.send(NEW_TG, nickname)
    return owner, calls


def claim_code(calls) -> str:
    message = sent(calls, TG)[0]
    return message.split("<tg-spoiler>")[1].split("</tg-spoiler>")[0]


async def test_claim_is_confirmed_with_the_code_shown_to_the_owner(telegram):
    owner, calls = await start_claim(telegram)
    code = claim_code(calls)
    assert sent(calls, NEW_TG) == [
        telegram.text("nickname-otp-prompt", nickname="jdoe")
    ]
    state = telegram.state(NEW_TG)
    assert await state.get_state() == RegistrationStates.migration_otp.state

    calls = await telegram.send(NEW_TG, "wrong")
    assert sent(calls) == [telegram.text("migration-otp-wrong", remaining=2)]

    calls = await telegram.send(NEW_TG, code)
    users = telegram.container.user_service
    moved = await users.get_by_telegram_id(NEW_TG)
    assert str(moved.id) == str(owner.id)
    assert await users.get_by_telegram_id(TG) is None
    assert sent(calls, NEW_TG)[0] == telegram.text("migration-otp-success")


async def test_three_wrong_claim_codes_end_the_flow(telegram):
    await start_claim(telegram)
    for _ in range(2):
        await telegram.send(NEW_TG, "nope")

    calls = await telegram.send(NEW_TG, "nope")

    assert sent(calls) == [telegram.text("migration-otp-exhausted")]
    assert await telegram.state(NEW_TG).get_state() is None
    owner = await telegram.container.user_service.get_by_nickname("jdoe")
    assert owner.telegram_id == TG


async def test_claim_is_refused_when_the_owner_changed_meanwhile(telegram):
    owner, calls = await start_claim(telegram)
    code = claim_code(calls)
    await telegram.container.user_service.migrate_telegram_id(str(owner.id), 3003)

    calls = await telegram.send(NEW_TG, code)

    assert sent(calls) == [telegram.text("migration-otp-expired")]
    stored = await telegram.container.user_service.get_by_nickname("jdoe")
    assert stored.telegram_id == 3003


async def test_claim_code_can_be_mailed_once_a_minute(telegram, mailer):
    await start_claim(telegram)
    subject_email = "jdoe@student.21-school.ru"

    calls = await telegram.press(NEW_TG, SendMigrationOtpEmail())
    answer = named(calls, "AnswerCallbackQuery")[0]
    assert answer.text == telegram.text("migration-otp-email-sent", email=subject_email)
    assert mailer.send_from_template.await_args.kwargs["to"] == subject_email

    calls = await telegram.press(NEW_TG, SendMigrationOtpEmail())
    assert mailer.send_from_template.await_count == 1
    assert named(calls, "AnswerCallbackQuery")[0].show_alert


@pytest.mark.parametrize("result", [False, OSError("smtp down")])
async def test_claim_code_mail_failure_is_reported(telegram, mailer, result):
    await start_claim(telegram)
    if result is False:
        mailer.send_from_template.return_value = False
    else:
        mailer.send_from_template.side_effect = result

    calls = await telegram.press(NEW_TG, SendMigrationOtpEmail())

    assert named(calls, "AnswerCallbackQuery")[0].text == telegram.text(
        "migration-otp-email-error"
    )


async def test_claim_can_be_cancelled_and_its_code_stops_working(telegram):
    owner, _ = await start_claim(telegram)

    calls = await telegram.press(NEW_TG, ChangeNickname())

    assert sent(calls) == [telegram.text("migration-otp-cancel")]
    service = telegram.container.verification_service
    assert not await service.get(
        VerificationMethod.MIGRATION_OTP, f"{owner.id}:{NEW_TG}"
    )


async def test_claim_buttons_after_expiry_say_so(telegram, redis):
    await start_claim(telegram)
    state = telegram.state(NEW_TG)
    await state.update_data(migration_original_user_id="0" * 24)

    calls = await telegram.press(NEW_TG, SendMigrationOtpEmail())

    assert sent(calls) == [telegram.text("migration-otp-expired")]
    assert await state.get_state() == RegistrationStates.nickname.state
    await state.set_state(RegistrationStates.migration_otp)
    calls = await telegram.send(NEW_TG, "123")
    assert sent(calls) == [telegram.text("migration-otp-expired")]


async def test_unreachable_owner_gets_the_claim_code_by_mail(telegram, mailer):
    telegram.session.errors["SendMessage"] = lambda m: (
        TelegramForbiddenError(method=m, message="blocked") if m.chat_id == TG else None
    )
    _, calls = await start_claim(telegram)

    assert sent(calls, NEW_TG) == [
        telegram.text(
            "nickname-migration-otp-via-email-fallback",
            nickname="jdoe",
            email="jdoe@student.21-school.ru",
        )
    ]
    assert mailer.send_from_template.await_args.kwargs["to"].startswith("jdoe@")


async def test_claim_is_refused_when_neither_channel_works(telegram, mailer):
    mailer.send_from_template.side_effect = OSError("smtp down")
    telegram.session.errors["SendMessage"] = lambda m: (
        TelegramForbiddenError(method=m, message="blocked") if m.chat_id == TG else None
    )

    _, calls = await start_claim(telegram)

    assert sent(calls, NEW_TG) == [
        telegram.text("nickname-other-account-blocked", nickname="jdoe")
    ]
    assert await telegram.state(NEW_TG).get_state() == RegistrationStates.nickname.state


async def test_repeated_claims_resume_or_wait(telegram):
    await start_claim(telegram)
    await telegram.press(NEW_TG, RegistrationMenu())
    state = telegram.state(NEW_TG)

    await state.set_state(RegistrationStates.nickname)
    calls = await telegram.send(NEW_TG, "jdoe")
    assert sent(calls) == [telegram.text("nickname-resume-migration", nickname="jdoe")]

    await telegram.press(NEW_TG, ChangeNickname())
    calls = await telegram.send(NEW_TG, "jdoe")
    assert sent(calls)[0].startswith(
        telegram.text("rate-limited", seconds="§").split("§")[0]
    )


async def test_unverified_student_from_a_chat_continues_with_their_nickname(
    telegram, mailer
):
    await telegram.student(TG, "jdoe", is_verified=False)
    telegram.container.s21api_client.get_student_by_nickname.return_value = (
        participant()
    )

    await telegram.press(TG, StartRegistration())

    assert mailer.send_from_template.await_args.kwargs["to"].startswith("jdoe@")
    assert await telegram.state(TG).get_state() == RegistrationStates.verification.state


async def test_stored_nickname_unknown_to_school_asks_to_type_it(telegram):
    await telegram.student(TG, "jdoe", is_verified=False)
    telegram.container.s21api_client.get_student_by_nickname.return_value = None

    calls = await telegram.press(TG, StartRegistration())

    assert sent(calls) == [telegram.text("nickname-db-typo", nickname="jdoe")]
    assert await telegram.state(TG).get_state() == RegistrationStates.nickname.state


async def test_old_menu_button_from_a_stranger_does_nothing(telegram):
    assert await telegram.press(TG, Menu()) == []
