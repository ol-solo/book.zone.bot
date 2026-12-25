# -*- coding: utf-8 -*-
"""Клавиатуры бота: reply-меню и inline-кнопки."""
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from formatters import book_button_text
import genres

USER_BUTTONS = [
    "Библиотека",
]
ADMIN_BUTTONS = [
    "Ревью книг",
    "Голосование",
]
KEYBOARD_COLUMNS = 2  # кнопки по две в ряд, чтобы панель не занимала пол-экрана


def _kb_rows(buttons):
    return [
        [KeyboardButton(text=t) for t in buttons[i:i + KEYBOARD_COLUMNS]]
        for i in range(0, len(buttons), KEYBOARD_COLUMNS)
    ]


def get_user_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=_kb_rows(USER_BUTTONS), resize_keyboard=True)


def get_admin_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(keyboard=_kb_rows(USER_BUTTONS + ADMIN_BUTTONS), resize_keyboard=True)


def library_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✍️ Предложить книгу", callback_data="library_offer")],
        [InlineKeyboardButton(text="📖 Список для чтения", callback_data="library_reading")],
        [InlineKeyboardButton(text="✅ Прочитанные книги", callback_data="library_read")],
    ])


def book_list_kb(books, page: int = 0, pages: int = 1) -> InlineKeyboardMarkup:
    """Кнопка на каждую книгу страницы (callback_data: bookcard_<id>) и навигация."""
    rows = [
        [InlineKeyboardButton(text=book_button_text(row), callback_data=f"bookcard_{row['id']}")]
        for row in books
    ]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="← Назад", callback_data=f"reading_page_{page - 1}"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton(text="Вперёд →", callback_data=f"reading_page_{page + 1}"))
    if nav:
        rows.append(nav)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def book_list_page_kb(books, page: int = 0, pages: int = 1) -> InlineKeyboardMarkup:
    """То же, что book_list_kb, но страницы прочитанных (callback_data back_read_page_*)."""
    rows = [
        [InlineKeyboardButton(text=book_button_text(row), callback_data=f"bookcard_{row['id']}")]
        for row in books
    ]
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="← Назад", callback_data=f"read_page_{page - 1}"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton(text="Вперёд →", callback_data=f"read_page_{page + 1}"))
    if nav:
        rows.append(nav)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def book_card_kb(back_data: str, mark_read: bool = False, book_id=None,
                 can_delete: bool = False) -> InlineKeyboardMarkup:
    """Кнопка «назад» + для админа — «отметить прочитанной» (если книга ещё в списке для чтения)
    и «удалить из библиотеки» (чистка дублей)."""
    rows = []
    if mark_read and book_id is not None:
        rows.append([InlineKeyboardButton(text="✅ Отметить прочитанной",
                                          callback_data=f"mark_read_{book_id}")])
    if can_delete and book_id is not None:
        rows.append([InlineKeyboardButton(text="🗑 Удалить из библиотеки",
                                          callback_data=f"del_book_{book_id}")])
    rows.append([InlineKeyboardButton(text="← Назад к списку", callback_data=back_data)])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_delete_kb(book_id, back_data: str) -> InlineKeyboardMarkup:
    """Подтверждение удаления книги из библиотеки (защита от случайного нажатия)."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗑 Да, удалить", callback_data=f"del_book_yes_{book_id}")],
        [InlineKeyboardButton(text="← Отмена", callback_data=back_data)],
    ])


def review_list_kb(pending, page: int = 0, pages: int = 1) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(
            text=f"{row['author'] or '—'} — {row['title']}",
            callback_data=f"review_{row['id']}",
        )]
        for row in pending
    ]
    if pending:
        rows.append([InlineKeyboardButton(text="🚀 Ревью всех (GigaChat)",
                                          callback_data="review_all")])
    nav = []
    if page > 0:
        nav.append(InlineKeyboardButton(text="← Назад", callback_data=f"review_page_{page - 1}"))
    if page < pages - 1:
        nav.append(InlineKeyboardButton(text="Вперёд →", callback_data=f"review_page_{page + 1}"))
    if nav:
        rows.append(nav)
    return InlineKeyboardMarkup(inline_keyboard=rows)


def genre_kb() -> InlineKeyboardMarkup:
    """Выбор канонического жанра (inline). callback_data: genre_<index>."""
    rows = [
        [InlineKeyboardButton(text=g, callback_data=f"genre_{i}")]
        for i, g in enumerate(genres.GENRES)
    ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def giga_data_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Использовать", callback_data="use_giga_data")],
        [InlineKeyboardButton(text="✏️ Редактировать", callback_data="edit_manually")],
    ])


def country_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🇷🇺 Отечественная", callback_data="country_russia")],
        [InlineKeyboardButton(text="🌍 Зарубежная", callback_data="country_foreign")],
    ])


def link_choice_kb(has_link: bool) -> InlineKeyboardMarkup:
    if has_link:
        rows = [
            [InlineKeyboardButton(text="✅ Оставить найденную ссылку", callback_data="link_keep")],
            [InlineKeyboardButton(text="✏️ Ввести другую", callback_data="link_yes")],
            [InlineKeyboardButton(text="⏭ Без ссылки", callback_data="link_none")],
        ]
    else:
        rows = [
            [InlineKeyboardButton(text="🔗 Есть ссылка", callback_data="link_yes")],
            [InlineKeyboardButton(text="⏭ Нет ссылки и файла", callback_data="link_none")],
        ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def confirm_book_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✅ Сохранить", callback_data="save_book")],
        [InlineKeyboardButton(text="❌ Отмена", callback_data="cancel_book")],
    ])


def voting_menu_kb(has_active: bool = False, has_snapshot: bool = False) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text="🗳 Голосование по жанру", callback_data="vote_genre")],
        [InlineKeyboardButton(text="📚 Голосование по книге месяца", callback_data="vote_book")],
        [InlineKeyboardButton(text="⏹ Завершить голосование", callback_data="vote_finish")],
        [InlineKeyboardButton(text="📊 Просмотр результатов", callback_data="vote_results")],
        [InlineKeyboardButton(text="📣 Объявление книги месяца", callback_data="vote_announce")],
        [InlineKeyboardButton(text="⚙️ Топики", callback_data="topics_menu")],
    ]
    if has_active:
        rows.append([InlineKeyboardButton(
            text="💾 Сохранить голоса для нового опроса",
            callback_data="vote_snapshot_save")])
    if has_snapshot:
        rows.append([InlineKeyboardButton(text="🔁 Новый опрос с перенесёнными голосами",
                                          callback_data="vote_import_votes")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def choose_book_scope_kb(chosen_genre) -> InlineKeyboardMarkup:
    """chosen_genre — строка (один жанр) или список жанров (при ничьей их несколько)."""
    if isinstance(chosen_genre, (list, tuple, set)):
        names = [str(g) for g in chosen_genre if str(g).strip()]
    else:
        names = [str(chosen_genre)] if chosen_genre else []
    if names:
        label = ", ".join(f"«{g}»" for g in names)
        rows = [
            [InlineKeyboardButton(text=f"🎭 По жанру {label}", callback_data="votebook_genre")],
            [InlineKeyboardButton(text="📚 Без жанра (все книги)", callback_data="votebook_any")],
        ]
    else:
        rows = [
            [InlineKeyboardButton(text="✅ Да, продолжить", callback_data="votebook_any")],
            [InlineKeyboardButton(text="❌ Отмена", callback_data="votebook_cancel")],
        ]
    return InlineKeyboardMarkup(inline_keyboard=rows)


def vote_snapshot_after_finish_kb() -> InlineKeyboardMarkup:
    """После завершения опроса: сохранить итоговые голоса для нового опроса."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💾 Сохранить голоса для нового опроса",
                              callback_data="vote_snapshot_save")],
    ])


def tie_rerun_kb() -> InlineKeyboardMarkup:
    """Кнопка переголосования при ничье по книге (в личке админа)."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🔁 Переголосовать между лидерами",
                              callback_data="rerun_book_tie")],
    ])


def topics_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🗳 Топик для опросов (жанр и книга месяца)",
                              callback_data="topics_kind_voting")],
        [InlineKeyboardButton(text="📣 Топик для объявления книги месяца",
                              callback_data="topics_kind_announce")],
        [InlineKeyboardButton(text="🧪 Проверить опросы", callback_data="topics_test_voting")],
        [InlineKeyboardButton(text="🧪 Проверить объявление", callback_data="topics_test_announce")],
        [InlineKeyboardButton(text="← Назад", callback_data="vote_menu")],
    ])


def topics_picker_kb(kind: str, seen: list) -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton(text=f"Топик {tid}", callback_data=f"topics_pick_{kind}_{tid}")]
        for tid in sorted(seen)
    ]
    rows.append([InlineKeyboardButton(text="💬 Общий чат (General)", callback_data=f"topics_pick_{kind}_0")])
    rows.append([InlineKeyboardButton(text="✏️ Ввести ID вручную", callback_data=f"topics_manual_{kind}")])
    rows.append([InlineKeyboardButton(text="← Назад", callback_data="topics_menu")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def topic_closed_kb(kind: str) -> InlineKeyboardMarkup:
    """Кнопки при ошибке отправки в закрытый топик: переключиться на General или настроить."""
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💬 Слать в общий чат (General)",
                              callback_data=f"topics_pick_{kind}_0")],
        [InlineKeyboardButton(text="⚙️ Настроить топики", callback_data="topics_menu")],
    ])


def topics_manual_cancel_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="← Отмена", callback_data="topics_menu")],
    ])
