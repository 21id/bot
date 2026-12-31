from aiogram import F, Router

router = Router(name="web_signin")
router.message.filter(F.chat.type == "private")
