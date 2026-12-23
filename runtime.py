# -*- coding: utf-8 -*-
"""Общее изменяемое состояние бота: экземпляр Bot, список админов, кэш участников.

Вынесено из bot2.py, чтобы хендлеры и фильтры в handlers/ обращались к одному
и тому же состоянию (и тесты могли подменить bot/бот-админов в одном месте).
"""
import logging
import time

from aiogram import Bot
from aiogram.utils.token import TokenValidationError

import config

try:
    bot = Bot(token=config.TOKEN)
except TokenValidationError:
    raise SystemExit(
        "Не удалось запустить бота: BOT_TOKEN в .env не похож на токен Telegram "
        "(нужен формат «123456789:AA…» от @BotFather)."
    ) from None

bot_admins = set()
_member_cache = {}  # {user_id: (is_member, monotonic_time)}
MEMBER_CACHE_TTL = 300
MEMBER_CACHE_MAX = 1000  # чтобы кэш не рос бесконечно при многих пользователях


async def is_user_in_group(user_id: int) -> bool:
    now = time.monotonic()
    cached = _member_cache.get(user_id)
    if cached and now - cached[1] < MEMBER_CACHE_TTL:
        return cached[0]
    try:
        member = await bot.get_chat_member(config.GROUP_CHAT_ID, user_id)
    except Exception as e:
        logging.warning("Не удалось проверить участника %s: %s", user_id, e)
        return False
    ok = member.status not in ("left", "kicked")
    if len(_member_cache) >= MEMBER_CACHE_MAX:
        # выкидываем самые старые записи, чтобы размер кэша был ограничен
        for old_uid, _ in sorted(_member_cache.items(), key=lambda kv: kv[1][1])[:MEMBER_CACHE_MAX // 10]:
            _member_cache.pop(old_uid, None)
    _member_cache[user_id] = (ok, now)
    return ok


def invalidate_member_cache(user_id=None):
    """Сбрасывает кэш членства (например, при /start — статус мог измениться)."""
    if user_id is None:
        _member_cache.clear()
    else:
        _member_cache.pop(user_id, None)


async def refresh_bot_admins():
    """Обновляет список админов группы. Возвращает True, если удалось получить."""
    global bot_admins
    try:
        admins = await bot.get_chat_administrators(config.GROUP_CHAT_ID)
        found = {
            admin.user.id
            for admin in admins
            if admin.status in ("creator", "administrator")
        }
        if not found:
            # Пустой список почти наверняка означает ошибку прав/сети, а не
            # «в группе нет админов». Не затираем текущий список (при старте
            # он пуст — тогда сообщим об этом в main()).
            logging.warning("Список админов группы пуст — оставляю прежний (%s)", bot_admins or "пусто")
            return False
        bot_admins = found
        logging.info("Админы бота обновлены: %s", bot_admins)
        return True
    except Exception as e:
        logging.warning("Не удалось получить админов группы: %s", e)
        return False


def is_bot_admin(user_id: int) -> bool:
    return user_id in bot_admins
