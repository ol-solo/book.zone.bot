# -*- coding: utf-8 -*-
"""Голосования: нативные опросы в группе, итоги, объявление книги месяца."""
import logging
import random

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, Message, PollAnswer

import config
import formatters
import keyboards
import runtime
import storage
import texts
import voting
from bot_handlers.common import (
    claim_callback,
    edit_or_answer,
    group_router,
    is_topic_error,
    private_router,
    send_to_group,
    target_thread_id,
    thread_kwargs,
)

_MONTHS_PREPOSITIONAL = [
    "январе", "феврале", "марте", "апреле", "мае", "июне",
    "июле", "августе", "сентябре", "октябре", "ноябре", "декабре",
]

_next_month_name = formatters.next_month_name
_norm_genre = formatters.norm
_plural_votes = formatters.plural_votes
_book_option_text = formatters.book_option_text
_format_results = formatters.format_results


def _genre_options(books):
    """Жанры книг из «Списка для чтения» (прошли ревью и не прочитаны)."""
    counts = {}
    display = {}
    for book in books:
        genre = book["genre"]
        key = _norm_genre(genre)
        if not key:
            continue
        counts[key] = counts.get(key, 0) + 1
        display.setdefault(key, str(genre).strip())
    ordered = sorted(counts, key=lambda k: (-counts[k], display[k].lower()))
    return [{"text": display[k], "genre": display[k]} for k in ordered[:10]]


def _book_candidates(books, genre=""):
    """Книги для голосования: прошли ревью и ещё не прочитаны.

    genre — один жанр (строка) или несколько (список/кортеж): тогда подходят
    книги любого из них (объединение). Пусто — все такие книги.
    """
    if isinstance(genre, (list, tuple, set)):
        keys = {_norm_genre(g) for g in genre if _norm_genre(g)}
    else:
        keys = {_norm_genre(genre)} if _norm_genre(genre) else set()
    if not keys:
        return list(books)
    return [book for book in books if _norm_genre(book["genre"]) in keys]


async def _start_poll(reply, kind: str, question: str, options: list, scope: str = "",
                      multiple: bool = True):
    """reply — Message из чата (команда или callback), куда ответить об ошибке/успехе.

    scope — пояснение к вариантам (например, «без жанра» или «в жанре «Фантастика»»).
    multiple — можно ли выбрать несколько вариантов (False — только один).
    """
    async def say(text):
        await reply.answer(text)

    if not config.GROUP_CHAT_ID:
        await say("❌ GROUP_CHAT_ID не настроен — некуда отправлять голосование.")
        return
    active = voting.get_active()
    if active:
        await say(
            "⚠️ Уже идёт голосование: «%s».\nСначала завершите его кнопкой «⏹ Завершить голосование» "
            "или удалите/перезапустите." % active.get("question", "")
        )
        return
    thread_id = target_thread_id("voting")
    try:
        poll_msg = await runtime.bot.send_poll(
            chat_id=config.GROUP_CHAT_ID,
            question=question,
            options=[o["text"] for o in options],
            is_anonymous=False,
            allows_multiple_answers=multiple,
            **thread_kwargs(thread_id),
        )
    except TelegramBadRequest as e:
        logging.warning("Не удалось отправить опрос: %s", e)
        if thread_id and is_topic_error(e):
            await reply.answer(
                f"❌ Не удалось отправить голосование в топик {thread_id}: {e}\n"
                f"Похоже, топик закрыт или удалён. Выберите другой топик или отправляйте в общий чат.",
                reply_markup=keyboards.topic_closed_kb("voting"),
            )
            return
        await say(f"❌ Не удалось отправить голосование в группу: {e}")
        return
    except Exception as e:
        logging.warning("Не удалось отправить опрос: %s", e)
        await say(f"❌ Не удалось отправить голосование в группу: {e}")
        return
    if getattr(poll_msg, "poll", None) is None:
        await say("❌ Telegram не вернул данные опроса — попробуйте ещё раз.")
        return
    voting.start_poll(kind, config.GROUP_CHAT_ID, poll_msg.message_id, poll_msg.poll.id, question,
                      options, thread_id=thread_id)
    scope_line = f"\n📏 Книги: {scope}." if scope else ""
    where = f"в топик {thread_id}" if thread_id else "в группу"
    choice_line = ("Можно выбрать несколько вариантов." if multiple
                   else "Можно выбрать только один вариант.")
    await say(
        f"🗳 Голосование отправлено {where}: {question}\n"
        f"Вариантов: {len(options)}.{scope_line}\n"
        f"{choice_line}\n"
        f"Итоги — кнопкой «⏹ Завершить голосование»."
    )


@private_router.message(F.text == "Голосование")
async def voting_menu(message: Message):
    if not runtime.is_bot_admin(message.from_user.id):
        await message.answer(texts.ADMIN_ONLY_COMMAND)
        return
    await message.answer(texts.VOTING_MENU_TEXT, reply_markup=keyboards.voting_menu_kb())


@private_router.callback_query(F.data == "vote_menu")
async def voting_menu_back(callback: CallbackQuery):
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    await callback.answer()
    await edit_or_answer(callback.message, texts.VOTING_MENU_TEXT, keyboards.voting_menu_kb())


async def _vote_genre(reply: Message):
    options = _genre_options(storage.list_books(read=False, reviewed=True))
    if len(options) < 2:
        await reply.answer(
            "❌ Недостаточно жанров для голосования: нужно минимум 2 жанра "
            "среди книг, прошедших ревью и ещё не прочитанных."
        )
        return
    question = f"Какой жанр читаем в {_next_month_name()}?"
    await _start_poll(reply, "genre", question, options)


async def _vote_book(reply: Message):
    """Книга месяца: если жанр уже выбран — спрашиваем, голосовать по жанру или без.

    Если голосования по жанру ещё не было — предупреждаем и просим подтвердить.
    """
    chosen = voting.get_chosen_genres()
    if chosen:
        label = ", ".join(f"«{g}»" for g in chosen)
        await reply.answer(
            f"В таблице выбран жанр {label}. Среди каких книг голосуем?",
            reply_markup=keyboards.choose_book_scope_kb(chosen),
        )
        return
    await reply.answer(
        "⚠️ Голосования по жанрам ещё не было — жанр не выбран.\n"
        "Продолжить голосование по книге месяца среди всех непрочитанных книг?",
        reply_markup=keyboards.choose_book_scope_kb([]),
    )


def _genre_label(genre):
    """Текстовая подпись для жанра/жанров: «Фантастика» или «Фантастика», «Детектив»."""
    if isinstance(genre, (list, tuple, set)):
        names = [str(g) for g in genre if str(g).strip()]
        return ", ".join(f"«{g}»" for g in names)
    return f"«{genre}»" if genre else ""


def _dedupe_candidates(books):
    """Схлопывает дубли-записи одного произведения в опросе по книге.

    Нормализация в базе уже не пропускает новые дубли, но в ней могут остаться
    старые записи (например, «Тармашев — Древний. Катастрофа» и
    «Тармашёв — Древний: Катастрофа»). В опрос берём одну карточку из группы,
    предпочтительно более полную (с описанием/ссылкой).
    """
    groups = {}
    order = []
    for book in books:
        key = (_norm_genre(book.get("author", "")), _norm_genre(book.get("title", "")))
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(book)
    out = []
    for key in order:
        group = groups[key]
        if len(group) == 1:
            out.append(group[0])
            continue
        best = max(group, key=lambda b: (
            bool(b.get("link")), bool(b.get("description")), int(b.get("pages") or 0),
            -int(b.get("id") or 0),
        ))
        out.append(best)
    return out


async def _start_book_poll(reply: Message, genre):
    candidates = _dedupe_candidates(
        _book_candidates(storage.list_books(read=False, reviewed=True), genre)
    )
    has_genre = bool(genre)
    label = _genre_label(genre)
    if not candidates:
        if has_genre:
            await reply.answer(f"❌ В жанре {label} нет книг, прошедших ревью и ещё не прочитанных.")
        else:
            await reply.answer("❌ Нет книг, прошедших ревью и ещё не прочитанных.")
        return
    if len(candidates) < 2:
        if has_genre:
            await reply.answer(
                f"❌ В жанре {label} только одна подходящая книга — нужно минимум 2 для голосования."
            )
        else:
            await reply.answer("❌ Подходящая книга только одна — нужно минимум 2 для голосования.")
        return
    if len(candidates) > 10:
        candidates = sorted(random.sample(candidates, 10), key=lambda b: b["id"])
    options = []
    used_texts = set()
    for book in candidates:
        text = _book_option_text(str(book["author"]), str(book["title"]))
        base, n = text, 2
        while text in used_texts:  # Telegram не любит одинаковые варианты опроса
            suffix = f" ({n})"
            text = base[:100 - len(suffix)].rstrip() + suffix
            n += 1
        used_texts.add(text)
        options.append({
            "text": text,
            "book_id": book["id"],
            "author": str(book["author"]),
            "title": str(book["title"]),
        })
    question = f"Какую книгу читаем в {_next_month_name()}?"
    scope = f"в жанре {label}" if has_genre else "без жанра (все непрочитанные книги)"
    await _start_poll(reply, "book", question, options, scope=scope)


@group_router.poll_answer()
async def on_poll_answer(poll_answer: PollAnswer):
    active = voting.get_active()
    if not active or str(active.get("poll_id")) != str(poll_answer.poll_id):
        return
    user = poll_answer.user
    if user is None:
        return
    voting.record_vote(poll_answer.poll_id, user.id, poll_answer.option_ids, user.full_name)


async def _finish_vote(reply: Message):
    active = voting.get_active()
    if not active:
        await reply.answer("ℹ️ Нет активного голосования.")
        return
    counts = None
    stop_failed = False
    try:
        poll = await runtime.bot.stop_poll(chat_id=active["chat_id"], message_id=active["message_id"])
        counts = [opt.voter_count for opt in poll.options]
    except Exception as e:
        logging.warning("stop_poll не удался, беру сохранённые голоса: %s", e)
        stop_failed = True
    if counts is None:
        # Опрос уже остановлен или недоступен — считаем только по сохранённым
        # голосам из poll_answer; в каналах/анонимных опросах их нет, поэтому
        # итоги могут быть неполными — предупреждаем админа.
        counts, _ = voting.count_votes(active)
    # имена проголосовавших voting.finish_poll оставит, только если счётчики
    # из StopPoll сходятся с сохранёнными голосами из poll_answer
    result = voting.finish_poll(counts)
    if result is None:  # гонка: опрос завершили из другого места
        await reply.answer("ℹ️ Голосование уже завершено.")
        return
    text = _format_results(result)
    await reply.answer("✅ Голосование завершено.")
    if stop_failed:
        await reply.answer(
            "⚠️ Не удалось остановить опрос в Telegram — итоги посчитаны по "
            "сохранённым голосам и могут быть неполными."
        )
    if config.GROUP_CHAT_ID:
        try:
            # итоги — в тот же топик, где был опрос
            await send_to_group(text, thread_id=active.get("thread_id"))
        except Exception as e:
            logging.warning("Не удалось отправить итоги в группу: %s", e)
            await reply.answer(f"⚠️ Итоги не удалось отправить в группу: {e}")
    await reply.answer(formatters.clip(text, formatters.MESSAGE_LIMIT))
    # Ничья по книге — предлагаем админу переголосовать между лидерами (только в личке)
    if (result.get("type") == "book" and result.get("winner") is None
            and len(result.get("leaders") or []) > 1):
        await reply.answer(
            "🤝 Ничья! Можно переголосовать только между лидерами:",
            reply_markup=keyboards.tie_rerun_kb(),
        )


@private_router.callback_query(F.data == "rerun_book_tie")
async def rerun_book_tie(callback: CallbackQuery):
    """Переголосование по книге между лидерами ничьей (только админ, в личке)."""
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    if not claim_callback(callback):
        await callback.answer()
        return
    await callback.answer()
    res = voting.get_result("book")
    if not res or not res.get("leaders") or len(res["leaders"]) < 2:
        await callback.message.answer("❌ Ничьи для переголосования не найдено.")
        return
    options = []
    for i in res["leaders"]:
        opt = res["options"][i]
        options.append({
            "text": opt.get("text", ""),
            "book_id": opt.get("book_id"),
            "author": opt.get("author", ""),
            "title": opt.get("title", ""),
        })
    question = f"Переголосование: какую книгу читаем в {_next_month_name()}?"
    await _start_poll(callback.message, "book", question, options,
                      scope="между лидерами ничьей", multiple=False)


async def _view_results(reply: Message):
    parts = []
    active = voting.get_active()
    if active:
        counts, voters = voting.count_votes(active)
        parts.append(f"🗳 Идёт голосование: {active.get('question', '')}")
        for i, opt in enumerate(active.get("options") or []):
            c = counts[i] if i < len(counts) else 0
            names = voters[i] if i < len(voters) else []
            line = f"• {opt.get('text', '')} — {c} {_plural_votes(c)}"
            if names:
                line += f" ({', '.join(names)})"
            parts.append(line)
    else:
        parts.append("🗳 Активного голосования нет.")
    for kind in ("genre", "book"):
        res = voting.get_result(kind)
        if res:
            parts.append("")
            parts.append(_format_results(res, details=True))
    chosen_genres = voting.get_chosen_genres()
    if chosen_genres:
        parts.append(f"\n🎭 Выбранный жанр: {', '.join(chosen_genres)}")
    bom = voting.get_book_of_month()
    if bom:
        parts.append(f"📚 Книга месяца: {bom.get('author', '')} — {bom.get('title', '')}")
    await reply.answer(formatters.clip("\n".join(parts), formatters.MESSAGE_LIMIT))


async def _announce_book(reply: Message):
    bom = voting.get_book_of_month()
    if not bom:
        await reply.answer(
            "❌ Книга месяца ещё не выбрана — сначала завершите голосование по книге месяца."
        )
        return
    if not config.GROUP_CHAT_ID:
        await reply.answer("❌ GROUP_CHAT_ID не настроен — некуда отправлять объявление.")
        return
    row = None
    book_id = bom.get("book_id")
    if isinstance(book_id, int):
        candidate = storage.get_book(book_id)
        if candidate is not None and \
                formatters.norm(candidate["title"]) == formatters.norm(bom.get("title", "")):
            row = candidate
    if row is None:
        row = storage.find_book(bom.get("author", ""), bom.get("title", ""))
    author = str(row["author"] if row is not None else bom.get("author", ""))
    title = str(row["title"] if row is not None else bom.get("title", ""))
    lines = [f"📖 Книга месяца: {author} — {title}"]
    if row is not None:
        meta = []
        if row.get("country"):
            meta.append(f"🌍 {row['country']}")
        if row.get("genre"):
            meta.append(f"🎭 {row['genre']}")
        if row.get("pages"):
            meta.append(f"🔢 {row['pages']} стр.")
        if meta:
            lines.append(" · ".join(meta))
        if row.get("description"):
            lines.append(f"📝 {formatters.clip(row['description'], formatters.DESCRIPTION_MAX)}")
        if row.get("link"):
            lines.append(f"🔗 {row['link']}")
    text = formatters.clip("\n".join(lines), formatters.MESSAGE_LIMIT)
    thread_id = target_thread_id("announce")
    try:
        await send_to_group(text, thread_id=thread_id)
    except TelegramBadRequest as e:
        logging.warning("Не удалось отправить объявление в группу: %s", e)
        if thread_id and is_topic_error(e):
            await reply.answer(
                f"❌ Не удалось отправить объявление в топик {thread_id}: {e}\n"
                f"Похоже, топик закрыт или удалён. Выберите другой топик или отправляйте в общий чат.",
                reply_markup=keyboards.topic_closed_kb("announce"),
            )
            return
        await reply.answer(f"❌ Не удалось отправить объявление в группу: {e}")
        return
    except Exception as e:
        logging.warning("Не удалось отправить объявление в группу: %s", e)
        await reply.answer(f"❌ Не удалось отправить объявление в группу: {e}")
        return
    where = f"в топик {thread_id}" if thread_id else "в группу"
    await reply.answer(f"📣 Объявление отправлено {where}:\n{text}")


async def _delete_group_poll(active: dict):
    """Удаляет активный опрос из группы.

    Останавливаем опрос, чтобы голоса перестали приниматься, а затем удаляем
    сообщение. Возвращает None при успехе или текст ошибки для админа.
    """
    try:
        await runtime.bot.stop_poll(chat_id=active["chat_id"], message_id=active["message_id"])
    except Exception as e:
        logging.warning("stop_poll при удалении опроса не удался: %s", e)
    try:
        await runtime.bot.delete_message(chat_id=active["chat_id"], message_id=active["message_id"])
    except Exception as e:
        logging.warning("Не удалось удалить сообщение с опросом: %s", e)
        return str(e)
    return None


async def _cancel_active_poll(active: dict):
    """Отменяет активный опрос в базе и убирает его из группы. Возвращает ошибку или None."""
    poll = voting.cancel_active()
    if poll is None:
        return None
    return await _delete_group_poll(poll)


async def _ask_poll_action(reply: Message, action: str):
    active = voting.get_active()
    if not active:
        await reply.answer("ℹ️ Нет активного голосования.")
        return
    question = active.get("question", "")
    if action == "restart":
        text = (
            f"🔁 Перезапустить голосование?\n\n"
            f"Будет создан новый опрос с тем же вопросом и вариантами: «{question}».\n"
            f"Текущий опрос будет удалён из группы, все голоса обнулятся."
        )
    else:
        text = (
            f"🗑 Удалить голосование?\n\n"
            f"Опрос «{question}» будет удалён из группы, результат не сохранится "
            f"(жанр и книга месяца не изменятся)."
        )
    await reply.answer(text, reply_markup=keyboards.confirm_poll_action_kb(action))


async def _restart_active_poll(reply: Message):
    """Отменяет текущий активный опрос и шлёт новый с теми же вопросом и вариантами."""
    active = voting.get_active()
    if not active:
        await reply.answer("ℹ️ Нет активного голосования.")
        return
    err = await _cancel_active_poll(active)
    if err:
        await reply.answer(
            "⚠️ Не удалось удалить старый опрос из группы (возможно, он уже удалён): "
            f"{err}"
        )
    # Варианты берём из сохранённого опроса: тот же набор книг / жанров.
    options = []
    for opt in active.get("options") or []:
        if active.get("type") == "book":
            options.append({
                "text": str(opt.get("text") or _book_option_text(
                    str(opt.get("author", "")), str(opt.get("title", "")))),
                "book_id": opt.get("book_id"),
                "author": opt.get("author", ""),
                "title": opt.get("title", ""),
            })
        else:
            options.append({"text": opt.get("text", ""), "genre": opt.get("genre") or opt.get("text", "")})
    await _start_poll(reply, active["type"], active.get("question", ""), options)


_VOTING_ACTIONS = {
    "vote_genre": _vote_genre,
    "vote_book": _vote_book,
    "vote_finish": _finish_vote,
    "vote_results": _view_results,
    "vote_announce": _announce_book,
    "vote_delete": lambda reply: _ask_poll_action(reply, "delete"),
    "vote_restart": lambda reply: _ask_poll_action(reply, "restart"),
}


@private_router.callback_query(F.data.in_(["vote_delete_yes", "vote_restart_yes"]))
async def voting_poll_confirm(callback: CallbackQuery):
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    if not claim_callback(callback):
        await callback.answer()
        return
    if callback.data == "vote_delete_yes":
        await callback.answer()
        active = voting.get_active()
        if not active:
            await edit_or_answer(callback.message, "ℹ️ Нет активного голосования.")
            return
        err = await _cancel_active_poll(active)
        if err:
            await edit_or_answer(
                callback.message,
                f"⚠️ Голосование отменено, но удалить опрос из группы не удалось: {err}\n"
                f"Удалите сообщение вручную.",
            )
            return
        await edit_or_answer(callback.message, "🗑 Голосование удалено. Результат не сохранён.")
        return
    await callback.answer()
    await edit_or_answer(callback.message, "🔁 Перезапускаю голосование…")
    await _restart_active_poll(callback.message)


@private_router.callback_query(F.data.in_(list(_VOTING_ACTIONS)))
async def voting_action(callback: CallbackQuery):
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    # Повтор того же callback (ретрай Telegram) не должен, например, дважды
    # стартовать опрос или дважды завершать голосование.
    if not claim_callback(callback):
        await callback.answer()
        return
    await callback.answer()
    await _VOTING_ACTIONS[callback.data](callback.message)


@private_router.callback_query(F.data.in_(["votebook_genre", "votebook_any", "votebook_cancel"]))
async def voting_book_choice(callback: CallbackQuery):
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    await callback.answer()
    if callback.data == "votebook_cancel":
        try:
            await callback.message.edit_text("❌ Голосование отменено.")
        except Exception:
            await callback.message.answer("❌ Голосование отменено.")
        return
    genre = []
    if callback.data == "votebook_genre":
        genre = voting.get_chosen_genres()
    await _start_book_poll(callback.message, genre)
