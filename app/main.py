import asyncio
import logging

import uvicorn
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand, MenuButtonWebApp, WebAppInfo
from sqlalchemy import text

from app import web
from app.bot import router
from app.core import SessionLocal, UserMiddleware, init_db, settings

logging.basicConfig(level=logging.INFO)


async def janitor() -> None:
    while True:
        await asyncio.sleep(300)
        try:
            async with SessionLocal() as s:
                ids = (await s.execute(text(
                    "UPDATE stock SET status='available', reserved_by=NULL, reserved_at=NULL, order_id=NULL "
                    "WHERE status='reserved' AND reserved_at < now() - interval '20 minutes' "
                    "RETURNING order_id"))).scalars().all()
                if ids:
                    await s.execute(text("UPDATE orders SET status='canceled' "
                                         "WHERE id = ANY(:i) AND status='pending'"), {"i": list(ids)})
                    await s.commit()
        except Exception as e:
            logging.warning("janitor %s", e)


async def main() -> None:
    await init_db()
    bot = Bot(settings.BOT_TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
    dp = Dispatcher(storage=MemoryStorage())
    dp.message.middleware(UserMiddleware())
    dp.callback_query.middleware(UserMiddleware())
    dp.include_router(router)

    await bot.set_my_commands([BotCommand(command="start", description="メニュー"),
                               BotCommand(command="products", description="商品一覧"),
                               BotCommand(command="mypage", description="マイページ"),
                               BotCommand(command="2fa", description="2FAコード発行")])
    await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(
        text="メニュー", web_app=WebAppInfo(url=settings.WEBAPP_URL)))

    asyncio.create_task(janitor())
    asyncio.create_task(uvicorn.Server(uvicorn.Config(
        web.app, host="0.0.0.0", port=settings.WEB_PORT, log_level="warning")).serve())
    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())