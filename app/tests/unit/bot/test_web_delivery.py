from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.exceptions import TelegramRetryAfter
from aiogram.methods import SendMessage

from app.bot.i18n.core import I18nCore
from app.tests.conftest import LOCALES_DIR
from app.bot.routers.user.web_account.delivery import (
    CARDS_URL,
    PREVIEW_URL,
    deliver_next,
)

I18N = I18nCore(locales_dir=str(LOCALES_DIR))
I18N.load()


def setup_delivery(kind="issuance_notice"):
    row = {
        "_id": "event-1",
        "kind": kind,
        "subject": "student",
        "text": "Applications open",
        "url": CARDS_URL,
        "preview_url": PREVIEW_URL,
        "payload": {"series_id": "12345678-1234-1234-1234-123456789abc"},
    }
    tables = {
        name: SimpleNamespace(find_one=AsyncMock(), update_one=AsyncMock())
        for name in (
            "user",
            "web_apps",
            "web_app_notice_templates",
            "web_card_orders",
            "web_delivery_outbox",
        )
    }
    tables["user"].find_one.return_value = {
        "telegram_id": 22,
        "app_invites_opt_in": True,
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
    link = "https://app.21id.uz/physical?series=12345678-1234-1234-1234-123456789abc"
    assert link in call.kwargs["text"] and PREVIEW_URL in call.kwargs["text"]
    assert call.kwargs["reply_markup"].inline_keyboard[0][0].web_app.url == link
    claim = tables["web_delivery_outbox"].find_one_and_update.await_args
    assert claim.args[0]["status"] == "pending"
    assert "issuance.keys.prepare" not in claim.args[0]["kind"]["$in"]
    assert (
        tables["web_delivery_outbox"].update_one.await_args.args[1]["$set"]["status"]
        == "delivered"
    )
    assert tables["web_delivery_outbox"].update_one.await_args.args[0]["claim_id"]


@pytest.mark.parametrize("opt_in,approved", [(False, True), (True, False)])
async def test_app_notice_rechecks_opt_in_and_template(opt_in, approved):
    container, bot, tables, row = setup_delivery("app_notice")
    row.update(app_id="app", owner="owner", template_id="template")
    tables["user"].find_one.return_value["app_invites_opt_in"] = opt_in
    tables["web_apps"].find_one.return_value = {"_id": "app"}
    tables["web_app_notice_templates"].find_one.return_value = (
        {"_id": "template"} if approved else None
    )
    await deliver_next(container, bot)
    bot.send_message.assert_not_awaited()
    assert (
        tables["web_app_notice_templates"].find_one.await_args.args[0]["owner"]
        == "owner"
    )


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
    container, bot, tables, row = setup_delivery()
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
