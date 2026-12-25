# -*- coding: utf-8 -*-
"""SQLite-хранилище: стабильные id, миграция из xlsx, экспорт обратно."""
import io
import os
import tempfile
import unittest

from tests.helpers import storage  # noqa: F401


class StorageTests(unittest.TestCase):
    """SQLite-хранилище: стабильные id, миграция из xlsx и экспорт обратно."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bookzone_storage_")
        self._old_db = storage.DB_FILE
        self._old_xlsx = storage.BOOKS_FILE
        storage.DB_FILE = os.path.join(self.tmp, "bookzone.db")
        storage.BOOKS_FILE = os.path.join(self.tmp, "books.xlsx")
        storage._initialized.discard(storage.DB_FILE)

    def tearDown(self):
        storage.DB_FILE = self._old_db
        storage.BOOKS_FILE = self._old_xlsx

    # --- Импорт библиотеки из xlsx / csv ---
    @staticmethod
    def _xlsx_bytes(rows, header=None, sheet=None):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        if sheet:
            ws.title = sheet
        ws.append(list(header or storage.COLUMNS))
        for row in rows:
            ws.append(row)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def test_import_xlsx_adds_and_updates(self):
        data = self._xlsx_bytes([
            ["Герберт", "Дюна", "зарубежная", "Фантастика", 500, "да", "да",
             "Описание", "https://example.com/duna", "Аня"],
            ["Булгаков", "Мастер и Маргарита", "отечественная", "Классика", 400, "", "",
             "", "", ""],
        ])
        stats = storage.import_books_bytes(data, "books.xlsx")
        self.assertEqual(stats, {"added": 2, "updated": 0, "skipped": 0, "errors": 0})
        books = storage.list_books()
        self.assertEqual([b["title"] for b in books], ["Дюна", "Мастер и Маргарита"])
        self.assertEqual(books[0]["pages"], 500)
        self.assertTrue(books[0]["read"])
        self.assertTrue(books[0]["reviewed"])
        self.assertEqual(books[0]["link"], "https://example.com/duna")
        self.assertEqual(books[0]["suggested_by"], "Аня")
        self.assertFalse(books[1]["read"])

        # повторный импорт того же файла ничего не меняет
        stats = storage.import_books_bytes(data, "books.xlsx")
        self.assertEqual(stats, {"added": 0, "updated": 0, "skipped": 2, "errors": 0})

        # меняем жанр у «Дюны» и добавляем новую книгу
        data2 = self._xlsx_bytes([
            ["Герберт", "Дюна", "зарубежная", "Детектив", 500, True, True,
             "Описание", "https://example.com/duna", "Аня"],
            ["Стругацкие", "Понедельник начинается в субботу", "отечественная", "Фантастика",
             300, "", "", "", "", ""],
        ])
        stats = storage.import_books_bytes(data2, "books.xlsx")
        self.assertEqual(stats, {"added": 1, "updated": 1, "skipped": 0, "errors": 0})
        self.assertEqual(storage.get_book(1)["genre"], "Детектив")

        # синоним при импорте приводится к канону
        data3 = self._xlsx_bytes([
            ["Герберт", "Дюна", "зарубежная", "Космоопера", 500, True, True,
             "Описание", "https://example.com/duna", "Аня"],
        ])
        stats = storage.import_books_bytes(data3, "books.xlsx")
        self.assertEqual(storage.get_book(1)["genre"], "Фантастика")  # «Космоопера» → канон
        self.assertEqual(len(storage.list_books()), 3)

    def test_ids_are_stable_after_changes(self):
        first = storage.add_suggestion("A", "First", suggested_by="Аня")
        second = storage.add_suggestion("B", "Second")
        self.assertNotEqual(first, second)
        storage.update_book(second, reviewed=True, genre="Детектив")
        self.assertEqual(storage.get_book(first)["title"], "First")
        self.assertEqual(storage.get_book(second)["genre"], "Детектив")
        # меняем первую книгу — id не меняется, вторая не теряется
        storage.update_book(first, author="A2", reviewed=True)
        self.assertEqual([b["id"] for b in storage.list_books()], [first, second])
        self.assertEqual(storage.get_book(first)["author"], "A2")
        self.assertEqual(storage.get_book(first)["suggested_by"], "Аня")

    def test_duplicate_is_rejected(self):
        self.assertIsNotNone(storage.add_suggestion("Фрэнк Герберт", "Дюна"))
        self.assertIsNone(storage.add_suggestion("фрэнк  герберт", "ДЮНА"))
        self.assertEqual(len(storage.list_books()), 1)

    def test_duplicate_ignores_punctuation_and_yo(self):
        """«Древний: Катастрофа» и «Древний. Катастрофа»; Тармашёв/Тармашев — один дубль."""
        self.assertIsNotNone(storage.add_suggestion("Сергей Тармашёв", "Древний: Катастрофа"))
        self.assertIsNone(storage.add_suggestion("Сергей Тармашев", "Древний. Катастрофа"))
        self.assertEqual(len(storage.list_books()), 1)

    def test_migration_from_xlsx_once(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.title = storage.SHEET
        ws.append(storage.COLUMNS)
        for row in [
            {"author": "Булгаков", "title": "Мастер и Маргарита", "country": "отечественная",
             "genre": "Классика", "pages": "400", "read": "нет", "reviewed": "да",
             "description": "Описание", "link": "", "suggested_by": ""},
            {"author": "Стругацкие", "title": "Понедельник начинается в субботу", "country": "отечественная",
             "genre": "Фантастика", "pages": "не число", "read": "да", "reviewed": "TRUE",
             "description": "", "link": "https://flibusta.club/b/1", "suggested_by": "Оля"},
            {"author": "Пустое название", "title": "", "country": "", "genre": "", "pages": "0",
             "read": "false", "reviewed": "false", "description": "", "link": "",
             "suggested_by": ""},
        ]:
            ws.append([row[c] for c in storage.COLUMNS])
        wb.save(storage.BOOKS_FILE)

        books = storage.list_books()
        self.assertEqual(len(books), 2)  # строка без названия пропущена
        self.assertEqual(books[0]["author"], "Булгаков")
        self.assertEqual(books[0]["pages"], 400)
        self.assertFalse(books[0]["read"])
        self.assertTrue(books[0]["reviewed"])
        self.assertEqual(books[1]["pages"], 0)  # «не число» → 0, чтение не падает
        self.assertTrue(books[1]["read"])
        self.assertEqual(books[1]["suggested_by"], "Оля")

        # повторная инициализация не дублирует книги
        storage.update_book(books[0]["id"], read=True)
        self.assertEqual(len(storage.list_books()), 2)
        self.assertEqual(len(storage.list_books(read=True)), 2)

    def test_export_xlsx_roundtrip(self):
        storage.add_suggestion("Фрэнк Герберт", "Дюна", suggested_by="Аня")
        book_id = storage.add_suggestion("Булгаков", "Мастер и Маргарита")
        storage.update_book(book_id, reviewed=True, genre="Классика", pages=512, read=True)
        path = storage.export_xlsx()
        self.assertTrue(os.path.isfile(path))
        from openpyxl import load_workbook
        ws = load_workbook(path, read_only=True)[storage.SHEET]
        rows = list(ws.iter_rows(values_only=True))
        self.assertEqual(list(rows[0]), storage.COLUMNS)
        self.assertEqual(len(rows), 3)
        header = list(rows[0])
        row0 = dict(zip(header, rows[1]))
        row1 = dict(zip(header, rows[2]))
        self.assertEqual(row0["title"], "Дюна")
        self.assertEqual(row0["suggested_by"], "Аня")
        self.assertEqual(str(row1["pages"]), "512")
        self.assertTrue(row1["reviewed"])

    def test_non_numeric_pages_do_not_break(self):
        book_id = storage.add_suggestion("A", "B")
        storage.update_book(book_id, pages="много")
        self.assertEqual(storage.get_book(book_id)["pages"], 0)
        storage.update_book(book_id, pages=-5)
        self.assertEqual(storage.get_book(book_id)["pages"], 0)

    def test_import_updates_only_filled_fields(self):
        """Пустые ячейки не затирают уже сохранённые данные, но bool True/страницы обновляются."""
        book_id = storage.add_suggestion("Герберт", "Дюна")
        storage.update_book(book_id, reviewed=True, genre="Фантастика", pages=500,
                            description="Описание", link="https://old.example")
        # в файле только автор, название, страницы и флаг прочитано
        data = ("author,title,pages,read\n"
                "Герберт,Дюна,512,да\n").encode("utf-8")
        stats = storage.import_books_bytes(data, "update.csv")
        self.assertEqual(stats, {"added": 0, "updated": 1, "skipped": 0, "errors": 0})
        row = storage.get_book(book_id)
        self.assertEqual(row["pages"], 512)
        self.assertTrue(row["read"])
        self.assertEqual(row["genre"], "Фантастика")          # не затёрто пустой ячейкой
        self.assertEqual(row["description"], "Описание")
        self.assertEqual(row["link"], "https://old.example")
        self.assertTrue(row["reviewed"])
        # повтор — уже без изменений
        stats = storage.import_books_bytes(data, "update.csv")
        self.assertEqual(stats, {"added": 0, "updated": 0, "skipped": 1, "errors": 0})

    def test_import_csv_encodings_and_delimiters(self):
        # CP1251 + точка с запятой (типичный русский CSV из Excel)
        data = ("author;title;genre;pages;suggested_by\n"
                "Стругацкие;Понедельник;Фантастика;300;Оля\n").encode("cp1251")
        stats = storage.import_books_bytes(data, "imp.csv")
        self.assertEqual(stats["added"], 1)
        row = storage.list_books()[0]
        self.assertEqual(row["author"], "Стругацкие")
        self.assertEqual(row["genre"], "Фантастика")
        self.assertEqual(row["pages"], 300)
        self.assertEqual(row["suggested_by"], "Оля")
        # UTF-8 с BOM + запятая
        data = ("\ufeffauthor,title,genre\nБулгаков,Мастер и Маргарита,Классика\n").encode("utf-8")
        stats = storage.import_books_bytes(data, "bom.csv")
        self.assertEqual(stats["added"], 1)
        self.assertEqual(storage.list_books()[1]["title"], "Мастер и Маргарита")

    def test_import_matching_is_normalized_and_skips_rows_without_title(self):
        storage.add_suggestion("фрэнк  герберт", "дюна")
        data = ("author,title,genre\n"
                "Фрэнк Герберт,ДЮНА,Фантастика\n"
                "Кто-то,,Пропуск\n"
                "Новый,Автор,Детектив\n").encode("utf-8")
        stats = storage.import_books_bytes(data, "imp.csv")
        self.assertEqual(stats, {"added": 1, "updated": 1, "skipped": 1, "errors": 0})
        # дубль не создан: у старой книги обновился только жанр, новая добавлена
        self.assertEqual(storage.get_book(1)["title"], "дюна")
        self.assertEqual(storage.get_book(1)["genre"], "Фантастика")
        self.assertEqual(len(storage.list_books()), 2)

    def test_import_xlsx_without_books_sheet_and_with_unknown_columns(self):
        """Лист не «books» — берём первый; в заголовке могут быть лишние/русские колонки."""
        header = ["Автор", "author", "title", "pages", "стоимость"]
        data = self._xlsx_bytes(
            [["лишнее", "Герберт", "Дюна", "500", 100],
             ["лишнее", "Булгаков", "Мастер и Маргарита", "не число", 0]],
            header=header, sheet="Лист1",
        )
        stats = storage.import_books_bytes(data, "Книги.XLSX")
        self.assertEqual(stats["added"], 2)
        books = storage.list_books()
        self.assertEqual(books[0]["pages"], 500)
        self.assertEqual(books[1]["pages"], 0)
        self.assertNotIn("стоимость", books[0])

    def test_import_unsupported_format_raises(self):
        with self.assertRaises(ValueError):
            storage.import_books_bytes(b"", "books.txt")
        with self.assertRaises(ValueError):
            storage.import_books_bytes(b"", "books")
        # xlsx-расширение, но не Excel-файл: openpyxl падает — хендлер покажет ошибку
        import zipfile
        with self.assertRaises((ValueError, zipfile.BadZipFile)):
            storage.import_books_bytes(b"not an xlsx", "broken.xlsx")

    def test_guess_import_format(self):
        self.assertEqual(storage.guess_import_format("books.xlsx"), "xlsx")
        self.assertEqual(storage.guess_import_format("КНИГИ.CSV"), "csv")
        self.assertIsNone(storage.guess_import_format("books.xls"))
        self.assertIsNone(storage.guess_import_format(None))
        self.assertIsNone(storage.guess_import_format(""))

    def test_export_then_import_roundtrip_is_idempotent(self):
        """Файл из /export можно сразу же загрузить обратно — без изменений и дублей."""
        b1 = storage.add_suggestion("Фрэнк Герберт", "Дюна", suggested_by="Аня")
        storage.update_book(b1, reviewed=True, country="зарубежная", genre="Фантастика",
                            pages=500, read=True, description="Описание", link="https://x")
        b2 = storage.add_suggestion("Булгаков", "Мастер и Маргарита")
        with open(storage.export_xlsx(), "rb") as f:
            data = f.read()
        stats = storage.import_books_bytes(data, "books.xlsx")
        self.assertEqual(stats, {"added": 0, "updated": 0, "skipped": 2, "errors": 0})
        self.assertEqual([b["id"] for b in storage.list_books()], [b1, b2])
