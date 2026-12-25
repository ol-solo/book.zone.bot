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
import csv
import io
import os
import sqlite3
from datetime import datetime, timedelta, timezone

from openpyxl import Workbook, load_workbook

import genres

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
    PRIMARY KEY (poll_id, user_id, option_idx)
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

# Хранилище перенесённых голосов (снимок активного опроса) в таблице settings.
_SNAPSHOT_KEY = "poll_vote_snapshot"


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
            text = str(value if value is not None else "").strip() if key == "genre" \
                else str(value if value is not None else "")
            if key == "genre" and text:
                # Жанр приводим к каноническому списку; нераспознанное оставляем как есть.
                text = genres.normalize(text)
            out[key] = text
    return out


def _parse_books(rows):
    """Итератор строк (первая — заголовок) -> список словарей книг.

    Терпимо к пустым/нечисловым ячейкам; строки без названия остаются с пустым
    title — их учитывает в «пропущено» import_books. Поля, которых нет в
    заголовке, остаются пустыми (при импорте это «не трогать»).
    """
    rows = iter(rows)
    try:
        header = next(rows)
    except StopIteration:
        return []
    index = {str(name).strip().lower(): i for i, name in enumerate(header) if name is not None}
    out = []
    for row in rows:
        if row is None:
            continue
        raw = {col: (row[index[col]] if col in index and index[col] < len(row) else None)
               for col in COLUMNS}
        book = _clean_fields(raw)
        book["title"] = str(book.get("title", "")).strip()
        book["author"] = str(book.get("author", "")).strip()
        book["_cols"] = {col for col in COLUMNS if col in index}
        out.append(book)
    return out


def _rows_to_books(rows):
    """То же, что _parse_books, но строки без названия отбрасываются
    (нужно миграции из books.xlsx и чтению файла с диска)."""
    return [b for b in _parse_books(rows) if b.get("title")]


def _read_xlsx(path):
    """Читает книги из xlsx (лист books или первый лист) -> список словарей."""
    wb = load_workbook(path, data_only=True, read_only=True)
    try:
        ws = wb[SHEET] if SHEET in wb.sheetnames else wb.worksheets[0]
        return _rows_to_books(ws.iter_rows(values_only=True))
    finally:
        wb.close()


def _read_csv(path):
    """Читает книги из CSV (разделитель , или ;, кодировка UTF-8/BOM/CP1251)."""
    last_error = None
    for encoding in ("utf-8-sig", "cp1251"):
        try:
            with open(path, "r", encoding=encoding, newline="") as f:
                sample = f.read(4096)
                f.seek(0)
                head = sample.splitlines()[0] if sample else ""
                delimiter = ";" if head.count(";") > head.count(",") else ","
                reader = csv.reader(f, delimiter=delimiter)
                return _rows_to_books(reader)
        except UnicodeDecodeError as e:
            last_error = e
    raise ValueError(f"не удалось прочитать CSV: {last_error}")


def guess_import_format(filename):
    """'xlsx' / 'csv' по расширению имени файла или None."""
    ext = os.path.splitext(str(filename or ""))[1].lower()
    if ext == ".xlsx":
        return "xlsx"
    if ext == ".csv":
        return "csv"
    return None


def read_books_file(path, filename=None):
    """Читает книги из xlsx или csv. Возвращает список книг (см. _rows_to_books)."""
    fmt = guess_import_format(filename if filename is not None else path)
    if fmt is None:
        raise ValueError("поддерживаются только файлы .xlsx и .csv")
    if fmt == "xlsx":
        return _read_xlsx(path)
    return _read_csv(path)


def import_books_bytes(data, filename, path=None):
    """Разбирает xlsx/csv из памяти и импортирует книги. Возвращает статистику."""
    fmt = guess_import_format(filename)
    if fmt is None:
        raise ValueError("поддерживаются только файлы .xlsx и .csv")
    if fmt == "xlsx":
        wb = load_workbook(io.BytesIO(data), data_only=True, read_only=True)
        try:
            ws = wb[SHEET] if SHEET in wb.sheetnames else wb.worksheets[0]
            books = _parse_books(ws.iter_rows(values_only=True))
        finally:
            wb.close()
    else:
        text = None
        for encoding in ("utf-8-sig", "cp1251"):
            try:
                text = data.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        if text is None:
            raise ValueError("не удалось определить кодировку CSV (нужен UTF-8 или CP1251)")
        lines = text.splitlines()
        head = lines[0] if lines else ""
        delimiter = ";" if head.count(";") > head.count(",") else ","
        books = _parse_books(csv.reader(lines, delimiter=delimiter))
    return import_books(books, path=path)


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
        # Однократная нормализация жанров к каноническому списку (см. genres.py).
        row = conn.execute("SELECT value FROM meta WHERE key = 'genres_normalized'").fetchone()
        if row is None:
            now = _now()
            changed = 0
            for r in conn.execute("SELECT id, genre FROM books").fetchall():
                old = str(r["genre"] or "").strip()
                new = genres.normalize(old)
                if new != old:
                    conn.execute("UPDATE books SET genre = ?, updated_at = ? WHERE id = ?",
                                 (new, now, r["id"]))
                    changed += 1
            conn.execute(
                "INSERT OR REPLACE INTO meta (key, value) VALUES ('genres_normalized', ?)",
                (_now() if changed else "",),
            )
            conn.commit()
        # poll_votes: старый PK (poll_id, user_id) не допускал мультивыбор.
        # Пересоздаём таблицу с PK (poll_id, user_id, option_idx), сохраняя голоса.
        pk_cols = [r[1] for r in conn.execute("PRAGMA table_info(poll_votes)").fetchall()
                   if r[5] > 0]
        if "option_idx" not in pk_cols:
            conn.executescript(
                "ALTER TABLE poll_votes RENAME TO poll_votes_old;\n"
                "CREATE TABLE poll_votes (\n"
                "    poll_id INTEGER NOT NULL REFERENCES polls(id) ON DELETE CASCADE,\n"
                "    user_id INTEGER NOT NULL,\n"
                "    option_idx INTEGER NOT NULL,\n"
                "    user_name TEXT NOT NULL DEFAULT '',\n"
                "    PRIMARY KEY (poll_id, user_id, option_idx)\n"
                ");\n"
                "INSERT INTO poll_votes (poll_id, user_id, option_idx, user_name)\n"
                "    SELECT poll_id, user_id, option_idx, user_name FROM poll_votes_old;\n"
                "DROP TABLE poll_votes_old;\n"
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


def import_books(books, path=None):
    """Импортирует книги (список словарей, как отдаёт _parse_books).

    Сопоставление по автору+названию (нормализованно): существующая книга
    обновляется только теми полями, которые реально были в файле (пустые
    ячейки не затирают уже сохранённые значения); новой — добавляется.
    Возвращает {"added", "updated", "skipped", "errors"}.
    """
    stats = {"added": 0, "updated": 0, "skipped": 0, "errors": 0}
    conn = _connect(path)
    try:
        conn.execute("BEGIN IMMEDIATE")
        existing = {}
        for r in conn.execute("SELECT * FROM books ORDER BY id").fetchall():
            existing[(_norm(r["author"]), _norm(r["title"]))] = _row_to_book(r)
        now = _now()
        for book in books:
            title = str(book.get("title", "") or "").strip()
            author = str(book.get("author", "") or "").strip()
            if not title:
                stats["skipped"] += 1
                continue
            cols = book.get("_cols") or set(COLUMNS)
            key = (_norm(author), _norm(title))
            row = existing.get(key)
            try:
                if row is None:
                    data = {c: (0 if c in _BOOL_FIELDS or c == "pages" else "") for c in COLUMNS}
                    data.update({k: v for k, v in _clean_fields(book).items() if k in cols})
                    data["author"], data["title"] = author, title
                    cur = conn.execute(
                        "INSERT INTO books (author, title, country, genre, pages, read, reviewed, "
                        "description, link, suggested_by, created_at, updated_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        tuple(data[c] for c in COLUMNS) + (now, now),
                    )
                    new_row = dict(data, id=cur.lastrowid)
                    new_row["read"] = bool(data["read"])
                    new_row["reviewed"] = bool(data["reviewed"])
                    existing[key] = _row_to_book(new_row)
                    stats["added"] += 1
                else:
                    all_fields = {k: v for k, v in _clean_fields(book).items()
                                  if k in cols and k not in ("author", "title")}
                    # Пустые ячейки в файле не считаем намеренным сбросом: обновляем
                    # только заполненные поля (иначе импорт старого экспорта затирал бы
                    # уже проставленные жанр/описание/страницы).
                    fields = {k: v for k, v in all_fields.items() if v not in ("", 0, False)}
                    changed = {}
                    for k, v in fields.items():
                        cur = row.get(k)
                        cur_norm = bool(cur) if k in _BOOL_FIELDS else (cur if cur is not None else "")
                        if cur_norm != v:
                            changed[k] = v
                    if not changed:
                        stats["skipped"] += 1
                        continue
                    sets = ", ".join(f"{k} = ?" for k in changed)
                    conn.execute(f"UPDATE books SET {sets}, updated_at = ? WHERE id = ?",
                                 list(changed.values()) + [now, row["id"]])
                    row.update({k: (bool(v) if k in _BOOL_FIELDS else v)
                                for k, v in changed.items()})
                    stats["updated"] += 1
            except Exception:
                stats["errors"] += 1
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return stats


def add_suggestion(author, title, suggested_by="", path=None):
    """Добавляет книгу-предложение (reviewed=False). Возвращает id или None."""
    return add_book(author, title, path=path, suggested_by=suggested_by)


def delete_book(book_id, path=None):
    """Удаляет книгу (только администратор вызывает из хендлера). True — удалена."""
    if not isinstance(book_id, int) or isinstance(book_id, bool):
        return False
    conn = _connect(path)
    try:
        cur = conn.execute("DELETE FROM books WHERE id = ?", (book_id,))
        conn.commit()
        return cur.rowcount > 0
    finally:
        conn.close()


def find_duplicates(path=None):
    """Группы книг, считающихся одним произведением (совпадает norm(author)+norm(title)).

    Возвращает список списков словарей-книг: [[book, book, ...], ...].
    Нужно для ручного удаления дубля из базы: старые записи могли появиться
    до ужесточения нормализации.
    """
    conn = _connect(path)
    try:
        rows = conn.execute("SELECT * FROM books ORDER BY id").fetchall()
    finally:
        conn.close()
    groups = {}
    for r in rows:
        key = (_norm(r["author"]), _norm(r["title"]))
        if not key[1]:
            continue
        groups.setdefault(key, []).append(_row_to_book(r))
    return [g for g in groups.values() if len(g) > 1]


def save_poll_snapshot(owner_id, snapshot, path=None):
    """Сохраняет снимок голосов для переноса в новый опрос (в таблице settings).

    owner_id — id админа, который сохранил снимок: переносить его может только он.
    snapshot — словарь из voting.export_votes(); хранится как JSON.
    """
    import json
    conn = _connect(path)
    try:
        conn.execute(
            "INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)",
            (_SNAPSHOT_KEY, json.dumps({"owner_id": owner_id, "snapshot": snapshot},
                                       ensure_ascii=False)),
        )
        conn.commit()
    finally:
        conn.close()


def load_poll_snapshot(path=None):
    """Последний сохранённый снимок голосов: {"owner_id": int, "snapshot": {...}} или None."""
    import json
    conn = _connect(path)
    try:
        row = conn.execute(
            "SELECT value FROM settings WHERE key = ?", (_SNAPSHOT_KEY,)
        ).fetchone()
    finally:
        conn.close()
    if row is None or not row["value"]:
        return None
    try:
        data = json.loads(row["value"])
    except (TypeError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("snapshot"), dict):
        return None
    return data


def clear_poll_snapshot(path=None):
    """Забывает сохранённый снимок голосов."""
    conn = _connect(path)
    try:
        conn.execute("DELETE FROM settings WHERE key = ?", (_SNAPSHOT_KEY,))
        conn.commit()
    finally:
        conn.close()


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
