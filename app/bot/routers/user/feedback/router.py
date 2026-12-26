from app.bot.routers.admin.router import is_private_admin

from aiogram import F, Router

router = Router(name="feedback")

# Admin handlers first: only the configured administrator passes
admin = Router(name="feedback_admin")
admin.message.filter(is_private_admin)
admin.callback_query.filter(is_private_admin)

student = Router(name="feedback_student")
student.message.filter(F.chat.type == "private")
student.callback_query.filter(F.message.chat.type == "private")

router.include_routers(admin, student)
