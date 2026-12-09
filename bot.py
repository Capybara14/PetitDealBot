import asyncio
import atexit
import logging

from aiogram import Bot, Dispatcher, F
from aiogram.types import BotCommand, BotCommandScopeAllPrivateChats, MenuButtonCommands

from config import BOT_TOKEN
from handlers import admin, item_reports, my_showcase, search, setup, showcase, stall
from middlewares.global_middleware import AntiSpamMiddleware, ban_middleware
from services.gemini_worker import gemini_worker_task
from services.storage import daily_reset_task, dump_all, load_all, periodic_dump_task
from wispbyte_waker import waker

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
for _noisy in ("aiogram", "httpx", "httpx2", "httpcore", "httpcore2", "google_genai"):
    logging.getLogger(_noisy).setLevel(logging.WARNING)


async def main() -> None:
    if not BOT_TOKEN:
        raise RuntimeError("Не задан BOT_TOKEN в .env")

    load_all()
    atexit.register(dump_all)

    bot = Bot(token=BOT_TOKEN)
    await bot.set_my_commands(
        [
            BotCommand(command="start", description="Главное меню"),
            BotCommand(command="showcases", description="Просмотр витрин"),
            BotCommand(command="catalog", description="Каталог"),
            BotCommand(command="stall", description="Прилавок"),
            BotCommand(command="add", description="Моя витрина"),
            BotCommand(command="settings", description="Настройки профиля"),
            BotCommand(command="bug", description="Сообщить о баге"),
        ],
        scope=BotCommandScopeAllPrivateChats(),
    )
    await bot.set_chat_menu_button(menu_button=MenuButtonCommands())
    dp = Dispatcher()
    dp.message.filter(F.chat.type == "private")
    dp.callback_query.filter(F.message.chat.type == "private")
    dp.update.outer_middleware(ban_middleware)
    dp.update.outer_middleware(AntiSpamMiddleware())
    dp.include_routers(
        admin.router,
        setup.router,
        showcase.router,
        my_showcase.router,
        stall.router,
        item_reports.router,
        search.router,
    )

    dump_task = asyncio.create_task(periodic_dump_task())
    reset_task = asyncio.create_task(daily_reset_task())
    worker_task = asyncio.create_task(gemini_worker_task(bot))
    waker_task = asyncio.create_task(waker(15, bot))

    try:
        await dp.start_polling(bot)
    finally:
        dump_task.cancel()
        reset_task.cancel()
        worker_task.cancel()
        waker_task.cancel()
        dump_all()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        pass
