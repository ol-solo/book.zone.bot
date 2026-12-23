# -*- coding: utf-8 -*-
"""Слой доступа к данным (DAO) в SQLite (bookzone.db).

Все таблицы и все запросы бота к базе собраны здесь: книги (storage), настройки
топиков (settings.py) и голосования (voting.py) работают через функцию _connect()
этого модуля — одного соединения и одной инициализации схемы.

Таблицы:
  books(id, author, title, country, genre, pages, read, reviewed, description,
        link, suggested_by, created_at, updated_at)
  meta(key, value) — служебные отметки (например, что books.xlsx уже импортирован)
  settings(key, value) — настройки бота (топики форума)
  seen_topics(thread_id, seen_at) — топики, где бот видел сообщения
  polls(id, kind, chat_id, message_id, poll_id, question, thread_id, status,
        winner_idx, created_at, finished_at) — все голосования (и активное, и история)
  poll_options(id, poll_id, idx, text, genre, book_id, author, title, votes)
  poll_votes(poll_id, user_id, option_idx, user_name) — голоса в активном опросе

books.xlsx остаётся только для людей: при первом запуске существующий books.xlsx
один раз импортируется в базу (сам файл не удаляется), а выгрузить текущие книги
можно через export_xlsx() (команда /export в боте).
"""
import os
import sqlite3
from datetime import datetime, timedelta, timezone

from openpyxl import Workbook, load_workbook

# Папка для данных (bookzone.db, books.xlsx). По умолчанию — текущая папка;
# в Docker задаётся DATA_DIR=/data (см. docker-compose.yml в корне проекта).
DATA_DIR = os.getenv("DATA_DIR", "").strip()
DB_FILE = os.path.join(DATA_DIR, "bookzone.db") if DATA_DIR else "bookzone.db"
# Excel-файл: источник разовой миграции при первом запуске и файл для экспорта
BOOKS_FILE = os.path.join(DATA_DIR, "books.xlsx") if DATA_DIR else "books.xlsx"
SHEET = "books"

MSK = timezone(timedelta(hours=3))  # московское время, без перехода на летнее

# Колонки как у бота + кто предложил (необязательная)
COLUMNS = [
    "author", "title", "country", "genre", "pages", "read", "reviewed",
    "description", "link", "suggested_by",
]
_BOOL_FIELDS = ("read", "reviewed")
_STRING_FIELDS = ("author", "title", "country", "genre", "description", "link",
                  "suggested_by")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS books (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    author TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    country TEXT NOT NULL DEFAULT '',
    genre TEXT NOT NULL DEFAULT '',
    pages INTEGER NOT NULL DEFAULT 0,
    read INTEGER NOT NULL DEFAULT 0,
    reviewed INTEGER NOT NULL DEFAULT 0,
    description TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL DEFAULT '',
    suggested_by TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS seen_topics (
    thread_id INTEGER PRIMARY KEY,
    seen_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS polls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL CHECK (kind IN ('genre', 'book')),
    chat_id INTEGER,
    message_id INTEGER,
    poll_id TEXT NOT NULL DEFAULT '',
    question TEXT NOT NULL DEFAULT '',
    thread_id INTEGER,
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'finished', 'cancelled')),
    winner_idx INTEGER,
    created_at TEXT NOT NULL DEFAULT '',
    finished_at TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS poll_options (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    poll_id INTEGER NOT NULL REFERENCES polls(id) ON DELETE CASCADE,
    idx INTEGER NOT NULL,
    text TEXT NOT NULL DEFAULT '',
    genre TEXT NOT NULL DEFAULT '',
    book_id INTEGER REFERENCES books(id) ON DELETE SET NULL,
    author TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    votes INTEGER NOT NULL DEFAULT 0,
    UNIQUE(poll_id, idx)
);
CREATE TABLE IF NOT EXISTS poll_votes (
    poll_id INTEGER NOT NULL REFERENCES polls(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    option_idx INTEGER NOT NULL,
    user_name TEXT NOT NULL DEFAULT '',
    PRIMARY KEY (poll_id, user_id)
);
CREATE INDEX IF NOT EXISTS idx_polls_status ON polls(status);
"""


def _now():
    """Время в МСК — на серверах это обычно UTC, а даты в выгрузке читают люди."""
    return datetime.now(MSK).isoformat(timespec="seconds")


def _to_bool(v):
    if isinstance(v, bool):
        return v
    if v is None:
        return False
    s = str(v).strip().lower()
    return s in ("true", "1", "да", "yes", "y", "истина")


def _to_pages(v):
    if isinstance(v, bool):
        return 0
    try:
        pages = int(float(str(v).strip()))
    except (TypeError, ValueError):
        return 0
    return max(pages, 0)


from utils import norm as _norm


def _db_path(path=None):
    return path or DB_FILE


# Пути, для которых схема уже создана и books.xlsx уже перенесён (инициализация
# выполняется один раз на путь, а не на каждом обращении к базе).
_initialized = set()


def _connect(path=None):
    """Открывает соединение с базой; при первом обращении к пути создаёт схему
    и выполняет разовый перенос books.xlsx."""
    p = _db_path(path)
    if p not in _initialized:
        _init(p)
    conn = sqlite3.connect(p, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def _row_to_book(row):
    d = dict(row)
    d["read"] = bool(d["read"])
    d["reviewed"] = bool(d["reviewed"])
    d["pages"] = int(d["pages"] or 0)
    return d


def _clean_fields(fields):
    """Приводит переданные поля к типам колонок; неизвестные ключи отбрасывает."""
    out = {}
    for key, value in fields.items():
        if key in _BOOL_FIELDS:
            out[key] = 1 if _to_bool(value) else 0
        elif key == "pages":
            out[key] = _to_pages(value)
        elif key in _STRING_FIELDS:
            out[key] = str(value if value is not None else "")
    return out


def _read_xlsx(path):
    """Читает books.xlsx (терпимо к пустым/нечисловым ячейкам) -> список словарей."""
    wb = load_workbook(path, data_only=True, read_only=True)
    try:
        ws = wb[SHEET] if SHEET in wb.sheetnames else wb.worksheets[0]
        rows = ws.iter_rows(values_only=True)
        try:
            header = next(rows)
        except StopIteration:
            return []
        index = {str(name).strip(): i for i, name in enumerate(header) if name is not None}
        out = []
        for row in rows:
            raw = {col: (row[index[col]] if col in index and index[col] < len(row) else None)
                   for col in COLUMNS}
            book = _clean_fields(raw)
            book["title"] = str(book.get("title", "")).strip()
            book["author"] = str(book.get("author", "")).strip()
            if not book["title"]:
                continue
            out.append(book)
        return out
    finally:
        wb.close()


def _init(path=None):
    """Создаёт схему и при первом запуске переносит книги из books.xlsx.

    Вызывается из _connect() один раз на путь (см. _initialized); отдельные
    функции слоя данных её не дёргают.
    """
    conn = sqlite3.connect(_db_path(path), timeout=30)
    conn.row_factory = sqlite3.Row
    try:
        folder = os.path.dirname(os.path.abspath(_db_path(path)))
        if folder and not os.path.isdir(folder):
            os.makedirs(folder, exist_ok=True)
        conn.executescript(_SCHEMA)
        conn.commit()
        row = conn.execute("SELECT value FROM meta WHERE key = 'xlsx_migrated'").fetchone()
        if row is None:
            migrated = 0
            if os.path.exists(BOOKS_FILE):
                try:
                    imported = _read_xlsx(BOOKS_FILE)
                except Exception:
                    imported = []
                existing = {
                    (_norm(r["author"]), _norm(r["title"]))
                    for r in conn.execute("SELECT author, title FROM books").fetchall()
                }
                now = _now()
                for book in imported:
                    key = (_norm(book.get("author", "")), _norm(book.get("title", "")))
                    if key in existing:
                        continue
                    existing.add(key)
                    conn.execute(
                        "INSERT INTO books (author, title, country, genre, pages, read, reviewed, "
                        "description, link, suggested_by, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        tuple(book.get(c, 0 if c in _BOOL_FIELDS or c == "pages" else "")
                              for c in COLUMNS) + (now, now),
                    )
                    migrated += 1
                conn.commit()
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('xlsx_migrated', ?)",
                (_now() if migrated else "",),
            )
            conn.commit()
    finally:
        conn.close()
    _initialized.add(_db_path(path))


def list_books(read=None, reviewed=None, path=None):
    """Все книги (список словарей, по возрастанию id). Можно фильтровать read/reviewed."""
    sql = "SELECT * FROM books"
    where, params = [], []
    if read is not None:
        where.append("read = ?")
        params.append(1 if read else 0)
    if reviewed is not None:
        where.append("reviewed = ?")
        params.append(1 if reviewed else 0)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id"
    conn = _connect(path)
    try:
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return [_row_to_book(r) for r in rows]


def get_book(book_id, path=None):
    """Книга по её стабильному id или None."""
    if not isinstance(book_id, int) or isinstance(book_id, bool):
        return None
    conn = _connect(path)
    try:
        row = conn.execute("SELECT * FROM books WHERE id = ?", (book_id,)).fetchone()
    finally:
        conn.close()
    return _row_to_book(row) if row is not None else None


def _find_book_on(conn, author, title):
    """Поиск дубликата в уже открытом соединении (для транзакции add_book)."""
    a, t = _norm(author), _norm(title)
    for r in conn.execute("SELECT * FROM books ORDER BY id").fetchall():
        if _norm(r["title"]) == t and _norm(r["author"]) == a:
            return _row_to_book(r)
    return None


def find_book(author, title, path=None):
    """Ищет книгу с тем же автором и названием (без учёта регистра/ё). -> dict или None."""
    conn = _connect(path)
    try:
        return _find_book_on(conn, author, title)
    finally:
        conn.close()


def add_book(author, title, path=None, **fields):
    """Добавляет книгу, если такой ещё нет. Возвращает id новой книги или None.

    author/title обязательны (title не пустой); остальные колонки (country, genre,
    pages, read, reviewed, description, link, suggested_by) — через **fields.
    Проверка дубликата и вставка идут в одной транзакции (BEGIN IMMEDIATE), чтобы
    два одновременных предложения одной книги не создали две записи.
    """
    author = str(author or "").strip()
    title = str(title or "").strip()
    if not title:
        return None
    data = {c: (0 if c in _BOOL_FIELDS or c == "pages" else "") for c in COLUMNS}
    data.update(_clean_fields(fields))
    data["author"], data["title"] = author, title
    now = _now()
    conn = _connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        exists = _find_book_on(conn, author, title)
        if exists is not None:
            conn.rollback()
            return None
        cur = conn.execute(
            "INSERT INTO books (author, title, country, genre, pages, read, reviewed, "
            "description, link, suggested_by, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            tuple(data[c] for c in COLUMNS) + (now, now),
        )
        conn.commit()
        return cur.lastrowid
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def add_suggestion(author, title, suggested_by="", path=None):
    """Добавляет книгу-предложение (reviewed=False). Возвращает id или None."""
    return add_book(author, title, path=path, suggested_by=suggested_by)


def update_book(book_id, path=None, **fields):
    """Обновляет поля книги. Возвращает True, если книга найдена и изменена."""
    if not isinstance(book_id, int) or isinstance(book_id, bool):
        return False
    data = _clean_fields(fields)
    if not data:
        return bool(get_book(book_id, path=path))
    data["updated_at"] = _now()
    sets = ", ".join(f"{key} = ?" for key in data)
    values = list(data.values()) + [book_id]
    conn = _connect(path)
    try:
        cur = conn.execute(f"UPDATE books SET {sets} WHERE id = ?", values)
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def clear_all(path=None):
    """Очищает все данные (книги, голосования, настройки). Используется тестами."""
    conn = _connect(path)
    try:
        for table in ("poll_votes", "poll_options", "polls", "seen_topics", "settings", "books"):
            conn.execute(f"DELETE FROM {table}")
        conn.execute("DELETE FROM sqlite_sequence WHERE name IN ('books', 'polls', 'poll_options')")
        conn.commit()
    finally:
        conn.close()


def export_xlsx(path=None):
    """Выгружает все книги из базы в books.xlsx (атомарно). Возвращает путь файла."""
    path = path or BOOKS_FILE
    books = list_books()
    folder = os.path.dirname(os.path.abspath(path))
    if folder and not os.path.isdir(folder):
        os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp.xlsx"
    wb = Workbook()
    ws = wb.active
    ws.title = SHEET
    ws.append(COLUMNS)
    for book in books:
        ws.append([
            bool(book.get(col)) if col in _BOOL_FIELDS else book.get(col, "")
            for col in COLUMNS
        ])
    wb.save(tmp)
    os.replace(tmp, path)
    return path
