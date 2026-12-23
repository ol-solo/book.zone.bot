# -*- coding: utf-8 -*-
"""Топики форума: команда /topic в группе и inline-меню настройки в личке."""
import logging

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

import config
import keyboards
import runtime
import settings
import texts
from bot_handlers.common import (
    TopicSetup,
    group_router,
    edit_or_answer,
    is_topic_error,
    private_router,
    target_thread_id,
    thread_kwargs,
    topic_label,
)

_TOPIC_KIND_TITLES = settings.TOPIC_LABELS


@group_router.message(Command("topic"), F.chat.id == config.GROUP_CHAT_ID)
async def set_topic(message: Message):
    """Админ в нужном топике группы: /topic — слать сюда; /topic off — в общий чат;
    /topic <id> — задать топик вручную; /topic status — показать текущий.
    В группе с включённым privacy mode команда должна быть с упоминанием бота:
    /topic@book_bizone_bot (или бота сделать админом / выключить privacy в BotFather)."""
    if not runtime.is_bot_admin(message.from_user.id):
        return
    args = (message.text or "").split(maxsplit=1)
    arg = args[1].strip().lower() if len(args) > 1 else ""
    usage = ("Использование: /topic — этот топик, /topic off — общий чат, "
             "/topic <id> — вручную, /topic status — показать текущий.")

    async def try_here(text):
        """Пытается ответить в том же топике. False — топик закрыт / бот не может писать."""
        try:
            await message.reply(text)
            return True
        except TelegramBadRequest as e:
            logging.warning("Не удалось ответить в топике (%s): %s", message.message_thread_id, e)
            return False

    async def notify_admin(text):
        """Пишет админу в личку (если он когда-либо начинал диалог с ботом)."""
        try:
            await runtime.bot.send_message(chat_id=message.from_user.id, text=text)
            return True
        except Exception as e:
            logging.warning("Не удалось написать админу в личку: %s", e)
            return False

    async def reply(text):
        """Ответ в топике; если туда нельзя — админу в личку, в группу — лишь если личка недоступна."""
        if await try_here(text):
            return True
        prefix = (f"⚠️ Ответить в топике {message.message_thread_id} не получилось "
                  f"(топик закрыт или бот не может в нём писать).\n\n")
        if not await notify_admin(prefix + text):
            try:
                await runtime.bot.send_message(chat_id=config.GROUP_CHAT_ID, text=prefix + text)
            except Exception as e:
                logging.warning("Не удалось ответить в группе: %s", e)
        return False

    if arg == "status":
        await reply(
            f"📌 Сейчас опросы (жанр и книга месяца) идут в {topic_label(target_thread_id('voting'))}, "
            f"объявление книги месяца — в {topic_label(target_thread_id('announce'))}.\n"
            f"Настроить можно и в личке с ботом: «Голосование» → «⚙️ Топики»."
        )
        return
    if arg == "off":
        settings.set_topic("voting", None)
        settings.set_topic("announce", None)
        await reply(
            "✅ Готово: опросы (жанр и книга месяца) и объявление книги месяца "
            "теперь идут в общий чат (General).\n"
            "Настроить можно и в личке с ботом: «Голосование» → «⚙️ Топики»."
        )
        return
    if arg:
        if not arg.lstrip("-").isdigit():
            await reply(usage)
            return
        new_tid = int(arg)
    else:
        new_tid = message.message_thread_id if message.is_topic_message else None
    where = topic_label(new_tid)
    text = (
        f"✅ Готово: опросы (жанр и книга месяца) и объявление книги месяца теперь идут в {where}.\n"
        f"Без упоминания бота в группе команда работает, только если бот — админ "
        f"(иначе пишите /topic@{(await runtime.bot.me()).username or 'бота'})."
    )
    if new_tid and not await try_here(text):
        # В этот топик писать нельзя — настройку не меняем и сообщаем админу в личку.
        err = (
            f"❌ Команда /topic в топике {new_tid} не выполнена: топик закрыт или бот не может в нём писать.\n"
            f"Настройки не изменились: опросы — {topic_label(target_thread_id('voting'))}, "
            f"объявление книги месяца — {topic_label(target_thread_id('announce'))}.\n"
            f"Откройте топик и повторите команду или выберите открытый топик в личке: "
            f"«Голосование» → «⚙️ Топики»."
        )
        if not await notify_admin(err):
            try:  # личка недоступна — пишем в общий чат группы
                await runtime.bot.send_message(chat_id=config.GROUP_CHAT_ID, text=err)
            except Exception as e:
                logging.warning("Не удалось сообщить об ошибке /topic в группе: %s", e)
        return
    settings.set_topic("voting", new_tid)
    settings.set_topic("announce", new_tid)
    if not new_tid:
        if not await try_here(text):
            await notify_admin(text)


@group_router.message(F.chat.id == config.GROUP_CHAT_ID, F.message_thread_id, F.is_topic_message)
async def remember_topic_from_group(message: Message):
    """Запоминает топики, где бот видит сообщения группы (для подсказок в меню топиков)."""
    try:
        settings.remember_topic(message.message_thread_id)
    except Exception as e:
        logging.debug("Не удалось запомнить топик: %s", e)


# --- Настройка топиков прямо в боте (только админы, личка) ---
def _topics_text():
    seen = sorted(settings.seen_topics())
    lines = [
        "⚙️ Куда бот отправляет сообщения в группе:",
        f"🗳 Опросы (жанр и книга месяца) и их итоги — {topic_label(target_thread_id('voting'))}",
        f"📣 Объявление книги месяца — {topic_label(target_thread_id('announce'))}",
        "",
        "Выберите пункт ниже, чтобы поменять топик, или проверьте отправку.",
    ]
    if seen:
        lines.append("👀 Топики, где бот видел сообщения: " + ", ".join(str(t) for t in seen))
    return "\n".join(lines)


def _topics_picker_text(kind):
    current = target_thread_id(kind)
    what = "опросов (жанр и книга месяца)" if kind == "voting" else "объявления книги месяца"
    return (
        f"Выберите топик для {_TOPIC_KIND_TITLES[kind]} (сейчас: {topic_label(current)}).\n\n"
        f"Как узнать ID топика:\n"
        f"• в Telegram нажмите на топик правой кнопкой → «Скопировать ссылку» — "
        f"последнее число в ссылке (t.me/c/…/<ID>) и есть ID топика;\n"
        f"• или напишите в нужном топике группы /topic@<имя бота>.\n\n"
        f"💬 Общий чат (General) — {what} будут приходить в группу без топика."
    )


def _topics_picker_kb(kind):
    return keyboards.topics_picker_kb(kind, settings.seen_topics())


async def _test_topic(reply: Message, kind: str):
    """Шлёт в выбранный топик короткое тестовое сообщение и проверяет, что оно ушло."""
    tid = target_thread_id(kind)
    text = f"🧪 Проверка связи: сюда бот будет отправлять {_TOPIC_KIND_TITLES[kind]}."
    try:
        sent = await runtime.bot.send_message(chat_id=config.GROUP_CHAT_ID, text=text, **thread_kwargs(tid))
    except TelegramBadRequest as e:
        logging.warning("Проверка топика %s не удалась: %s", tid, e)
        if tid and is_topic_error(e):
            await reply.answer(
                f"❌ Топик {tid} недоступен: {e}\n"
                f"Похоже, он закрыт или удалён. Выберите другой топик или отправляйте в общий чат.",
                reply_markup=keyboards.topic_closed_kb(kind))
            return
        await reply.answer(f"❌ Не удалось отправить проверку: {e}")
        return
    except Exception as e:
        logging.warning("Проверка топика %s не удалась: %s", tid, e)
        await reply.answer(f"❌ Не удалось отправить проверку: {e}")
        return
    # убираем тестовое сообщение, чтобы не засорять группу (если получится)
    try:
        await runtime.bot.delete_message(chat_id=config.GROUP_CHAT_ID, message_id=sent.message_id)
    except Exception as e:
        logging.debug("Тестовое сообщение не удалось удалить: %s", e)
    await reply.answer(f"✅ Проверка пройдена: сообщение ушло в {topic_label(tid)}.")


async def _apply_topic(reply: Message, kind: str, tid):
    """Сохраняет топик и показывает меню топиков с подтверждением."""
    tid = settings.set_topic(kind, tid)
    what = ("Опросы (жанр и книга месяца) и их итоги" if kind == "voting"
            else "Объявление книги месяца")
    prefix = f"✅ {what} теперь идут в {topic_label(tid)}.\n\n"
    await edit_or_answer(reply, prefix + _topics_text(), keyboards.topics_menu_kb())


def parse_topic_input(text):
    """'общий'/'general'/'off'/'0' → None (общий чат); число → int; иначе ValueError."""
    value = (text or "").strip().lower()
    if value in ("общий", "общий чат", "general", "off", "выкл", "0", "нет", "-"):
        return None
    if value.isdigit() and int(value) > 0:
        return int(value)
    raise ValueError("не число")


@private_router.callback_query(F.data.startswith("topics_"))
async def topics_callback(callback: CallbackQuery, state: FSMContext):
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    data = callback.data
    if data == "topics_menu":
        await callback.answer()
        await state.clear()
        await edit_or_answer(callback.message, _topics_text(), keyboards.topics_menu_kb())
        return
    if data in ("topics_kind_voting", "topics_kind_announce"):
        kind = data.rsplit("_", 1)[1]
        await callback.answer()
        await state.clear()
        await edit_or_answer(callback.message, _topics_picker_text(kind), _topics_picker_kb(kind))
        return
    if data in ("topics_test_voting", "topics_test_announce"):
        kind = data.rsplit("_", 1)[1]
        await callback.answer()
        await _test_topic(callback.message, kind)
        return
    if data.startswith("topics_pick_"):
        await callback.answer()
        rest = data[len("topics_pick_"):]
        kind, _, raw_tid = rest.partition("_")
        if kind not in settings.TOPIC_KINDS or not raw_tid.lstrip("-").isdigit():
            return
        await state.clear()
        await _apply_topic(callback.message, kind, int(raw_tid))
        return
    if data.startswith("topics_manual_"):
        kind = data[len("topics_manual_"):]
        if kind not in settings.TOPIC_KINDS:
            await callback.answer()
            return
        await state.set_state(TopicSetup.waiting)
        await state.update_data(topic_kind=kind)
        await callback.answer()
        what = "опросов (жанра и книги месяца)" if kind == "voting" else "объявления книги месяца"
        await edit_or_answer(
            callback.message,
            f"✏️ Введите ID топика для {what} (число из ссылки на топик t.me/c/…/<ID>).\n"
            f"Чтобы отправлять в общий чат (General), напишите «общий».",
            keyboards.topics_manual_cancel_kb(),
        )
        return
    await callback.answer()


@private_router.message(TopicSetup.waiting, F.text, ~F.text.startswith("/"))
async def topics_manual_input(message: Message, state: FSMContext):
    if not runtime.is_bot_admin(message.from_user.id):
        await state.clear()
        return
    data = await state.get_data()
    kind = data.get("topic_kind") or "voting"
    try:
        tid = parse_topic_input(message.text)
    except ValueError:
        await message.answer("❌ Нужно число — ID топика, или слово «общий» для общего чата. Попробуйте ещё раз:")
        return
    await state.clear()
    tid = settings.set_topic(kind, tid)
    what = "Опросы (жанр и книга месяца)" if kind == "voting" else "Объявление книги месяца"
    await message.answer(
        f"✅ {what} теперь идут в {topic_label(tid)}.\n\n" + _topics_text(),
        reply_markup=keyboards.topics_menu_kb(),
    )
