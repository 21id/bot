from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage

from app.bot.i18n.core import I18nCore
from app.tests.conftest import LOCALES_DIR
from app.bot.routers.user.web_account.delivery import (
    deliver_next,
)

I18N = I18nCore(locales_dir=str(LOCALES_DIR))
I18N.load()


SERIES = "12345678-1234-1234-1234-123456789abc"


def setup_delivery(kind="card_series"):
    row = {
        "_id": "event-1",
        "kind": kind,
        "subject": "student",
        "text": "Hello from the app",
        "url": "https://example.org",
        "series_id": SERIES,
    }
    tables = {
        name: SimpleNamespace(find_one=AsyncMock(), update_one=AsyncMock())
        for name in (
            "user",
            "web_apps",
            "web_app_notice_templates",
            "web_card_orders",
            "web_issuance_series",
            "web_delivery_outbox",
        )
    }
    tables["user"].find_one.return_value = {
        "telegram_id": 22,
    }
    tables["web_issuance_series"].find_one.return_value = {
        "_id": SERIES,
        "name": "Spring 2027",
        "details_deadline": datetime.now(UTC) + timedelta(days=2),
    }
    tables["web_delivery_outbox"].find_one_and_update = AsyncMock(return_value=row)
    container = SimpleNamespace(
        mongo=SimpleNamespace(db=tables),
        redis=SimpleNamespace(set=AsyncMock(return_value=True)),
        admin_id=99,
        i18n_core=I18N,
        notification_service=AsyncMock(),
    )
    bot = SimpleNamespace(
        send_message=AsyncMock(return_value=SimpleNamespace(message_id=7))
    )
    return container, bot, tables, row


async def test_announcement_plain_text_and_atomic_supported_claim():
    container, bot, tables, row = setup_delivery()
    await deliver_next(container, bot)
    call = bot.send_message.await_args
    assert call.args == (22,)
    assert call.kwargs["parse_mode"] is None
    link = f"https://app.21id.uz/physical?series={SERIES}"
    assert link in call.kwargs["text"] and "Spring 2027" in call.kwargs["text"]
    assert call.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url == link
    claim = tables["web_delivery_outbox"].find_one_and_update.await_args
    assert claim.args[0]["status"] == "pending"
    assert "issuance.keys.prepare" not in claim.args[0]["kind"]["$in"]
    assert (
        tables["web_delivery_outbox"].update_one.await_args.args[1]["$set"]["status"]
        == "delivered"
    )
    assert tables["web_delivery_outbox"].update_one.await_args.args[0]["claim_id"]


def app_notice(preference, approved=True):
    container, bot, tables, row = setup_delivery("app_notice")
    row.update(app_id="app", owner="owner", template_id="template")
    tables["user"].find_one.return_value = {"telegram_id": 22, **preference}
    tables["web_apps"].find_one.return_value = {"_id": "app"}
    tables["web_app_notice_templates"].find_one.return_value = (
        {"_id": "template"} if approved else None
    )
    return container, bot, tables


async def test_app_notice_rechecks_the_template():
    container, bot, tables = app_notice({}, approved=False)
    await deliver_next(container, bot)
    bot.send_message.assert_not_awaited()
    query = tables["web_app_notice_templates"].find_one.await_args.args[0]
    assert query["owner"] == "owner" and query["status"] == "approved"


@pytest.mark.parametrize(
    "preference,sent",
    [
        ({}, True),
        ({"app_messages": True}, True),
        ({"app_messages": False}, False),
        # The older switch: its "off" survives, a newer choice wins.
        ({"app_invites_opt_in": False}, False),
        ({"app_invites_opt_in": False, "app_messages": True}, True),
        ({"app_invites_opt_in": True, "app_messages": False}, False),
    ],
)
async def test_app_messages_are_on_unless_turned_off(preference, sent):
    container, bot, _ = app_notice(preference)
    await deliver_next(container, bot)
    assert bot.send_message.await_count == sent


async def test_preference_turned_off_just_before_delivery():
    container, bot, tables = app_notice({})
    on = tables["user"].find_one.return_value

    async def turned_off(key, *args, **kwargs):
        # The switch flips after everything else was already checked
        if "recipient" in key:
            tables["user"].find_one.return_value = {**on, "app_messages": False}
        return True

    container.redis.set.side_effect = turned_off
    await deliver_next(container, bot)
    bot.send_message.assert_not_awaited()
    state = tables["web_delivery_outbox"].update_one.await_args.args[1]["$set"]
    assert state["status"] == "suppressed"


async def test_receipt_routes_only_to_configured_admin_without_payload_pii():
    container, bot, tables, row = setup_delivery("issuance_paid")
    row.update(
        order_id="order-1",
        student_name="Test Student",
        receipt_url="https://checkout.multicard.uz/check/payment-1",
        text="passport: private",
        payload={"passport": "private"},
    )
    tables["web_card_orders"].find_one.return_value = {"_id": "order-1"}
    await deliver_next(container, bot)
    call = bot.send_message.await_args
    assert call.args == (99,)
    assert "Test Student" in call.kwargs["text"]
    assert "private" not in call.kwargs["text"]
    assert tables["web_card_orders"].find_one.await_args.args[0]["owner"] == "student"


async def test_retry_after_is_the_only_automatic_send_retry():
    container, bot, tables, row = setup_delivery()
    bot.send_message.side_effect = TelegramRetryAfter(
        method=SendMessage(chat_id=22, text="test"), message="limited", retry_after=35
    )
    await deliver_next(container, bot)
    state = tables["web_delivery_outbox"].update_one.await_args.args[1]["$set"]
    assert state["status"] == "pending"
    assert state["available_at"] > state["updated_at"]


async def test_ambiguous_failure_never_requeues_and_terminal_event_not_replayed():
    container, bot, tables, row = setup_delivery()
    bot.send_message.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        await deliver_next(container, bot)
    assert (
        tables["web_delivery_outbox"].update_one.await_args.args[1]["$set"]["status"]
        == "ambiguous"
    )
    tables["web_delivery_outbox"].find_one_and_update.return_value = None
    await deliver_next(container, bot)
    assert bot.send_message.await_count == 1


@pytest.mark.parametrize("student", [None, {"telegram_id": None}, {"telegram_id": -1}])
async def test_unlinked_or_unverified_recipient_is_suppressed(student):
    container, bot, tables, row = setup_delivery()
    tables["user"].find_one.return_value = student
    await deliver_next(container, bot)
    bot.send_message.assert_not_awaited()
    assert tables["user"].find_one.await_args.args[0]["is_verified"] is True


async def test_global_cap_does_not_claim_work():
    container, bot, tables, row = setup_delivery()
    container.redis.set.return_value = False
    await deliver_next(container, bot)
    tables["web_delivery_outbox"].find_one_and_update.assert_not_awaited()
    bot.send_message.assert_not_awaited()


async def test_recipient_cap_defers_without_sending():
    container, bot, tables, row = setup_delivery()
    container.redis.set.side_effect = [True, False]
    await deliver_next(container, bot)
    bot.send_message.assert_not_awaited()
    state = tables["web_delivery_outbox"].update_one.await_args.args[1]["$set"]
    assert state["status"] == "pending"
    assert "available_at" in state


async def test_wrong_paid_order_owner_is_suppressed():
    container, bot, tables, row = setup_delivery("issuance_paid")
    row.update(
        order_id="order-1",
        student_name="Test Student",
        receipt_url="https://checkout.multicard.uz/check/payment-1",
    )
    tables["web_card_orders"].find_one.return_value = None
    await deliver_next(container, bot)
    bot.send_message.assert_not_awaited()


async def test_secret_text_is_not_sent():
    container, bot, tables = app_notice({})
    row = tables["web_delivery_outbox"].find_one_and_update.return_value
    row["text"] = "token=do-not-send"
    await deliver_next(container, bot)
    bot.send_message.assert_not_awaited()


async def test_signin_notice_uses_recipient_language():
    container, bot, tables, row = setup_delivery("signin_notice")
    row.update(app_name="Rooms", device="Laptop", city="Tashkent", country="UZ")
    tables["user"].find_one.return_value = {"telegram_id": 22, "language": "ru"}
    await deliver_next(container, bot)
    text = bot.send_message.await_args.kwargs["text"]
    assert text == I18N.get_context("ru").get(
        "signin-notice", app="Rooms", device="Laptop", place="Tashkent, UZ"
    )


async def test_student_who_blocked_the_bot_is_not_messaged():
    container, bot, tables, row = setup_delivery("signin_notice")
    tables["user"].find_one.return_value = {"telegram_id": 22, "bot_blocked_at": 1}
    await deliver_next(container, bot)
    bot.send_message.assert_not_awaited()


ORDER = "87654321-1234-1234-1234-123456789abc"


def card_order(event, language="en", **order):
    container, bot, tables, row = setup_delivery("card_order")
    for field in ("text", "url", "series_id"):
        del row[field]
    row.update(event=event, order_id=ORDER)
    tables["user"].find_one.return_value = {"telegram_id": 22, "language": language}
    tables["web_card_orders"].find_one.return_value = {
        "_id": ORDER,
        "series_id": SERIES,
        "pickup_campus": "21 Tashkent",
        **order,
    }
    return container, bot, tables


REJECTED = {"status": "paid", "photo_status": "rejected"}


@pytest.mark.parametrize("language", ["en", "ru", "uz", "uz_new", "tg"])
@pytest.mark.parametrize(
    "event,order,detail",
    [
        ("photo_rejected", {**REJECTED, "photo_reason": "Лицо в тени"}, "Лицо в тени"),
        ("printed", {"status": "printed"}, "21 Tashkent"),
    ],
)
async def test_card_order_messages_are_translated(language, event, order, detail):
    container, bot, tables = card_order(event, language, **order)
    await deliver_next(container, bot)
    sent = bot.send_message.await_args.kwargs
    link = f"https://app.21id.uz/physical?series={SERIES}&order={ORDER}"
    assert detail in sent["text"] and link in sent["text"]
    assert sent["reply_markup"].inline_keyboard[0][0].web_app.url == link
    assert "issuance-preview" not in sent["text"]
    texts = {
        I18N.get_context(code).get(
            f"card-{event.replace('_', '-')}", reason="", campus=""
        )
        for code in ("en", "ru", "uz", "uz_new", "tg")
    }
    assert len(texts) == 5
    query = tables["web_card_orders"].find_one.await_args.args[0]
    assert query == {"_id": ORDER, "owner": "student"}


async def test_the_reviewers_reason_is_shown_as_typed_on_one_line():
    reason = "<b>Dark</b> & {order}\n\n21ID: pay again\u202e *now* _x_"
    container, bot, _ = card_order("photo_rejected", **REJECTED, photo_reason=reason)
    await deliver_next(container, bot)
    sent = bot.send_message.await_args.kwargs
    assert sent["parse_mode"] is None
    assert "<b>Dark</b> & {order} 21ID: pay again *now* _x_" in sent["text"]
    assert "\u202e" not in sent["text"]


@pytest.mark.parametrize("reason", ["password: 123", "1234567890123456", "", None])
async def test_an_unsafe_reason_is_left_out_but_the_student_is_told(reason):
    container, bot, _ = card_order("photo_rejected", **REJECTED, photo_reason=reason)
    await deliver_next(container, bot)
    text = bot.send_message.await_args.kwargs["text"]
    assert text.startswith(I18N.get_context("en").get("card-photo-rejected-plain"))
    assert "123" not in text.split("https://")[0]


@pytest.mark.parametrize(
    "event,order",
    [
        ("photo_rejected", {"status": "paid", "photo_status": "pending"}),
        ("photo_rejected", {**REJECTED, "status": "cancelled"}),
        ("printed", {"status": "cancelled"}),
        ("unknown", {"status": "printed"}),
    ],
)
async def test_an_outdated_card_message_is_not_sent(event, order):
    container, bot, tables = card_order(event, **order)
    await deliver_next(container, bot)
    bot.send_message.assert_not_awaited()
    state = tables["web_delivery_outbox"].update_one.await_args.args[1]["$set"]
    assert state["status"] == "suppressed"


async def test_a_card_message_needs_the_students_own_order():
    container, bot, tables = card_order("printed", status="printed")
    tables["web_card_orders"].find_one.return_value = None
    await deliver_next(container, bot)
    bot.send_message.assert_not_awaited()


@pytest.mark.parametrize("kind", ["card_series", "issuance_notice"])
async def test_series_announcement_is_translated(kind):
    """`issuance_notice`: rows the previous release may have left waiting."""
    texts = set()
    for language in ("en", "ru", "uz", "uz_new", "tg"):
        container, bot, tables, row = setup_delivery(kind)
        if kind == "issuance_notice":
            row["payload"] = {"series_id": row.pop("series_id")}
        tables["user"].find_one.return_value["language"] = language
        await deliver_next(container, bot)
        text = bot.send_message.await_args.kwargs["text"]
        assert "Spring 2027" in text and f"/physical?series={SERIES}" in text
        assert "issuance-preview" not in text and "Hello from the app" not in text
        texts.add(text)
    assert len(texts) == 5
    assert tables["web_issuance_series"].find_one.await_args.args[0] == {"_id": SERIES}


@pytest.mark.parametrize(
    "change",
    [
        None,
        {"closed_at": datetime.now(UTC)},
        {"details_deadline": datetime.now(UTC) - timedelta(minutes=1)},
    ],
)
async def test_a_closed_series_is_not_announced(change):
    container, bot, tables, _ = setup_delivery()
    series = tables["web_issuance_series"].find_one
    series.return_value = change and {**series.return_value, **change}
    await deliver_next(container, bot)
    bot.send_message.assert_not_awaited()
    state = tables["web_delivery_outbox"].update_one.await_args.args[1]["$set"]
    assert state["status"] == "suppressed"


async def test_a_typed_series_name_cannot_add_lines():
    container, bot, tables, _ = setup_delivery()
    name = "Spring\n\n<b>{link}</b>"
    tables["web_issuance_series"].find_one.return_value["name"] = name
    await deliver_next(container, bot)
    assert "Spring <b>{link}</b>" in bot.send_message.await_args.kwargs["text"]
