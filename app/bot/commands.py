"""Command menus Telegram shows, per language and chat type."""

import sentry_sdk

from app.bot.i18n.core import I18nCore

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from aiogram.types import (
    BotCommand,
    BotCommandScopeAllChatAdministrators,
    BotCommandScopeAllPrivateChats,
    BotCommandScopeChat,
)

PRIVATE = (
    "start",
    "find",
    "settings",
    "suggest",
    "help",
    "scan",
    "mass_invite",
    "cancel",
)
GROUP_ADMIN = (
    "base_create",
    "list_settings",
    "manual_mention",
    "set_id_topic",
    "set_title",
    "set_description",
    "set_join_desc",
    "set_join_link",
    "allow_core",
    "allow_intensive",
    "warn",
    "unwarn",
    "warns",
    "resetwarns",
    "warnlimit",
    "warnaction",
    "captcha",
    "newlink",
    "links",
    "revokelink",
)
ADMIN = (*PRIVATE, "admin", "notification_pause", "search_notice")
# Telegram language code -> bot locale; None is the default for everyone else
LANGUAGES = ((None, "en"), ("ru", "ru"), ("uz", "uz_new"), ("tg", "tg"))


async def set_commands(bot: Bot, core: I18nCore, admin_id: int) -> None:
    """Publish the command lists; a failure must not stop the bot."""
    scopes = (
        (BotCommandScopeAllPrivateChats(), PRIVATE),
        (BotCommandScopeAllChatAdministrators(), GROUP_ADMIN),
        (BotCommandScopeChat(chat_id=admin_id), ADMIN),
    )
    for scope, names in scopes:
        for language_code, locale in LANGUAGES:
            i18n = core.get_context(locale)
            commands = [
                BotCommand(
                    command=name,
                    description=i18n.get(f"cmd-{name.replace('_', '-')}"),
                )
                for name in names
            ]
            try:
                await bot.set_my_commands(
                    commands, scope=scope, language_code=language_code
                )
            except TelegramAPIError as e:
                # The admin scope fails until the admin has opened the bot
                sentry_sdk.capture_exception(e)
