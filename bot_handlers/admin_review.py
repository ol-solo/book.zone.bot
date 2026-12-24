# -*- coding: utf-8 -*-
"""Ревью книг: GigaChat + поиск ссылки, ручной ввод и подтверждение (только админы)."""
import asyncio

from aiogram import F
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message

import book_links
import formatters
import genres
import gigachat_meta
import keyboards
import runtime
import storage
import texts
from bot_handlers.common import ReviewBook, claim_callback, private_router


def _review_payload(pending, page=0):
    chunk, page, pages = formatters.page_slice(pending, page)
    text = f"🔧 Выберите книгу для ревью (не прошли ревью: {len(pending)}):"
    if pages > 1:
        text += f"\nСтраница {page + 1}/{pages}"
    return text, keyboards.review_list_kb(chunk, page, pages)


@private_router.message(F.text == "Ревью книг")
async def start_review(message: Message):
    """В список попадают только книги, ещё не прошедшие ревью (reviewed=False)."""
    if not runtime.is_bot_admin(message.from_user.id):
        await message.answer(texts.ADMIN_ONLY_COMMAND)
        return
    pending = storage.list_books(reviewed=False)
    if not pending:
        await message.answer("📭 Нет книг для ревью.")
        return
    text, kb = _review_payload(pending, 0)
    await message.answer(text, reply_markup=kb)


@private_router.callback_query(F.data.startswith("review_page_"))
async def review_page(callback: CallbackQuery):
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    await callback.answer()
    try:
        page = int(callback.data.split("_")[-1])
    except ValueError:
        page = 0
    pending = storage.list_books(reviewed=False)
    if not pending:
        await callback.message.edit_text("📭 Нет книг для ревью.")
        return
    text, kb = _review_payload(pending, page)
    await callback.message.edit_text(text, reply_markup=kb)


@private_router.callback_query(F.data.regexp(r"^review_\d+$"))
async def start_book_review(callback: CallbackQuery, state: FSMContext):
    """Админ выбрал книгу — сразу спрашиваем GigaChat (страна, жанр, страницы,
    описание) и ищем ссылку на Яндекс Книгах / Флибусте."""
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_REVIEW, show_alert=True)
        return
    if not claim_callback(callback):
        await callback.answer()
        return
    await callback.answer()
    try:
        book_id = int(callback.data.split("_", 1)[1])
    except (IndexError, ValueError):
        await callback.message.answer("❌ Книга не найдена — начните ревью заново.")
        return
    book = storage.get_book(book_id)
    if book is None:
        await callback.message.answer("❌ Книга не найдена — начните ревью заново.")
        return
    author, title = book["author"], book["title"]
    await state.set_data({
        "book_id": book_id,
        "author": author,
        "title": title,
        "link": book.get("link", ""),
    })
    await state.set_state(ReviewBook.searching)
    await callback.message.answer("🔍 Спрашиваю GigaChat и ищу ссылку...")
    await _run_gigachat_search(callback.message, state)


async def _run_gigachat_search(message: Message, state: FSMContext):
    data = await state.get_data()
    author, title = data["author"], data["title"]

    try:
        result = await asyncio.to_thread(gigachat_meta.lookup_book, author, title)
    except gigachat_meta.GigaChatError as e:
        await _ask_country_manually(message, state, f"❌ GigaChat недоступен: {e}.")
        return

    if not (result["found"] and (result["genre"] or result["description"])):
        await _ask_country_manually(message, state, "❌ GigaChat не узнал книгу.")
        return

    # канонические имя автора и название от GigaChat: по ним ищем ссылку
    # и именно их сохраняем в таблицу вместо исходных (как их записали в группе)
    canon_author = result.get("author_full") or author
    canon_title = result.get("title_full") or title
    link, source = await asyncio.to_thread(book_links.find_link, canon_author, canon_title)
    if link and not data.get("link"):
        link_source = source
    elif data.get("link"):
        link, link_source = data["link"], "из таблицы"
    else:
        link_source = None

    await state.update_data(
        author=canon_author,
        title=canon_title,
        country=result.get("country") or "",
        genre=result.get("genre", ""),
        pages=result.get("pages", 0),
        description=result.get("description", ""),
        link=link or "",
    )
    link_line = f"🔗 {link} ({link_source})" if link else "🔗 не найдена"
    renamed_line = (
        f"✏️ Написание обновится (было: {author} — {title})\n"
        if canon_author != author or canon_title != title else ""
    )
    await message.answer(
        f"✅ Найдено:\n"
        f"📘 {canon_title}\n"
        f"✍️ {canon_author}\n"
        f"{renamed_line}"
        f"🌍 {result.get('country') or '—'}\n"
        f"🎭 {result['genre'] or '—'}\n"
        f"🔢 {result['pages'] or '—'}\n"
        f"📝 {(result['description'] or '—')[:500]}\n"
        f"{link_line}",
        reply_markup=keyboards.giga_data_kb(),
    )


async def _ask_country_manually(message: Message, state: FSMContext, reason: str):
    await message.answer(f"{reason}\nВыберите страну вручную:", reply_markup=keyboards.country_kb())
    await state.set_state(ReviewBook.waiting_country)


# --- Ручной ввод (если GigaChat книгу не узнал) ---
@private_router.callback_query(ReviewBook.waiting_country, F.data.startswith("country_"))
async def process_country(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(country="отечественная" if "russia" in callback.data else "зарубежная")
    await callback.message.answer("🎭 Выберите жанр:", reply_markup=keyboards.genre_kb())
    await state.set_state(ReviewBook.waiting_genre)


@private_router.callback_query(F.data == "use_giga_data")
async def use_giga_data(callback: CallbackQuery, state: FSMContext):
    if not claim_callback(callback):
        await callback.answer()
        return
    await callback.answer()
    data = await state.get_data()
    if "genre" not in data:
        await callback.message.answer("Данные устарели — начните ревью заново.")
        return
    await callback.message.answer("✅ Данные приняты.")
    await ask_link_or_file(callback.message, state)


@private_router.callback_query(F.data == "edit_manually")
async def edit_manually(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.answer("✏️ Редактирование.\n🎭 Выберите жанр:",
                                  reply_markup=keyboards.genre_kb())
    await state.set_state(ReviewBook.waiting_genre)


# --- FSM: ручной ввод ---
@private_router.callback_query(ReviewBook.waiting_genre, F.data.startswith("genre_"))
async def process_genre_choice(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    try:
        index = int(callback.data.split("_", 1)[1])
    except (IndexError, ValueError):
        return
    if not 0 <= index < len(genres.GENRES):
        return
    genre = genres.GENRES[index]
    await state.update_data(genre=genre)
    await callback.message.answer(f"🎭 Жанр: {genre}\n🔢 Страницы:")
    await state.set_state(ReviewBook.waiting_pages)


@private_router.message(ReviewBook.waiting_genre, ~F.text.startswith("/"))
async def process_genre(message: Message, state: FSMContext):
    canonical = genres.canonical(message.text)
    if canonical is None:
        await message.answer(
            "🎭 Выберите жанр из списка кнопками (или введите один из канонических: "
            + ", ".join(genres.GENRES) + ").",
            reply_markup=keyboards.genre_kb(),
        )
        return
    await state.update_data(genre=canonical)
    await message.answer("🔢 Страницы:")
    await state.set_state(ReviewBook.waiting_pages)


@private_router.message(ReviewBook.waiting_pages, ~F.text.startswith("/"))
async def process_pages(message: Message, state: FSMContext):
    try:
        pages = int(message.text)
    except (TypeError, ValueError):
        await message.answer("Введите число.")
        return
    await state.update_data(pages=pages)
    await message.answer("📝 Описание:")
    await state.set_state(ReviewBook.waiting_description)


@private_router.message(ReviewBook.waiting_description, ~F.text.startswith("/"))
async def process_desc(message: Message, state: FSMContext):
    await state.update_data(description=message.text)
    await ask_link_or_file(message, state)


async def ask_link_or_file(message: Message, state: FSMContext):
    data = await state.get_data()
    current = (data.get("link") or "").strip()
    if current:
        text = f"Ссылка: {current}\nОставить её или ввести другую?"
    else:
        text = "Есть ссылка?"
    await message.answer(text, reply_markup=keyboards.link_choice_kb(bool(current)))
    await state.set_state(ReviewBook.waiting_link_or_file)


@private_router.callback_query(ReviewBook.waiting_link_or_file, F.data == "link_keep")
async def keep_link(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await show_confirmation(callback.message, state)


@private_router.callback_query(ReviewBook.waiting_link_or_file, F.data == "link_yes")
async def ask_link(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.answer("📎 Введите ссылку:")
    await state.set_state(ReviewBook.confirm)


@private_router.callback_query(ReviewBook.waiting_link_or_file, F.data == "link_none")
async def skip_link(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await state.update_data(link="")
    await show_confirmation(callback.message, state)


@private_router.message(ReviewBook.confirm, F.text, ~F.text.startswith("/"))
async def save_link(message: Message, state: FSMContext):
    await state.update_data(link=message.text.strip())
    await show_confirmation(message, state)


async def show_confirmation(message: Message, state: FSMContext):
    data = await state.get_data()
    description = str(data.get("description", "") or "")
    link = data.get("link", "")
    if len(description) > formatters.DESCRIPTION_MAX:
        await message.answer(f"Слишком длинное описание — сохраню первые {formatters.DESCRIPTION_MAX} символов.")
        description = formatters.clip(description, formatters.DESCRIPTION_MAX)
        await state.update_data(description=description)
    text = (
        f"📋 Подтвердите:\n"
        f"📘 {data.get('title', '')}\n"
        f"✍️ {data.get('author', '')}\n"
        f"🌍 {data.get('country', '')}\n"
        f"🎭 {data.get('genre', '') or '—'}\n"
        f"🔢 {data.get('pages', 0) or '—'}\n"
        f"📝 {description[:100]}{'...' if len(description) > 100 else ''}\n"
        f"🔗 {link if link else '—'}"
    )
    await message.answer(text, reply_markup=keyboards.confirm_book_kb())


@private_router.callback_query(F.data == "save_book")
async def save_book(callback: CallbackQuery, state: FSMContext):
    if not claim_callback(callback):
        await callback.answer()
        return
    await callback.answer()
    data = await state.get_data()
    book_id = data.get("book_id")
    if book_id is None:
        await callback.message.answer("❌ Данные ревью потеряны — начните заново.")
        await state.clear()
        return
    updated = storage.update_book(
        book_id,
        author=data.get("author", ""),
        title=data.get("title", ""),
        country=data.get("country", ""),
        genre=data.get("genre", ""),
        pages=data.get("pages", 0),
        description=data.get("description", ""),
        link=data.get("link", ""),
        reviewed=True,
    )
    if not updated:
        await callback.message.answer("❌ Книга не найдена — начните ревью заново.")
        await state.clear()
        return
    # Сбрасываем состояние ДО ответа: если Telegram повторит тот же callback,
    # обработчик не увидит повторно book_id и не создаст книгу-дубль.
    await state.clear()
    await callback.message.answer("✅ Книга добавлена в список!")


@private_router.callback_query(F.data == "cancel_book")
async def cancel_book(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    await callback.message.answer("❌ Отменено.")
    await state.clear()


# --- Массовое ревью (кнопка «Ревью всех») ---
async def _review_one(book):
    """Пытается провести ревью одной книги через GigaChat.

    Возвращает обновлённые поля (dict) или None, если книгу не удалось
    распознать (тогда она остаётся в списке на ручное ревью).
    """
    author, title = book.get("author", ""), book.get("title", "")
    try:
        result = await asyncio.to_thread(gigachat_meta.lookup_book, author, title)
    except Exception:
        return None
    if not (result.get("found") and (result.get("genre") or result.get("description"))):
        return None
    canon_author = result.get("author_full") or author
    canon_title = result.get("title_full") or title
    try:
        link, _source = await asyncio.to_thread(book_links.find_link, canon_author, canon_title)
    except Exception:
        link = None
    return {
        "author": canon_author,
        "title": canon_title,
        "country": result.get("country") or "",
        "genre": result.get("genre", ""),
        "pages": result.get("pages", 0),
        "description": result.get("description", ""),
        "link": link or book.get("link", ""),
        "reviewed": True,
    }


@private_router.callback_query(F.data == "review_all")
async def review_all(callback: CallbackQuery):
    """Массовое ревью всех unreviewed-книг. Идёт конкурентно, по одной строке
    прогресса; книги, которые GigaChat не узнал, остаются на ручное ревью."""
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_REVIEW, show_alert=True)
        return
    if not claim_callback(callback):
        await callback.answer()
        return
    await callback.answer()
    chat_id = callback.message.chat.id if callback.message else callback.from_user.id
    pending = storage.list_books(reviewed=False)
    if not pending:
        await callback.message.answer("📭 Нет книг для ревью.")
        return
    total = len(pending)
    await callback.message.answer(
        f"🚀 Ревью всех: {total} книг. Это может занять несколько минут..."
    )
    done = 0
    updated = 0
    failed = 0
    failed_titles = []
    for book in pending:
        fields = await _review_one(book)
        if fields is None:
            failed += 1
            failed_titles.append(f"{book.get('author', '')} — {book.get('title', '')}".strip(" —"))
        elif storage.update_book(book["id"], **fields):
            updated += 1
        else:
            failed += 1
        done += 1
        if done % 10 == 0 or done == total:
            try:
                await runtime.bot.send_message(
                    chat_id, f"🚀 Ревью всех: {done}/{total} (обновлено {updated}, не распознано {failed})"
                )
            except Exception:
                pass
    text = f"✅ Массовое ревью завершено: обновлено {updated}, не распознано {failed}."
    if failed_titles:
        text += "\n\nОстались на ручное ревью:\n" + "\n".join(f"• {t}" for t in failed_titles[:20])
        if len(failed_titles) > 20:
            text += f"\n… и ещё {len(failed_titles) - 20}"
    await runtime.bot.send_message(chat_id, text)
