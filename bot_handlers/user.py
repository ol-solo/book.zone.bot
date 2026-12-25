# -*- coding: utf-8 -*-
"""Хендлеры участников: /start, библиотека, предложение книги, списки, /export, импорт."""
import asyncio
import logging

from aiogram import F
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, FSInputFile, Message

import formatters
import keyboards
import runtime
import storage
import texts
from bot_handlers.common import (
    AddBook,
    claim_callback,
    download_document_bytes,
    private_router,
)


_READING_TITLE = "📚 Для чтения"
_READ_TITLE = "📖 Прочитаны"


def _list_payload(books, title, page=0, kb_builder=None):
    """Текст + клавиатура страницы списка. page — с 0."""
    chunk, page, pages = formatters.page_slice(books, page)
    header = f"{title} ({len(books)})"
    if pages > 1:
        header += f" стр. {page + 1}/{pages}"
    text = f"{header}:\nВыберите книгу, чтобы открыть карточку:"
    if kb_builder is None:
        kb_builder = keyboards.book_list_kb
    return text, kb_builder(chunk, page, pages)


async def _show_reading_list(message: Message, page: int = 0):
    books = await asyncio.to_thread(storage.list_books, read=False, reviewed=True)
    if not books:
        await message.answer("📭 Пусто.")
        return
    text, kb = _list_payload(books, _READING_TITLE, page)
    await message.answer(text, reply_markup=kb)


async def _show_read_list(message: Message, page: int = 0):
    books = await asyncio.to_thread(storage.list_books, read=True)
    if not books:
        await message.answer("📭 Пусто.")
        return
    text, kb = _list_payload(books, _READ_TITLE, page, keyboards.book_list_page_kb)
    await message.answer(text, reply_markup=kb)


@private_router.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    # /start — надёжный выход из любого начатого сценария (ввод книги, ревью, топики),
    # даже если пользователь застрял в середине диалога.
    await state.clear()
    runtime.invalidate_member_cache(message.from_user.id)
    kb = keyboards.get_admin_kb() if runtime.is_bot_admin(message.from_user.id) else keyboards.get_user_kb()
    await message.answer(texts.WELCOME, reply_markup=kb)


# --- Пользователь: библиотека ---
@private_router.message(F.text == "Библиотека")
async def library_menu(message: Message):
    await message.answer(texts.LIBRARY_MENU_TEXT, reply_markup=keyboards.library_menu_kb())


async def _start_suggest(message: Message, state: FSMContext):
    await message.answer("✍️ Введите автора:")
    await state.set_state(AddBook.waiting_for_author)


@private_router.callback_query(F.data.in_(["library_offer", "library_reading", "library_read"]))
async def library_action(callback: CallbackQuery, state: FSMContext):
    await callback.answer()
    if callback.data == "library_offer":
        await _start_suggest(callback.message, state)
    elif callback.data == "library_reading":
        await _show_reading_list(callback.message)
    else:
        await _show_read_list(callback.message)


@private_router.callback_query(F.data.startswith("bookcard_"))
async def show_book_card(callback: CallbackQuery):
    if not claim_callback(callback):
        await callback.answer()
        return
    try:
        book_id = int(callback.data.split("_", 1)[1])
    except (IndexError, ValueError):
        await callback.answer("Книга не найдена.", show_alert=True)
        return
    row = storage.get_book(book_id)
    if row is None:
        await callback.answer("Книга не найдена.", show_alert=True)
        return
    if not (row["reviewed"] or row["read"]):
        await callback.answer("Книга ещё не прошла ревью.", show_alert=True)
        return
    await callback.answer()
    back_data = "back_read" if row["read"] else "back_reading"
    is_admin = runtime.is_bot_admin(callback.from_user.id)
    await callback.message.edit_text(
        formatters.format_book_card(row),
        reply_markup=keyboards.book_card_kb(
            back_data, mark_read=is_admin and not row["read"], book_id=book_id,
            can_delete=is_admin))


@private_router.callback_query(F.data.startswith("mark_read_"))
async def mark_book_read(callback: CallbackQuery):
    """Админ отмечает книгу прочитанной прямо из её карточки."""
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    if not claim_callback(callback):
        await callback.answer()
        return
    try:
        book_id = int(callback.data.split("_", 2)[2])
    except (IndexError, ValueError):
        await callback.answer("Книга не найдена.", show_alert=True)
        return
    if not storage.update_book(book_id, read=True):
        await callback.answer("Книга не найдена.", show_alert=True)
        return
    await callback.answer("✅ Отмечено прочитанным")
    row = storage.get_book(book_id)
    await callback.message.edit_text(
        formatters.format_book_card(row),
        reply_markup=keyboards.book_card_kb("back_read", mark_read=False,
                                            book_id=book_id, can_delete=True),
    )
    await callback.message.answer("✅ Книга отмечена прочитанной и убрана из списка для чтения.")


@private_router.callback_query(F.data.regexp(r"^del_book_\d+$"))
async def delete_book_ask(callback: CallbackQuery):
    """Админ нажал «🗑 Удалить из библиотеки» в карточке — спрашиваем подтверждение."""
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    if not claim_callback(callback):
        await callback.answer()
        return
    try:
        book_id = int(callback.data.split("_", 2)[2])
    except (IndexError, ValueError):
        await callback.answer("Книга не найдена.", show_alert=True)
        return
    row = storage.get_book(book_id)
    if row is None:
        await callback.answer("Книга не найдена.", show_alert=True)
        return
    await callback.answer()
    back_data = "back_read" if row["read"] else "back_reading"
    await callback.message.edit_text(
        f"🗑 Удалить книгу из библиотеки?\n\n"
        f"📘 {row['title']}\n✍️ {row['author'] or '—'}\n\n"
        f"Это действие нельзя отменить. Используйте для дублей и ошибочных записей.",
        reply_markup=keyboards.confirm_delete_kb(book_id, back_data),
    )


@private_router.callback_query(F.data.regexp(r"^del_book_yes_\d+$"))
async def delete_book_confirm(callback: CallbackQuery):
    """Подтверждённое удаление книги (только админ)."""
    if not runtime.is_bot_admin(callback.from_user.id):
        await callback.answer(texts.ADMIN_ONLY_ACTION, show_alert=True)
        return
    if not claim_callback(callback):
        await callback.answer()
        return
    try:
        book_id = int(callback.data.split("_", 3)[3])
    except (IndexError, ValueError):
        await callback.answer("Книга не найдена.", show_alert=True)
        return
    row = storage.get_book(book_id)
    if row is None or not storage.delete_book(book_id):
        await callback.answer("Книга не найдена.", show_alert=True)
        return
    await callback.answer("🗑 Книга удалена")
    label = f"{row['author']} — {row['title']}" if row["author"] else row["title"]
    back_data = "back_read" if row["read"] else "back_reading"
    if back_data == "back_read":
        books, title = storage.list_books(read=True), _READ_TITLE
    else:
        books, title = storage.list_books(read=False, reviewed=True), _READING_TITLE
    if not books:
        await callback.message.edit_text(f"🗑 Удалено: {label}\n\n📭 Список пуст.")
        return
    text, kb = _list_payload(books, title, 0,
                             keyboards.book_list_page_kb if back_data == "back_read" else None)
    await callback.message.edit_text(f"🗑 Удалено: {label}\n\n{text}", reply_markup=kb)


@private_router.callback_query(F.data.in_(["back_reading", "back_read"]))
async def book_list_back(callback: CallbackQuery):
    await callback.answer()
    if callback.data == "back_read":
        books, title = storage.list_books(read=True), _READ_TITLE
    else:
        books, title = storage.list_books(read=False, reviewed=True), _READING_TITLE
    if not books:
        await callback.message.edit_text("📭 Пусто.")
        return
    text, kb = _list_payload(books, title, 0, keyboards.book_list_page_kb if callback.data == "back_read" else None)
    await callback.message.edit_text(text, reply_markup=kb)


@private_router.callback_query(F.data.startswith("reading_page_"))
async def reading_list_page(callback: CallbackQuery):
    await callback.answer()
    try:
        page = int(callback.data.split("_")[-1])
    except ValueError:
        page = 0
    books = storage.list_books(read=False, reviewed=True)
    if not books:
        await callback.message.edit_text("📭 Пусто.")
        return
    text, kb = _list_payload(books, _READING_TITLE, page)
    await callback.message.edit_text(text, reply_markup=kb)


@private_router.callback_query(F.data.startswith("read_page_"))
async def read_list_page(callback: CallbackQuery):
    await callback.answer()
    try:
        page = int(callback.data.split("_")[-1])
    except ValueError:
        page = 0
    books = storage.list_books(read=True)
    if not books:
        await callback.message.edit_text("📭 Пусто.")
        return
    text, kb = _list_payload(books, _READ_TITLE, page, keyboards.book_list_page_kb)
    await callback.message.edit_text(text, reply_markup=kb)


# --- Пользователь: предложить книгу ---
@private_router.message(F.text == "Предложить книгу")
async def suggest_book(message: Message, state: FSMContext):
    await _start_suggest(message, state)


_MAX_FIELD_LEN = 200  # чтобы случайный длинный текст не сломал имя кнопки/опрос


@private_router.message(AddBook.waiting_for_author, ~F.text.startswith("/"))
async def process_author(message: Message, state: FSMContext):
    author = (message.text or "").strip()[:_MAX_FIELD_LEN]
    await state.update_data(author=author)
    await message.answer("📘 Введите название:")
    await state.set_state(AddBook.waiting_for_title)


@private_router.message(AddBook.waiting_for_title, ~F.text.startswith("/"))
async def process_title(message: Message, state: FSMContext):
    data = await state.get_data()
    author, title = data["author"], (message.text or "").strip()[:_MAX_FIELD_LEN]
    suggested_by = message.from_user.full_name if message.from_user else ""

    book_id = storage.add_suggestion(author, title, suggested_by=suggested_by)
    if book_id is None:
        await message.answer("❗ Такая книга уже есть.")
    else:
        await message.answer("✅ Книга добавлена. Админу — уведомление.")
        for admin_id in runtime.bot_admins:
            try:
                await runtime.bot.send_message(admin_id, f"🔔 Новая книга: {author} — {title}")
            except Exception:
                pass
    await state.clear()


# --- Пользователь: списки (текстовые кнопки старой клавиатуры) ---
@private_router.message(F.text == "Список для чтения")
async def list_to_read(message: Message):
    await _show_reading_list(message)


@private_router.message(F.text == "Прочитанные книги")
async def list_read(message: Message):
    await _show_read_list(message)


@private_router.message(Command("export"), F.chat.type == "private")
async def export_books(message: Message):
    """Выгружает текущие книги из базы в books.xlsx и присылает файл (только админам)."""
    if not runtime.is_bot_admin(message.from_user.id):
        await message.answer(texts.ADMIN_ONLY_EXPORT)
        return
    try:
        # openpyxl синхронный и на большой базе занимает заметное время —
        # не блокируем им event loop (пока файл пишется, бот не отвечает).
        path = await asyncio.to_thread(storage.export_xlsx)
    except Exception as e:
        logging.warning("Экспорт книг в xlsx не удался: %s", e)
        await message.answer(f"❌ Не удалось выгрузить книги: {e}")
        return
    await message.answer_document(FSInputFile(path, filename="books.xlsx"),
                                  caption=f"📤 Экспорт книг: {len(storage.list_books())} шт.")


@private_router.message(Command("import"), F.chat.type == "private")
async def import_books_command(message: Message):
    """Подсказка к импорту: как отправить файл (сам файл ловит import_books_document)."""
    if not runtime.is_bot_admin(message.from_user.id):
        await message.answer(texts.ADMIN_ONLY_IMPORT)
        return
    await message.answer(texts.IMPORT_HINT)


def _import_result_text(stats: dict) -> str:
    return (f"📥 Импорт завершён:\n"
            f"➕ добавлено: {stats.get('added', 0)}\n"
            f"✏️ обновлено: {stats.get('updated', 0)}\n"
            f"⏭ пропущено (без изменений/по дублю): {stats.get('skipped', 0)}\n"
            f"⚠️ ошибок в строках: {stats.get('errors', 0)}")


@private_router.message(F.document)
async def import_books_document(message: Message):
    """Импорт библиотеки из присланного админом файла .xlsx или .csv.

    Документ может прийти в любой момент (без /import): если файл подходящий —
    импортируем, иначе подсказываем формат. Не-админам — отказ.
    """
    doc = message.document
    if doc is None:
        return
    if not runtime.is_bot_admin(message.from_user.id):
        await message.answer(texts.ADMIN_ONLY_IMPORT)
        return
    name = getattr(doc, "file_name", None) or ""
    guessed = storage.guess_import_format(name)
    if guessed is None:
        # Telegram иногда присылает документ без имени файла — смотрим MIME-тип
        mime = (getattr(doc, "mime_type", None) or "").lower()
        if "spreadsheetml" in mime or "excel" in mime or "openxmlformats" in mime:
            guessed, name = "xlsx", name or "books.xlsx"
        elif mime == "text/csv":
            guessed, name = "csv", name or "books.csv"
    if guessed is None:
        await message.answer(
            "❌ Импорт поддерживает только .xlsx и .csv.\n"
            "Колонки: author, title, country, genre, pages, read, reviewed, "
            "description, link, suggested_by (как в выгрузке /export)."
        )
        return
    try:
        data, _ = await download_document_bytes(doc)
    except ValueError as e:
        await message.answer(f"❌ {e}")
        return
    except Exception as e:
        logging.warning("Не удалось скачать файл для импорта: %s", e)
        await message.answer(f"❌ Не удалось скачать файл: {e}")
        return
    try:
        stats = await asyncio.to_thread(storage.import_books_bytes, data, name)
    except Exception as e:
        logging.warning("Импорт книг из %s не удался: %s", name, e)
        await message.answer(f"❌ Не удалось импортировать «{name}»: {e}")
        return
    await message.answer(_import_result_text(stats))
