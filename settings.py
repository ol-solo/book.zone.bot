# -*- coding: utf-8 -*-
"""Настройки бота в SQLite (bookzone.db, таблицы settings и seen_topics).

Хранятся:
  settings   — key/value: topic_voting, topic_announce (message_thread_id топика
               форума; пустая строка — общий чат General)
  seen_topics — топики (message_thread_id), в которых бот видел сообщения группы
               (последние 20), чтобы предложить их в меню настройки топиков.

Если топик не задан — используется переменная окружения GROUP_THREAD_ID.
Схема таблиц описана в storage.py.
"""
import storage

TOPIC_KINDS = ("voting", "announce")
# Подписи для меню: опросы (жанр и книга месяца) — в один топик, объявление книги месяца — в другой.
TOPIC_LABELS = {
    "voting": "опросов (жанр и книга месяца)",
    "announce": "объявления книги месяца",
}


def _norm_tid(value):
    if value in (None, "", 0, "0"):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _get(key):
    conn = storage._connect()
    try:
        row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    finally:
        conn.close()
    return row["value"] if row is not None else None


def _set(key, value):
    conn = storage._connect()
    try:
        conn.execute("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", (key, value))
        conn.commit()
    finally:
        conn.close()


def get_topic(kind, default=None):
    """message_thread_id для указанного типа (voting/announce) или None (общий чат)."""
    value = _get(f"topic_{kind}")
    if value is None:
        return _norm_tid(default)
    return _norm_tid(value)


def set_topic(kind, thread_id):
    tid = _norm_tid(thread_id)
    _set(f"topic_{kind}", "" if tid is None else str(tid))
    return tid


def remember_topic(thread_id):
    """Запоминает, в каком топике бот видел сообщения (чтобы предложить его в меню)."""
    tid = _norm_tid(thread_id)
    if not tid:
        return None
    conn = storage._connect()
    try:
        if conn.execute("SELECT 1 FROM seen_topics WHERE thread_id = ?", (tid,)).fetchone():
            return tid  # уже знаем этот топик — не трогаем базу на каждое сообщение
        conn.execute("INSERT INTO seen_topics (thread_id, seen_at) VALUES (?, ?)", (tid, storage._now()))
        # храним последние 20 топиков
        conn.execute(
            "DELETE FROM seen_topics WHERE thread_id NOT IN ("
            "SELECT thread_id FROM seen_topics ORDER BY seen_at DESC, thread_id DESC LIMIT 20)"
        )
        conn.commit()
    finally:
        conn.close()
    return tid


def seen_topics():
    """Топики, в которых бот видел сообщения: {thread_id: "2026-01-01T12:00:00"}."""
    conn = storage._connect()
    try:
        rows = conn.execute("SELECT thread_id, seen_at FROM seen_topics ORDER BY seen_at").fetchall()
    finally:
        conn.close()
    return {int(r["thread_id"]): r["seen_at"] for r in rows}
