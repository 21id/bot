"""Group behaviour: administrators, warnings, protections and membership."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256

from app.bot.routers.chat.community import captcha

import pytest
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from bson import ObjectId

from .telegram import (
    BOT_ID,
    GROUP,
    administrator,
    left,
    member,
    named,
    owner,
    person,
    restricted,
    sent,
)

BOSS, BOB, EVE, MOD = 11, 22, 33, 44


@pytest.fixture
async def group(telegram, migrated_mongo):
    """A configured group owned by BOSS with BOB as a plain student member."""
    boss = await telegram.student(BOSS, "boss")
    bob = await telegram.student(BOB, "bob", telegram_username="bobby")
    chat = await telegram.container.chat_service.register(GROUP, "Group")
    await migrated_mongo.db["chat"].update_one(
        {"chat_id": GROUP}, {"$set": {"owner_id": ObjectId(str(boss.id))}}
    )
    telegram.session.members = {
        BOSS: owner(BOSS),
        MOD: administrator(MOD, can_restrict_members=True),
        BOT_ID: administrator(BOT_ID, can_invite_users=True),
    }

    class Group:
        community_id = chat.community_id
        db = migrated_mongo.db

        async def say(self, user, text=None, **fields):
            return await telegram.send(user, text, chat_id=GROUP, **fields)

        async def configure(self, **values):
            await self.db["chat"].update_one({"chat_id": GROUP}, {"$set": values})

        async def current(self):
            return await telegram.container.chat_service.get_by_telegram_id(GROUP)

    group = Group()
    group.boss, group.bob, group.tg = boss, bob, telegram
    return group


def reply_to(user_id, **extra):
    return {
        "reply_to_message": {
            "message_id": 5,
            "date": datetime.now(UTC),
            "chat": {"id": GROUP, "type": "supergroup"},
            "from": person(user_id),
            "text": "hi",
            **extra,
        }
    }


# - - - warnings - - -


async def test_warnings_count_up_and_mute_at_the_limit(group):
    t = group.tg
    calls = await group.say(BOSS, "/warn spam", **reply_to(BOB))
    assert sent(calls) == [
        t.text("warn-done", name="bob", count=1, limit=3, reason="spam")
    ]
    await group.say(MOD, "/warn bob flood")
    calls = await group.say(BOSS, "/warns @bobby")
    assert sent(calls) == [
        t.text("warn-list", name="bob", count=2, limit=3) + "\n1. spam\n2. flood"
    ]
    assert not named(calls, "RestrictChatMember")

    calls = await group.say(BOSS, "/warn bob")

    mute = named(calls, "RestrictChatMember")[0]
    assert mute.user_id == BOB and not mute.permissions.can_send_messages
    assert mute.until_date > datetime.now(UTC) + timedelta(hours=23)
    assert sent(calls) == [
        t.text("warn-mute", name="bob", count=3, limit=3, reason="-")
    ]
    history = [row["action"] async for row in group.db["community_moderation"].find()]
    assert history.count("warn") == 3 and history.count("warn_mute") == 1
    assert await group.db["community_warnings"].count_documents({"active": True}) == 0


@pytest.mark.parametrize(
    ("action", "method"),
    [("ban", "BanChatMember"), ("kick", "UnbanChatMember")],
)
async def test_chosen_warning_action_is_applied(group, action, method):
    calls = await group.say(BOSS, f"/warnaction {action}")
    assert sent(calls) == [group.tg.text("community-setting-saved")]
    await group.say(BOSS, "/warnlimit 1")

    calls = await group.say(BOSS, "/warn bob rude")

    assert named(calls, method)[0].user_id == BOB
    assert sent(calls) == [
        group.tg.text(f"warn-{action}", name="bob", count=1, limit=1, reason="rude")
    ]


async def test_warning_stays_active_when_telegram_refuses_the_action(group):
    await group.say(BOSS, "/warnlimit 1")
    group.tg.session.errors["RestrictChatMember"] = TelegramBadRequest

    calls = await group.say(BOSS, "/warn bob rude")

    assert sent(calls) == [
        group.tg.text("warn-action-failed", name="bob", count=1, limit=1, reason="rude")
    ]
    assert await group.db["community_warnings"].count_documents({"active": True}) == 1


async def test_unwarn_and_reset_remove_warnings(group):
    t = group.tg
    for reason in ("a", "b"):
        await group.say(BOSS, f"/warn bob {reason}")

    calls = await group.say(BOSS, "/unwarn bob")
    assert sent(calls) == [t.text("warn-count", name="bob", count=1, limit=3)]
    active = await group.db["community_warnings"].find_one({"active": True})
    assert active["reason"] == "a"

    calls = await group.say(BOSS, "/resetwarns bob")
    assert sent(calls) == [t.text("warn-count", name="bob", count=0, limit=3)]
    calls = await group.say(BOSS, "/unwarn bob")
    assert sent(calls) == [t.text("warn-count", name="bob", count=0, limit=3)]
    removals = await group.db["community_moderation"].count_documents(
        {"action": {"$in": ["unwarn", "resetwarns"]}}
    )
    assert removals == 2


@pytest.mark.parametrize("command", ["/warn", "/warn nobody", "/warn @ghost", "/warns"])
async def test_warning_without_a_resolvable_target_explains_usage(group, command):
    calls = await group.say(BOSS, command)
    assert sent(calls) == [group.tg.text("warn-usage")]


async def test_warning_a_channel_post_is_refused(group):
    calls = await group.say(
        BOSS,
        "/warn",
        **reply_to(BOB, sender_chat={"id": -1, "type": "channel", "title": "c"}),
    )
    assert sent(calls) == [group.tg.text("warn-usage")]


async def test_administrators_and_the_bot_cannot_be_warned(group):
    for target in (MOD, BOT_ID):
        calls = await group.say(BOSS, "/warn", **reply_to(target))
        assert sent(calls) == [group.tg.text("warn-protected")]
    group.tg.session.errors["GetChatMember"] = lambda m: (
        TelegramBadRequest(method=m, message="no") if m.user_id == EVE else None
    )
    calls = await group.say(BOSS, "/warn", **reply_to(EVE))
    assert sent(calls) == [group.tg.text("warn-usage")]
    assert await group.db["community_warnings"].count_documents({}) == 0


async def test_only_restricting_admins_may_warn_or_configure(group):
    group.tg.session.members[EVE] = administrator(EVE, can_delete_messages=True)
    for user, command in ((BOB, "/warn boss"), (EVE, "/warnlimit 1")):
        calls = await group.say(user, command)
        assert sent(calls) == [group.tg.text("community-admin-only")]
    calls = await group.say(
        BOSS, "/warn bob", sender_chat={"id": GROUP, "type": "supergroup"}
    )
    assert sent(calls) == [group.tg.text("community-post-openly")]
    assert (await group.current()).moderation.warn_limit == 3


@pytest.mark.parametrize(
    ("command", "key"),
    [
        ("/warnlimit 0", "usage-warnlimit"),
        ("/warnlimit 21", "usage-warnlimit"),
        ("/warnaction shout", "usage-warnaction"),
        ("/captcha", "usage-captcha"),
        ("/captcha on 5", "usage-captcha"),
    ],
)
async def test_invalid_settings_change_nothing(group, command, key):
    before = (await group.current()).moderation
    calls = await group.say(BOSS, command)
    assert sent(calls) == [group.tg.text(key)]
    assert (await group.current()).moderation == before


async def test_captcha_can_be_switched_with_a_timeout(group):
    await group.say(BOSS, "/captcha on 60")
    moderation = (await group.current()).moderation
    assert moderation.captcha and moderation.captcha_timeout == 60
    await group.say(BOSS, "/captcha off")
    assert not (await group.current()).moderation.captcha


# - - - message protections - - -


async def test_flooding_messages_are_deleted_but_never_an_admins(group):
    await group.configure(**{"moderation.anti_spam": True})
    deleted = []
    for user in (BOB, BOSS):
        for n in range(8):
            calls = await group.say(user, f"m{n}")
            deleted += [(user, n) for _ in named(calls, "DeleteMessage")]
    assert deleted == [(BOB, 6), (BOB, 7)]


async def test_service_notices_are_removed_when_enabled(group):
    calls = await group.say(BOSS, new_chat_title="x")
    assert not named(calls, "DeleteMessage")
    await group.configure(**{"moderation.delete_service_messages": True})
    group.tg.session.errors["DeleteMessage"] = TelegramForbiddenError
    calls = await group.say(BOSS, new_chat_title="y")
    assert named(calls, "DeleteMessage")


# - - - administrator commands - - -


async def test_chat_settings_commands_persist_and_are_listed(group):
    t = group.tg
    await group.say(BOSS, "/allow_intensive yes")
    await group.say(BOSS, "/allow_core no")
    await group.say(BOSS, "/set_title New title")
    await group.say(BOSS, "/set_description About us")
    await group.say(BOSS, "/set_join_desc Welcome!")
    calls = await group.say(
        BOSS, "/set_id_topic", is_topic_message=True, message_thread_id=77
    )
    assert sent(calls) == [t.text("chat-admin-topic-set")]
    chat = await group.current()
    assert (chat.intensive_allowed, chat.core_allowed) == (True, False)
    assert (chat.title, chat.description, chat.desc_on_join, chat.id_topic_id) == (
        "New title",
        "About us",
        "Welcome!",
        77,
    )
    listing = sent(await group.say(BOSS, "/list_settings"))[0]
    assert "Intensive: ✅" in listing and "Core: ❌" in listing
    assert "Message on join: Welcome!" in listing

    await group.say(BOSS, "/disable_description")
    calls = await group.say(BOSS, "/disable_join_desc")
    assert sent(calls) == [t.text("chat-admin-description-removed")]
    chat = await group.current()
    assert chat.description is None and chat.desc_on_join is None


async def test_invalid_admin_arguments_are_explained(group):
    for command in ("/allow_core maybe", "/allow_intensive maybe"):
        assert "Invalid action" in sent(await group.say(BOSS, command))[0]
    calls = await group.say(BOSS, "/set_id_topic")
    assert sent(calls) == [group.tg.text("chat-admin-not-topic")]
    calls = await group.say(BOSS, "/set_join_link")
    assert sent(calls) == [group.tg.text("chat-admin-join-link-usage")]


async def test_join_link_is_private_for_public_communities(group):
    invite = "https://t.me/+abcdefghijklmnop"
    calls = await group.say(BOSS, f"/set_join_link {invite}")
    assert sent(calls) == [group.tg.text("chat-admin-join-link-set", link=invite)]
    await group.configure(visibility="public")
    calls = await group.say(BOSS, f"/set_join_link {invite}")
    assert sent(calls) == [group.tg.text("chat-admin-join-link-private", link=invite)]
    calls = await group.say(BOSS, "/set_join_link http://evil")
    assert sent(calls) == [
        group.tg.text("chat-admin-join-link-usage", link="http://evil")
    ]


async def test_base_create_enables_an_unconfigured_chat_once(group):
    await group.configure(is_configured=False)
    calls = await group.say(BOSS, "/base_create")
    assert sent(calls) == [group.tg.text("chat-admin-created")]
    assert (await group.current()).is_configured
    calls = await group.say(BOSS, "/base_create")
    assert sent(calls) == [group.tg.text("chat-admin-exists")]


async def test_members_cannot_use_admin_commands(group):
    calls = await group.say(BOB, "/set_title Mine")
    assert not sent(calls)
    assert (await group.current()).title == "Group"


async def test_manual_mention_posts_a_card_and_remembers_it(group):
    calls = await group.say(BOSS, "/manual_mention @Bob")
    assert "bob" in sent(calls)[0]
    post = await group.db["community_id_post"].find_one({"chat_id": GROUP})
    assert str(post["user_id"]) == str(group.bob.id)

    calls = await group.say(BOSS, "/manual_mention <x>")
    assert sent(calls) == [
        group.tg.text("manual-mention-not-found", nickname="&lt;x&gt;")
    ]


# - - - attaching and announcement consent - - -


async def test_owner_attaches_a_prepared_community(group):
    token = "c_" + "t" * 32
    await group.db["community_drafts"].insert_one(
        {"_id": "new-uuid", "owner_id": ObjectId(str(group.boss.id))}
    )
    await group.db["community_attach"].insert_one(
        {
            "_id": sha256(token.encode()).hexdigest(),
            "community_id": "new-uuid",
            "user_id": ObjectId(str(group.boss.id)),
            "expires_at": datetime.now(UTC) + timedelta(hours=1),
        }
    )
    await group.db["chat"].delete_many({})
    group.tg.session.admins = [owner(BOSS), administrator(BOB)]

    calls = await group.say(BOB, f"/start {token}")
    assert sent(calls) == [group.tg.text("community-attach-failed")]
    calls = await group.say(BOSS, f"/start {token}")
    assert sent(calls) == [group.tg.text("community-attached")]

    chat = await group.current()
    assert chat.community_id == "new-uuid" and str(chat.owner_id) == str(group.boss.id)
    assert [str(i) for i in chat.telegram_manager_ids] == [str(group.boss.id)]
    calls = await group.say(BOSS, f"/start {token}")
    assert sent(calls) == [group.tg.text("community-attach-failed")]


async def test_attach_fails_when_telegram_cannot_confirm_the_owner(group):
    group.tg.session.errors["GetChatMember"] = TelegramBadRequest
    calls = await group.say(BOSS, "/start c_" + "z" * 32)
    assert sent(calls) == [group.tg.text("community-attach-failed")]


async def test_announcement_consent_follows_the_student(group):
    t = group.tg
    await group.db["community_membership"].insert_one(
        {
            "community_id": group.community_id,
            "user_id": ObjectId(str(group.bob.id)),
            "is_current": True,
        }
    )
    calls = await group.say(BOB, "/community_announcements maybe")
    assert sent(calls) == [t.text("community-announcements-usage")]
    calls = await group.say(BOB, "/community_announcements on")
    assert sent(calls) == [t.text("community-announcements-on")]
    row = await group.db["community_membership"].find_one()
    assert row["announcements_opt_in"] is True

    calls = await t.send(BOB, "/community_announcements on")
    assert sent(calls) == [t.text("community-announcements-private-usage")]
    calls = await t.send(BOB, "/community_announcements off")
    assert sent(calls) == [t.text("community-announcements-private-off")]
    row = await group.db["community_membership"].find_one()
    assert row["announcements_opt_in"] is False


# - - - membership updates - - -


async def update(group, old, new, actor=None, kind="chat_member"):
    event = {
        "chat": {"id": GROUP, "type": "supergroup", "title": "Group"},
        "from": person(actor or new.user.id),
        "date": datetime.now(UTC),
        "old_chat_member": old,
        "new_chat_member": new,
    }
    return await group.tg.feed(**{kind: event})


async def test_join_and_leave_are_recorded_and_greeted_once(group):
    await group.configure(id_topic_id=7, desc_on_join="Read the rules")
    group.tg.container.s21api_client.get_student_by_nickname.return_value = None

    calls = await update(group, left(BOB), member(BOB))

    dm = sent(calls, BOB)
    assert len(dm) == 1 and "Read the rules" in dm[0]
    assert named(calls, "SendMessage")[0].message_thread_id == 7
    row = await group.db["community_membership"].find_one()
    assert row["is_current"] is True
    users = group.tg.container.user_service
    assert group.community_id in (await users.get_by_telegram_id(BOB)).communities

    await update(group, member(BOB), left(BOB))
    row = await group.db["community_membership"].find_one()
    assert row["is_current"] is False
    assert not (await users.get_by_telegram_id(BOB)).communities


async def test_service_messages_record_members_too(group):
    await group.say(BOB, new_chat_members=[person(BOB)])
    row = await group.db["community_membership"].find_one()
    assert row["is_current"] is True
    await group.say(BOB, left_chat_member=person(BOB))
    row = await group.db["community_membership"].find_one()
    assert row["is_current"] is False


async def test_joining_bots_are_banned_only_with_the_filter(group):
    calls = await group.say(BOSS, new_chat_members=[person(555, is_bot=True)])
    assert not named(calls, "BanChatMember")
    await group.configure(**{"moderation.anti_bots": True})
    calls = await group.say(
        BOSS, new_chat_members=[person(555, is_bot=True), person(BOT_ID)]
    )
    assert [c.user_id for c in named(calls, "BanChatMember")] == [555]
    group.tg.session.errors["BanChatMember"] = TelegramForbiddenError
    calls = await group.say(BOSS, new_chat_members=[person(556, is_bot=True)])
    assert named(calls, "BanChatMember")


async def test_bot_status_changes_discover_and_disable_the_group(group):
    group.tg.session.admins = [owner(BOSS)]
    await update(
        group, left(BOT_ID), administrator(BOT_ID), actor=BOSS, kind="my_chat_member"
    )
    chat = await group.current()
    assert [str(i) for i in chat.telegram_manager_ids] == [str(group.boss.id)]

    await update(
        group, administrator(BOT_ID), left(BOT_ID), actor=BOSS, kind="my_chat_member"
    )
    chat = await group.current()
    assert chat.telegram_active is False and chat.telegram_manager_ids == []

    await update(group, left(BOT_ID), member(BOT_ID), actor=BOSS, kind="my_chat_member")
    assert (await group.current()).telegram_active


async def test_role_changes_resync_managers(group):
    users = group.tg.container.user_service
    group.tg.session.admins = [administrator(BOB, can_restrict_members=True)]
    await update(group, member(BOB), administrator(BOB), actor=BOSS)
    bob = await users.get_by_telegram_id(BOB)
    assert [str(i) for i in (await group.current()).telegram_manager_ids] == [
        str(bob.id)
    ]
    group.tg.session.admins = []
    await update(group, administrator(BOB), left(BOB), actor=BOSS)
    assert (await group.current()).telegram_manager_ids == []


# - - - captcha - - -


async def challenge(group):
    return await group.db["community_captcha"].find_one()


def button(doc, correct=True):
    index = next(
        i
        for i, option in enumerate(doc["options"])
        if (option == doc["code"]) is correct
    )
    return f"{captcha.CALLBACK}{doc['_id']}:{index}"


async def join_with_captcha(group):
    await group.configure(**{"moderation.captcha": True})
    group.tg.session.members[EVE] = member(EVE)
    return await update(group, left(EVE), member(EVE))


async def test_new_member_is_muted_until_the_right_button(group):
    calls = await join_with_captcha(group)
    assert not named(calls, "RestrictChatMember")[0].permissions.can_send_messages
    doc = await challenge(group)

    calls = await group.tg.press(EVE, button(doc))

    assert named(calls, "AnswerCallbackQuery")[0].text == group.tg.text(
        "captcha-passed", chat_title=""
    )
    assert named(calls, "RestrictChatMember")[0].permissions.can_send_messages
    assert await challenge(group) is None


async def test_wrong_captcha_answer_removes_the_member(group):
    await join_with_captcha(group)
    doc = await challenge(group)

    calls = await group.tg.press(EVE, button(doc, correct=False))

    assert named(calls, "BanChatMember")[0].user_id == EVE
    calls = await group.tg.press(EVE, button(doc))
    assert named(calls, "AnswerCallbackQuery")[0].text == group.tg.text(
        "captcha-expired"
    )


async def test_member_who_never_started_the_bot_is_sent_to_it(group):
    group.tg.session.errors["SendMessage"] = lambda m: (
        TelegramForbiddenError(method=m, message="no") if m.chat_id == EVE else None
    )
    calls = await join_with_captcha(group)
    prompt = named(calls, "SendMessage")[-1]
    assert prompt.chat_id == GROUP
    assert prompt.reply_markup.inline_keyboard[0][0].url.endswith(f"start=cap_{GROUP}")

    del group.tg.session.errors["SendMessage"]
    calls = await group.tg.send(EVE, f"/start cap_{GROUP}")
    assert (await challenge(group))["code"] in sent(calls, EVE)[0]
    calls = await group.tg.send(BOB, f"/start cap_{GROUP}")
    assert sent(calls) == [group.tg.text("captcha-expired")]


async def test_member_is_unmuted_when_no_question_can_be_delivered(group):
    group.tg.session.errors["SendMessage"] = TelegramForbiddenError
    calls = await join_with_captcha(group)
    assert named(calls, "RestrictChatMember")[-1].permissions.can_send_messages
    assert await challenge(group) is None


async def test_overdue_captcha_is_failed_by_the_sweeper(group):
    await join_with_captcha(group)
    await group.db["community_captcha"].update_one(
        {}, {"$set": {"expires_at": datetime.now(UTC) - timedelta(seconds=1)}}
    )
    group.tg.session.members[EVE] = restricted(EVE, is_member=True)
    start = len(group.tg.session.calls)

    assert await captcha.sweep_once(group.tg.container, group.tg.bot)

    assert named(group.tg.session.calls[start:], "BanChatMember")[0].user_id == EVE
    assert await challenge(group) is None
    assert not await captcha.sweep_once(group.tg.container, group.tg.bot)


# - - - join requests - - -


async def request_join(group, user, invite_link=None):
    event = {
        "chat": {"id": GROUP, "type": "supergroup", "title": "Group"},
        "from": person(user),
        "user_chat_id": user,
        "date": datetime.now(UTC),
    }
    if invite_link:
        event["invite_link"] = {
            "invite_link": invite_link,
            "creator": person(BOT_ID),
            "creates_join_request": True,
            "is_primary": False,
            "is_revoked": False,
        }
    return await group.tg.feed(chat_join_request=event)


async def test_verified_student_is_approved_and_welcomed(group):
    group.tg.container.s21api_client.get_student_by_nickname.return_value = None
    calls = await request_join(group, BOB)
    assert named(calls, "ApproveChatJoinRequest")[0].user_id == BOB
    assert sent(calls, BOB) == [
        group.tg.text("chat-join-welcome", nickname="bob", chat_title="Group")
    ]


async def test_stranger_is_asked_to_verify(group):
    calls = await request_join(group, EVE)
    assert sent(calls, EVE) == [
        group.tg.text("join-request-verify", chat_title="Group")
    ]
    assert not named(calls, "ApproveChatJoinRequest")


async def test_excluded_track_is_declined_with_the_rules(group):
    group.tg.container.s21api_client.get_student_by_nickname.return_value = None
    await group.configure(core_allowed=False)
    calls = await request_join(group, BOB)
    assert named(calls, "DeclineChatJoinRequest")
    assert sent(calls, BOB) == [
        group.tg.text(
            "nickname-chat-denied",
            nickname="bob",
            chat_title="Group",
            intensive="❌",
            core="❌",
        )
    ]


async def test_unconfigured_chat_declines(group):
    await group.configure(is_configured=False)
    calls = await request_join(group, BOB)
    assert named(calls, "DeclineChatJoinRequest")
    assert sent(calls, BOB) == [
        group.tg.text("chat-not-configured", chat_title="Group")
    ]
    group.tg.session.errors["DeclineChatJoinRequest"] = TelegramBadRequest
    calls = await request_join(group, BOB)
    assert not sent(calls)


async def test_failed_approval_tells_the_student(group):
    group.tg.container.s21api_client.get_student_by_nickname.return_value = None
    group.tg.session.errors["ApproveChatJoinRequest"] = TelegramBadRequest
    calls = await request_join(group, BOB)
    assert sent(calls, BOB) == [group.tg.text("join-request-error")]


async def test_captcha_guards_join_requests(group):
    group.tg.container.s21api_client.get_student_by_nickname.return_value = None
    await group.configure(**{"moderation.captcha": True})
    calls = await request_join(group, BOB)
    assert not named(calls, "ApproveChatJoinRequest")
    doc = await challenge(group)
    assert doc["kind"] == "request"

    calls = await group.tg.press(BOB, button(doc))
    assert named(calls, "ApproveChatJoinRequest")[0].user_id == BOB

    await group.tg.container.redis.flushdb()
    await request_join(group, BOB)
    doc = await challenge(group)
    calls = await group.tg.press(BOB, button(doc, correct=False))
    assert named(calls, "DeclineChatJoinRequest")[0].user_id == BOB
    calls = await request_join(group, BOB)
    assert named(calls, "DeclineChatJoinRequest")
    assert await challenge(group) is None


# - - - private links - - -


async def make_link(group, args="Friends wave=24_03_TAS uses=1 days=3"):
    calls = await group.say(BOSS, f"/newlink {args}")
    return calls, await group.db["web_community_join_links"].find_one()


async def test_owner_creates_lists_and_revokes_a_filtered_link(group):
    t = group.tg
    calls, row = await make_link(group)
    url = f"https://community.21id.uz/{row['code']}"
    assert sent(calls) == [t.text("link-created", url=url, label="Friends")]
    assert row["rules"]["waves"] == ["24_03_TAS"] and row["max_uses"] == 1
    assert (await group.db["chat"].find_one())["managed_join_links"] is True

    calls = await group.say(BOSS, "/links")
    assert sent(calls) == [f"Friends · {url} · 0/1"]
    calls = await group.say(BOSS, f"/revokelink {url}")
    assert sent(calls) == [t.text("link-revoked")]
    calls = await group.say(BOSS, "/links")
    assert sent(calls) == [t.text("links-empty")]
    calls = await group.say(BOSS, "/revokelink nope")
    assert sent(calls) == [t.text("usage-revokelink")]


async def test_link_commands_are_for_the_owner_only(group):
    for command in ("/newlink x", "/links", "/revokelink x"):
        calls = await group.say(MOD, command)
        assert sent(calls) == [group.tg.text("link-owner-only")]
    calls = await group.say(
        BOSS, "/links", sender_chat={"id": GROUP, "type": "supergroup"}
    )
    assert sent(calls) == [group.tg.text("link-owner-only")]


async def test_link_errors_are_reported(group):
    calls = await group.say(BOSS, "/newlink campus=")
    assert sent(calls) == [group.tg.text("usage-newlink")]
    group.tg.session.errors["CreateChatInviteLink"] = TelegramBadRequest
    calls = await group.say(BOSS, "/newlink x")
    assert sent(calls) == [group.tg.text("link-failed")]
    job = await group.db["web_community_join_link_jobs"].find_one()
    assert job["status"] == "failed"


async def test_private_link_admits_only_matching_students(group):
    t = group.tg
    t.container.s21api_client.get_student_by_nickname.return_value = None
    _, row = await make_link(group)
    deep = f"/start j_{row['code']}"

    calls = await t.send(EVE, deep)
    assert sent(calls) == [t.text("link-verify-first")]
    calls = await t.send(BOB, deep)
    assert sent(calls) == [t.text("link-ready", chat_title="Group")]
    message = named(calls, "SendMessage")[0]
    assert message.protect_content
    assert message.reply_markup.inline_keyboard[0][0].url == row["invite_link"]
    assert await t.send(BOB, deep) == [], "one answer every two seconds"

    calls = await request_join(group, BOB, row["invite_link"])
    assert named(calls, "ApproveChatJoinRequest")
    # The single use is taken: another student is refused
    carol = await t.student(55, "carol")
    calls = await request_join(group, 55, row["invite_link"])
    assert named(calls, "DeclineChatJoinRequest") and carol
    calls = await t.send(66, deep)
    assert sent(calls) == [t.text("link-invalid")]


async def test_private_link_rejects_the_wrong_wave(group):
    t = group.tg
    t.container.s21api_client.get_student_by_nickname.return_value = None
    _, row = await make_link(group, "Old wave=23_01_TAS")

    calls = await t.send(BOB, f"/start j_{row['code']}")

    assert sent(calls) == [t.text("link-denied", chat_title="Group")]
    calls = await request_join(group, BOB, row["invite_link"])
    assert named(calls, "DeclineChatJoinRequest")
    calls = await t.send(EVE, "/start j_" + "q" * 12)
    assert sent(calls) == [t.text("link-invalid")]
