# -*- coding: utf-8 -*-
"""Голосования: нативные опросы в группе, итоги, объявление книги месяца."""
import logging

from aiogram import F
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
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
                      snapshot=None, option_map=None):
    """reply — Message из чата (команда или callback), куда ответить об ошибке/успехе.

    scope — пояснение к вариантам (например, «без жанра» или «в жанре «Фантастика»»).
    snapshot + option_map — перенести голоса сохранённого снимка в новый опрос
    (option_map: старый индекс варианта -> новый индекс).
    """
    async def say(text):
        await reply.answer(text)

    if not config.GROUP_CHAT_ID:
        await say("❌ GROUP_CHAT_ID не настроен — некуда отправлять голосование.")
        return
    active = voting.get_active()
    if active:
        await say(
            "⚠️ Уже идёт голосование: «%s».\nСначала завершите его кнопкой «⏹ Завершить голосование»."
            % active.get("question", "")
        )
        return
    thread_id = target_thread_id("voting")
    try:
        poll_msg = await runtime.bot.send_poll(
            chat_id=config.GROUP_CHAT_ID,
            question=question,
            options=[o["text"] for o in options],
            is_anonymous=False,
            allows_multiple_answers=True,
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
    imported_line = ""
    if snapshot is not None and option_map is not None:
        mapped = voting.remap_votes(snapshot, option_map)
        result = voting.import_votes(mapped)
        if result:
            saved, users = result
            imported_line = f"\n🔁 Перенесено голосов: {saved} от {users} участник(ов)."
        storage.clear_poll_snapshot()
    scope_line = f"\n📏 Книги: {scope}." if scope else ""
    where = f"в топик {thread_id}" if thread_id else "в группу"
    await say(
        f"🗳 Голосование отправлено {where}: {question}\n"
        f"Вариантов: {len(options)}.{scope_line}\n"
        f"Можно выбрать несколько вариантов.{imported_line}\n"
        f"Итоги — кнопкой «⏹ Завершить голосование»."
    )


def _menu_kb(admin_id):
    """Меню голосования для админа: учитывает активный опрос и сохранённые голоса."""
    saved = storage.load_poll_snapshot()
    has_snapshot = bool(saved and saved.get("owner_id") == admin_id)
    return keyboards.voting_menu_kb(bool(voting.get_active()), has_snapshot=has_snapshot)


@private_router.message(F.text == "Голосование")
async def voting_menu(message: Message):
    if not runtime.is_bot_admin(message.from_user.id):
        await message.answer(texts.ADMIN_ONLY_COMMAND)
        return
    await message.answer(texts.VOTING_MENU_TEXT, reply_markup=_menu_kb(message.from_user.id))


@private_router.callback_query(F.data == "vote_menu")
async def voting_menu_back(callback: CallbackQuery):
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    await callback.answer()
    await edit_or_answer(callback.message, texts.VOTING_MENU_TEXT,
                         _menu_kb(callback.from_user.id))


async def _vote_genre(reply: Message, snapshot=None):
    options = _genre_options(storage.list_books(read=False, reviewed=True))
    option_map = None
    if snapshot is not None:
        options, option_map = _merge_snapshot_options(options, snapshot, "genre")
    if len(options) < 2:
        await reply.answer(
            "❌ Недостаточно жанров для голосования: нужно минимум 2 жанра "
            "среди книг, прошедших ревью и ещё не прочитанных."
        )
        return
    question = f"Какой жанр читаем в {_next_month_name()}?"
    await _start_poll(reply, "genre", question, options,
                      snapshot=snapshot, option_map=option_map)


@private_router.callback_query(F.data == "vote_import_votes")
async def vote_import_votes(callback: CallbackQuery, state: FSMContext):
    """Новый опрос с перенесёнными голосами: выбираем тип (жанр или книга месяца)."""
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    if not claim_callback(callback):
        await callback.answer()
        return
    await callback.answer()
    saved = storage.load_poll_snapshot()
    if not saved or saved.get("owner_id") != callback.from_user.id:
        await callback.message.answer("❌ Сохранённых голосов нет (или их сохранил другой админ).")
        return
    snapshot = saved.get("snapshot") or {}
    kind = snapshot.get("kind")
    # Тип опроса подсказываем сразу: если снимок от книги — спрашиваем охват книг,
    # если от жанров — сразу запускаем опрос по жанрам.
    if kind == "genre":
        await state.update_data(vote_snapshot=None)
        await _vote_genre(callback.message, snapshot=snapshot)
        return
    await _vote_book(callback.message, snapshot=snapshot, state=state)


async def _vote_book(reply: Message, snapshot=None, state: FSMContext = None):
    """Книга месяца: если жанр уже выбран — спрашиваем, голосовать по жанру или без.

    Если голосования по жанру ещё не было — предупреждаем и просим подтвердить.
    snapshot — перенести сохранённые голоса в новый опрос (выбор охвата остаётся):
    запоминаем его в FSM, чтобы кнопки «по жанру»/«без жанра» применили снимок.
    """
    if state is not None:
        await state.update_data(vote_snapshot=snapshot)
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


def _book_options(candidates):
    """Собирает варианты опроса по книге (с уникальными текстами для Telegram)."""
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
    return options


async def _start_book_poll(reply: Message, genre, snapshot=None):
    """Запускает опрос по книге месяца; при передаче snapshot переносит голоса.

    snapshot — снимок voting.export_votes() от старого опроса: голоса мапятся
    на сматченные варианты нового опроса (по book_id/нормализованному
    автору+названию для книг, по жанру — для жанров), а несматченные варианты
    из снимка добавляются в опрос, чтобы голоса не потерялись.
    """
    candidates = _dedupe_candidates(
        _book_candidates(storage.list_books(read=False, reviewed=True), genre)
    )
    has_genre = bool(genre)
    label = _genre_label(genre)
    if snapshot:
        options, option_map = _merge_snapshot_options(candidates, snapshot, "book")
    else:
        options, option_map = _book_options(candidates), None
    if not options:
        if has_genre:
            await reply.answer(f"❌ В жанре {label} нет книг, прошедших ревью и ещё не прочитанных.")
        else:
            await reply.answer("❌ Нет книг, прошедших ревью и ещё не прочитанных.")
        return
    if len(options) < 2:
        if has_genre:
            await reply.answer(
                f"❌ В жанре {label} только одна подходящая книга — нужно минимум 2 для голосования."
            )
        else:
            await reply.answer("❌ Подходящая книга только одна — нужно минимум 2 для голосования.")
        return
    question = f"Какую книгу читаем в {_next_month_name()}?"
    scope = f"в жанре {label}" if has_genre else "без жанра (все непрочитанные книги)"
    await _start_poll(reply, "book", question, options, scope=scope,
                      snapshot=snapshot, option_map=option_map)


def _book_key(opt):
    """Ключ книги для сопоставления вариантов старого и нового опроса."""
    if opt.get("book_id") is not None:
        return ("book", opt["book_id"])
    if opt.get("author") or opt.get("title"):
        return ("text", _norm_genre(opt.get("author", "")), _norm_genre(opt.get("title", "")))
    return None


def _same_option(old_opt, new_opt):
    """Совпадает ли старый вариант со новым (по жанру или книге)."""
    if (old_opt.get("book_id") is not None or new_opt.get("book_id") is not None
            or old_opt.get("author") or new_opt.get("author")
            or old_opt.get("title") or new_opt.get("title")):
        # книги: сначала по id, потом по нормализованному автору+названию
        if old_opt.get("book_id") is not None and old_opt.get("book_id") == new_opt.get("book_id"):
            return True
        return (_book_key(old_opt) == _book_key(new_opt)
                and _book_key(old_opt) is not None)
    old_genre = str(old_opt.get("genre") or "").strip()
    new_genre = str(new_opt.get("genre") or "").strip()
    if old_genre or new_genre:
        if old_genre and new_genre:
            return _norm_genre(old_genre) == _norm_genre(new_genre)
        # у одного вариант-жанр, у другого без genre — сравним текст
    return _norm_genre(old_opt.get("text", "")) == _norm_genre(new_opt.get("text", ""))


def _merge_snapshot_options(candidates, snapshot, kind):
    """Варианты нового опроса с переносом старых вариантов из снимка.

    Возвращает (options, option_map). Сматченные по ключу книги/жанра старого
    опроса голоса идут в новые варианты; старые варианты, которым нет пары,
    добавляются в конец опроса, чтобы голоса за них не потерялись.
    """
    if kind == "book":
        fresh = _book_options(candidates)
    else:
        fresh = list(candidates)
    old_options = snapshot.get("options") or []
    option_map = {}
    matched_new = set()
    # сначала точное сопоставление по id книги / нормализованному автор+названию
    for old_idx, old_opt in enumerate(old_options):
        for new_idx, new_opt in enumerate(fresh):
            if new_idx in matched_new:
                continue
            if _same_option(old_opt, new_opt):
                option_map[old_idx] = new_idx
                matched_new.add(new_idx)
                break
    # Затем для книг без id (или со старым удалённым id): по тексту варианта
    if kind == "book":
        for old_idx, old_opt in enumerate(old_options):
            if old_idx in option_map:
                continue
            for new_idx, new_opt in enumerate(fresh):
                if new_idx in matched_new:
                    continue
                if _norm_genre(old_opt.get("text", "")) == _norm_genre(new_opt.get("text", "")):
                    option_map[old_idx] = new_idx
                    matched_new.add(new_idx)
                    break
    # Старые варианты без пары в новом наборе: добавляем, если голоса за них есть
    have_votes = set()
    for vote in snapshot.get("votes") or []:
        for oi in vote.get("option_ids") or []:
            have_votes.add(int(oi))
    used_texts = {str(o.get("text", "")) for o in fresh}
    for old_idx, old_opt in enumerate(old_options):
        if old_idx in option_map or old_idx not in have_votes:
            continue
        text = str(old_opt.get("text") or "").strip()
        if not text:
            continue
        base, n = text, 2
        while text in used_texts:
            suffix = f" ({n})"
            text = base[:100 - len(suffix)].rstrip() + suffix
            n += 1
        used_texts.add(text)
        option_map[old_idx] = len(fresh)
        fresh.append({
            "text": text,
            "book_id": old_opt.get("book_id"),
            "author": old_opt.get("author", ""),
            "title": old_opt.get("title", ""),
            "genre": old_opt.get("genre", ""),
        })
    # Если вариант добавлен сверх лимита 10 — оставляем его только если он в option_map
    limit = 10
    while len(fresh) > limit:
        last = len(fresh) - 1
        if last in option_map.values():
            break
        fresh.pop()
    return fresh, option_map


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
    # Голоса теперь в завершённом опросе: админ может сохранить их для нового
    await reply.answer(
        "Нужно перезапустить опрос с теми же голосами? Сохраните голоса — "
        "и запустите новый опрос с перенесёнными голосами.",
        reply_markup=keyboards.vote_snapshot_after_finish_kb(),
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
                      scope="между лидерами ничьей")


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


_VOTING_ACTIONS = {
    "vote_genre": _vote_genre,
    "vote_book": _vote_book,
    "vote_finish": _finish_vote,
    "vote_results": _view_results,
    "vote_announce": _announce_book,
}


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


@private_router.callback_query(F.data == "vote_snapshot_save")
async def vote_snapshot_save(callback: CallbackQuery):
    """Админ сохраняет голоса активного опроса для переноса в новый опрос."""
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    if not claim_callback(callback):
        await callback.answer()
        return
    await callback.answer()
    await _save_vote_snapshot(callback.message, callback.from_user.id)


@private_router.callback_query(F.data.in_(["votebook_genre", "votebook_any", "votebook_cancel"]))
async def voting_book_choice(callback: CallbackQuery, state: FSMContext):
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    if not claim_callback(callback):
        await callback.answer()
        return
    await callback.answer()
    data = await state.get_data()
    snapshot = data.get("vote_snapshot")
    await state.update_data(vote_snapshot=None)
    if callback.data == "votebook_cancel":
        try:
            await callback.message.edit_text("❌ Голосование отменено.")
        except Exception:
            await callback.message.answer("❌ Голосование отменено.")
        return
    genre = []
    if callback.data == "votebook_genre":
        genre = voting.get_chosen_genres()
    await _start_book_poll(callback.message, genre, snapshot=snapshot)


async def _save_vote_snapshot(reply: Message, admin_id: int, requested_kind=None):
    """Сохраняет голоса для переноса в новый опрос.

    Берём активный опрос, если он есть; иначе — последний завершённый
    нужного типа (requested_kind) или любой завершённый (кнопка после
    «⏹ Завершить голосование»).
    """
    snapshot = voting.export_votes()
    if snapshot is None:
        snapshot = voting.export_last_finished(requested_kind)
    if snapshot is None:
        await reply.answer("ℹ️ Нет голосов для сохранения — сначала проведите опрос.")
        return
    storage.save_poll_snapshot(admin_id, snapshot)
    votes = snapshot.get("votes") or []
    total_marks = sum(len(v.get("option_ids") or []) for v in votes)
    kind = snapshot.get("kind")
    kind_name = "по жанру" if kind == "genre" else "по книге месяца" if kind == "book" else "голосования"
    if voting.get_active():
        hint = ("Голоса можно перенести в новый опрос после завершения текущего: "
                "кнопка «🔁 Новый опрос с перенесёнными голосами» в меню «Голосование».")
    else:
        hint = (f"Запустите новый опрос ({kind_name}) — в меню появится кнопка "
                f"«🔁 Новый опрос с перенесёнными голосами»: она создаст опрос и "
                f"сразу внесёт в него эти голоса.")
    await reply.answer(
        f"💾 Голоса сохранены: {total_marks} отметок от {len(votes)} участник(ов).\n{hint}"
    )
