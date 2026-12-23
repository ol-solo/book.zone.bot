# -*- coding: utf-8 -*-
"""
Telegram-бот книжного клуба (aiogram 3.x) — точка входа.

Хендлеры разбиты по модулям в bot_handlers/:
  - bot_handlers/common.py — роутер личных сообщений, фильтр IsMember, FSM-состояния
  - bot_handlers/user.py — «Библиотека», предложение книги, списки, /start, /export, /import
  - bot_handlers/admin_review.py — «Ревью книг» (GigaChat, ссылка, ручной ввод)
  - bot_handlers/voting.py — опросы (жанр / книга месяца), итоги, объявление
  - bot_handlers/topics.py — «⚙️ Топики», команда /topic в группе

Общее состояние (Bot, админы, кэш участников) — в runtime.py; настройки из .env —
в config.py; тексты — в texts.py и formatters.py; клавиатуры — в keyboards.py.
Данные — SQLite (bookzone.db, см. storage.py, voting.py, settings.py).

Запуск (окружение book-zone):
    python bot2.py

Нужно в .env:
    BOT_TOKEN        — токен от @BotFather
    GROUP_CHAT_ID    — ID группы клуба (с минусом), бот должен быть её админом
    GIGACHAT_*       — настройки GigaChat (см. .env.example)
"""
import asyncio
import logging

from aiogram import Dispatcher
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.fsm.storage.memory import MemoryStorage

import config
import runtime

# Регистрация хендлеров (импорт модулей вкладывает их в роутеры).
from bot_handlers import admin_review, common, topics, user, voting  # noqa: F401

dp = Dispatcher(storage=MemoryStorage())
dp.include_router(common.private_router)
dp.include_router(common.group_router)


# --- Запуск ---
async def auto_refresh_admins():
    first = True
    while True:
        ok = await runtime.refresh_bot_admins()
        if not ok and not runtime.bot_admins:
            logging.error("Список админов группы всё ещё пуст — ревью, экспорт и топики недоступны")
        elif first and not ok:
            logging.warning("Список админов группы не получен при старте — попробую снова")
        first = False
        await asyncio.sleep(600)  # Каждые 10 минут


async def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    if not config.GROUP_CHAT_ID or config.GROUP_CHAT_ID == -100123456789:
        logging.warning(
            "GROUP_CHAT_ID не задан или оставлен заглушкой (-100123456789) — "
            "участники группы не смогут пользоваться ботом."
        )
    try:
        me = await runtime.bot.get_me()
        logging.info("Бот: @%s (%s)", me.username, me.id)
    except TelegramUnauthorizedError:
        raise SystemExit("Telegram не принял BOT_TOKEN — проверьте токен в .env.") from None

    ok = await runtime.refresh_bot_admins()
    if not ok or not runtime.bot_admins:
        logging.warning(
            "Не удалось получить список админов группы (ERROR/%s). "
            "Админ-функции будут недоступны, пока список не загрузится — "
            "повторная попытка через 10 минут.",
            "пустой список" if ok else "ошибка запроса",
        )
    task = asyncio.create_task(auto_refresh_admins())
    print("Бот запущен...")
    try:
        await dp.start_polling(runtime.bot)
    finally:
        task.cancel()


if __name__ == "__main__":
    asyncio.run(main())
