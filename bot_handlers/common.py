# -*- coding: utf-8 -*-
"""Общие для хендлеров вещи: роутер лички, фильтр участников, FSM, топики."""
import io
import time

from aiogram import F, Router
from aiogram.filters import Filter
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.exceptions import TelegramBadRequest

import config
import runtime
import settings
import texts

# --- Роутеры: личные сообщения и группа (топики/опросы) ---
private_router = Router(name="private")
group_router = Router(name="group")


_NOT_MEMBER_NOTIFY_TTL = 300.0
_not_member_notified = {}  # user_id -> monotonic_time


def _should_notify_not_member(user_id) -> bool:
    """Не засыпаем чужим «Я Вас не знаю» при каждом сообщении подряд."""
    now = time.monotonic()
    last = _not_member_notified.get(user_id)
    if last is not None and now - last < _NOT_MEMBER_NOTIFY_TTL:
        return False
    if len(_not_member_notified) >= 500:
        for uid, ts in list(_not_member_notified.items()):
            if now - ts > _NOT_MEMBER_NOTIFY_TTL:
                _not_member_notified.pop(uid, None)
    _not_member_notified[user_id] = now
    return True


class IsMember(Filter):
    """Пускает в приватный чат только участников группы клуба."""

    async def __call__(self, event) -> bool:
        user = getattr(event, "from_user", None)
        if user is None:
            return False
        is_start = isinstance(event, Message) and (event.text or "").startswith("/start")
        if await runtime.is_user_in_group(user.id):
            return True
        if is_start:
            # /start всё равно доходит до хендлера (он сбрасывает кэш членства
            # и FSM), но немедленно напоминаем, что пользователь не в группе.
            # После /start кэш свежий, так что статус учитывается сразу.
            _not_member_notified.pop(user.id, None)
        elif not _should_notify_not_member(user.id):
            return False
        if isinstance(event, CallbackQuery):
            await event.answer(texts.NOT_A_MEMBER, show_alert=True)
        else:
            await event.answer(texts.NOT_A_MEMBER)
        return False


private_router.message.filter(F.chat.type == "private", IsMember())
private_router.callback_query.filter(F.message.chat.type == "private", IsMember())


# --- FSM ---
class AddBook(StatesGroup):
    waiting_for_author = State()
    waiting_for_title = State()


class ReviewBook(StatesGroup):
    searching = State()           # ждём ответ GigaChat и поиск ссылки
    waiting_country = State()     # ручной выбор страны (если GigaChat не узнал книгу)
    waiting_genre = State()
    waiting_pages = State()
    waiting_description = State()
    waiting_link_or_file = State()
    confirm = State()


class TopicSetup(StatesGroup):
    waiting = State()             # ручной ввод message_thread_id топика в личке


# --- Топики форума ---
def target_thread_id(kind: str = "voting"):
    """Топик (message_thread_id) для «voting» или «announce»; None — общий чат (General).

    Хранится в базе (таблица settings, см. settings.py). Если там ничего нет —
    берётся GROUP_THREAD_ID из .env как значение по умолчанию.
    """
    return settings.get_topic(kind, config.GROUP_THREAD_ID)


_UNSET = object()


def thread_kwargs(thread_id=_UNSET):
    """kwargs для Bot API: message_thread_id только если топик задан.

    Без аргумента берётся топик голосований; thread_id=None — явно общий чат.
    """
    tid = target_thread_id("voting") if thread_id is _UNSET else thread_id
    return {"message_thread_id": tid} if tid else {}


def topic_label(tid):
    return f"топик {tid}" if tid else "общий чат (General)"


def is_topic_error(error) -> bool:
    """Ошибка Telegram из-за топика: TOPIC_CLOSED / TOPIC_DELETED / неверный thread id."""
    text = str(error)
    return any(marker in text for marker in (
        "TOPIC_CLOSED", "TOPIC_DELETED", "THREAD_NOT_FOUND", "thread not found",
        "message thread not found", "topic", "topic_id_invalid",
    ))


async def send_to_group(text, thread_id=_UNSET):
    """Отправляет текст в группу (в выбранный топик форума или в общий чат)."""
    tid = target_thread_id("announce") if thread_id is _UNSET else thread_id
    return await runtime.bot.send_message(
        chat_id=config.GROUP_CHAT_ID, text=text, **thread_kwargs(tid))


# Дедупликация повторных нажатий inline-кнопок.
# Telegram (ретрай при сетевом сбое) может прислать один и тот же callback_query
# дважды: у повтора тот же `id` и тот же текст сообщения. Такой повтор надо
# отличать от честного второго нажатия (новый `id`), иначе легко потерять
# легитимное нажатие, пришедшее следом.
_SEEN_CALLBACK_TTL = 60.0
_SEEN_CALLBACK_MAX = 2000
_seen_callbacks = {}  # callback.id -> monotonic_time


def claim_callback(callback: CallbackQuery) -> bool:
    """True — это первое нажатие (можно обрабатывать), False — дубль."""
    now = time.monotonic()
    cid = getattr(callback, "id", None)
    if not cid:
        return True
    for old_id, ts in list(_seen_callbacks.items()):
        if now - ts > _SEEN_CALLBACK_TTL:
            _seen_callbacks.pop(old_id, None)
    if cid in _seen_callbacks:
        return False
    if len(_seen_callbacks) >= _SEEN_CALLBACK_MAX:
        oldest = min(_seen_callbacks, key=_seen_callbacks.get)
        _seen_callbacks.pop(oldest, None)
    _seen_callbacks[cid] = now
    return True


async def download_document_bytes(document, max_bytes: int = 5 * 1024 * 1024):
    """Скачивает файл из Telegram в память. Возвращает (bytes, name) или raises ValueError."""
    size = getattr(document, "file_size", None)
    if size is not None and size > max_bytes:
        raise ValueError("файл слишком большой (больше 5 МБ)")
    buf = io.BytesIO()
    await runtime.bot.download(document, destination=buf)
    return buf.getvalue(), (getattr(document, "file_name", None) or "file")


async def edit_or_answer(message: Message, text, kb=None):
    """Редактирует сообщение с inline-кнопками; если не получилось — шлёт новое."""
    try:
        await message.edit_text(text, reply_markup=kb)
    except TelegramBadRequest as e:
        if "message is not modified" not in str(e):
            await message.answer(text, reply_markup=kb)
    except Exception:
        await message.answer(text, reply_markup=kb)
