# -*- coding: utf-8 -*-
"""Настройки из окружения (.env): токен, группа, топик по умолчанию."""
import os

from dotenv import load_dotenv

load_dotenv()

TOKEN = (os.getenv("BOT_TOKEN") or "").strip()


def _parse_group_id(raw):
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return 0


GROUP_CHAT_ID = _parse_group_id(os.getenv("GROUP_CHAT_ID", ""))
# Необязательный топик форума (message_thread_id) для опросов и объявления книги месяца.
# Его можно поменять на лету командой /topic в нужном топике группы.
GROUP_THREAD_ID = _parse_group_id(os.getenv("GROUP_THREAD_ID", "")) or None
