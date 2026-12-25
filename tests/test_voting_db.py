# -*- coding: utf-8 -*-
"""Голосования в SQLite: история, победители, имена голосовавших."""
import os
import tempfile
import unittest

from tests.helpers import storage  # noqa: F401
import voting


class VotingDbTests(unittest.TestCase):
    """Голосования в SQLite: история, победители, имена голосовавших."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="bookzone_voting_")
        self._old_db = storage.DB_FILE
        self._old_xlsx = storage.BOOKS_FILE
        storage.DB_FILE = os.path.join(self.tmp, "bookzone.db")
        storage.BOOKS_FILE = os.path.join(self.tmp, "books.xlsx")
        storage._initialized.discard(storage.DB_FILE)
        storage.clear_all()

    def tearDown(self):
        storage.DB_FILE = self._old_db
        storage.BOOKS_FILE = self._old_xlsx

    def test_results_history_and_winners(self):
        b1 = storage.add_suggestion("A", "Первая")
        b2 = storage.add_suggestion("B", "Вторая")
        # первое голосование по жанру выигрывает «Детектив», второе — «Фантастика»
        voting.start_poll("genre", -100, 10, "p1", "Жанр?",
                               [{"text": "Детектив", "genre": "Детектив"},
                                {"text": "Фантастика", "genre": "Фантастика"}])
        voting.record_vote("p1", 5, [0], "Аня")
        self.assertTrue(voting.record_vote("p1", 6, [1], "Боря"))
        # переголосование заменяет прошлый голос
        self.assertTrue(voting.record_vote("p1", 5, [1], "Аня"))
        self.assertEqual(voting.count_votes(voting.get_active()), ([0, 2], [[], ["Боря", "Аня"]]))
        r1 = voting.finish_poll([0, 2])
        self.assertEqual(r1["winner"], 1)
        self.assertEqual(r1["voters"], [[], ["Боря", "Аня"]])
        self.assertEqual(voting.get_chosen_genre(), "Фантастика")
        # голос по чужому poll_id / несуществующему варианту игнорируется
        self.assertFalse(voting.record_vote("p1", 5, [1], "Аня"))
        self.assertIsNone(voting.get_active())

        voting.start_poll("genre", -100, 11, "p2", "Жанр?",
                               [{"text": "Детектив", "genre": "Детектив"},
                                {"text": "Фантастика", "genre": "Фантастика"}])
        self.assertFalse(voting.record_vote("p2", 5, [7], "Аня"))
        voting.finish_poll([3, 0])
        self.assertEqual(voting.get_chosen_genre(), "Детектив")
        self.assertEqual(voting.get_result("genre")["question"], "Жанр?")
        self.assertEqual(voting.get_result("genre")["counts"], [3, 0])
        self.assertEqual(voting.get_result("genre")["voters"], [[], []])  # голоса не сходились
        self.assertIsNone(voting.get_result("book"))
        self.assertIsNone(voting.get_book_of_month())

        # книга месяца: голосование по книге, победитель ссылается на books.id
        voting.start_poll("book", -100, 12, "p3", "Книга?", [
            {"text": "A — Первая", "book_id": b1, "author": "A", "title": "Первая"},
            {"text": "B — Вторая", "book_id": b2, "author": "B", "title": "Вторая"},
        ])
        voting.finish_poll([0, 1])
        self.assertEqual(voting.get_book_of_month(), {"author": "B", "title": "Вторая", "book_id": b2})
        self.assertEqual(voting.get_chosen_genre(), "Детектив")  # жанр не затёрт

        # ничья не меняет победителей: жанр остаётся прежним
        voting.start_poll("genre", -100, 13, "p4", "Жанр?",
                               [{"text": "Детектив", "genre": "Детектив"},
                                {"text": "Фантастика", "genre": "Фантастика"}])
        r4 = voting.finish_poll([1, 1])
        self.assertIsNone(r4["winner"])
        self.assertEqual(voting.get_chosen_genre(), "Детектив")

        # отмена активного голосования не попадает в историю
        voting.start_poll("book", -100, 14, "p5", "Книга?", [{"text": "X"}])
        voting.clear_active()
        self.assertIsNone(voting.get_active())
        self.assertEqual(voting.get_book_of_month()["book_id"], b2)

        # cancel_active: статус cancelled, не влияет на историю, возвращает опрос
        voting.start_poll("genre", -100, 15, "p6", "Жанр?",
                          [{"text": "Ужасы", "genre": "Ужасы"}, {"text": "Поэзия", "genre": "Поэзия"}])
        cancelled = voting.cancel_active()
        self.assertEqual(cancelled["question"], "Жанр?")
        self.assertIsNone(voting.get_active())
        self.assertIsNone(voting.cancel_active())
        self.assertEqual(voting.get_chosen_genre(), "Детектив")
        self.assertEqual(voting.get_result("genre")["question"], "Жанр?")  # последний завершённый
        self.assertEqual(voting.get_result("genre")["counts"], [1, 1])
        self.assertEqual(voting.get_book_of_month()["book_id"], b2)

    def test_foreign_key_sets_book_id_null_when_book_deleted(self):
        b = storage.add_suggestion("A", "Книга")
        voting.start_poll("book", -100, 1, "p1", "Книга?", [
            {"text": "A — Книга", "book_id": b, "author": "A", "title": "Книга"},
            {"text": "Другая"},
        ])
        voting.finish_poll([1, 0])
        conn = storage._connect()
        try:
            conn.execute("DELETE FROM books WHERE id = ?", (b,))
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(voting.get_book_of_month(), {"author": "A", "title": "Книга", "book_id": None})

    def test_delete_book_removes_it_and_clears_poll_reference(self):
        b = storage.add_suggestion("A", "Книга")
        voting.start_poll("book", -100, 1, "p1", "Книга?", [
            {"text": "A — Книга", "book_id": b, "author": "A", "title": "Книга"},
            {"text": "Другая"},
        ])
        voting.finish_poll([1, 0])
        self.assertTrue(storage.delete_book(b))
        self.assertFalse(storage.delete_book(b))
        self.assertIsNone(storage.get_book(b))
        self.assertEqual(voting.get_book_of_month()["book_id"], None)

    def test_multiple_votes_per_user(self):
        """Мультивыбор: один участник может выбрать несколько вариантов."""
        voting.start_poll("genre", -100, 20, "pm", "Жанр?",
                          [{"text": "Детектив", "genre": "Детектив"},
                           {"text": "Фантастика", "genre": "Фантастика"},
                           {"text": "Ужасы", "genre": "Ужасы"}])
        self.assertTrue(voting.record_vote("pm", 5, [0, 2], "Аня"))
        counts, voters = voting.count_votes(voting.get_active())
        self.assertEqual(counts, [1, 0, 1])
        self.assertEqual(voters, [["Аня"], [], ["Аня"]])
        # замена голоса целиком: остаётся только вариант 1
        self.assertTrue(voting.record_vote("pm", 5, [1], "Аня"))
        counts, _ = voting.count_votes(voting.get_active())
        self.assertEqual(counts, [0, 1, 0])
        # дубли в option_ids не задваивают голос
        self.assertTrue(voting.record_vote("pm", 6, [0, 0], "Боря"))
        counts, _ = voting.count_votes(voting.get_active())
        self.assertEqual(counts, [1, 1, 0])
        # невалидный индекс отклоняет весь голос
        self.assertFalse(voting.record_vote("pm", 7, [0, 99], "Вася"))
        counts, _ = voting.count_votes(voting.get_active())
        self.assertEqual(counts, [1, 1, 0])
