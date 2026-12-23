# -*- coding: utf-8 -*-
"""SQLite-хранилище: стабильные id, миграция из xlsx, экспорт обратно."""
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
