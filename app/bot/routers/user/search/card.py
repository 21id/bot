from app.bootstrap import Container
from app.bot.i18n.core import I18nContext
from app.bot.routers.user.registration.keyboards import student_deeplink
from app.bot.routers.user.search.callback import AskStudent
from app.domain.notification.service import Contacts
from app.domain.user.user import User

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup


def contact_lines(contacts: Contacts) -> list[str]:
    """Format the contacts a student may see."""
    lines = []
    if contacts.telegram:
        lines.append(f"💬 Telegram: @{contacts.telegram}")
    if contacts.phone:
        lines.append(f"📞 {contacts.phone}")
    lines.extend(f"🔗 {label}: {value}" for label, value in contacts.other)
    return lines


async def student_card(
    container: Container,
    bot: Bot,
    student: User,
    i18n: I18nContext,
    *,
    viewer_id: str,
    private: bool,
) -> tuple[str, InlineKeyboardMarkup]:
    """Describe a searched student with the actions available on them."""
    if student.is_staff:
        role = i18n.get(f"staff-{student.account_type}")
        lines = [i18n.get("find-staff", nickname=student.nickname, role=role)]
    else:
        campus = student.campus.short_name if student.campus else "-"
        track = "core" if student.parallel == "Core program" else "intensive"
        lines = [
            i18n.get(
                "find-result",
                nickname=student.nickname,
                campus=campus,
                wave=student.wave_name or "-",
                track=i18n.get(f"track-{track}"),
            )
        ]
        tribe = await container.notification_service.tribe(str(student.id), campus)
        if tribe:
            lines.append(i18n.get("find-tribe", tribe=tribe))
    visibility = await container.notification_service.visibility(
        viewer_id, student, private=private
    )
    if visibility.contacts.telegram:
        lines.append(f"💬 Telegram: @{visibility.contacts.telegram}")

    bot_username = None if private else (await bot.me()).username
    rows = [[student_deeplink.button(i18n, student.nickname, bot_username)]]
    for kind, key in (("notify", "btn-notify"), ("request_contact", "btn-ask-contact")):
        data = AskStudent(kind=kind, nickname=student.nickname).pack()
        rows.append([InlineKeyboardButton(text=i18n.get(key), callback_data=data)])
    return "\n".join(lines), InlineKeyboardMarkup(inline_keyboard=rows)
