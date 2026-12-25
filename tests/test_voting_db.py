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

    def test_export_and_import_votes_roundtrip(self):
        """Снимок голосов активного опроса и перенос в новый опрос."""
        b1 = storage.add_suggestion("A", "Первая")
        b2 = storage.add_suggestion("B", "Вторая")
        b3 = storage.add_suggestion("C", "Третья")
        voting.start_poll("book", -100, 30, "p1", "Книга?", [
            {"text": "A — Первая", "book_id": b1, "author": "A", "title": "Первая"},
            {"text": "B — Вторая", "book_id": b2, "author": "B", "title": "Вторая"},
            {"text": "C — Третья", "book_id": b3, "author": "C", "title": "Третья"},
        ])
        voting.record_vote("p1", 5, [0, 2], "Аня")
        voting.record_vote("p1", 6, [1], "Боря")
        snap = voting.export_votes()
        self.assertEqual(snap["kind"], "book")
        self.assertEqual(snap["question"], "Книга?")
        self.assertEqual(len(snap["options"]), 3)
        self.assertEqual(snap["options"][0]["book_id"], b1)
        self.assertEqual(snap["votes"], [
            {"user_id": 5, "user_name": "Аня", "option_ids": [0, 2]},
            {"user_id": 6, "user_name": "Боря", "option_ids": [1]},
        ])
        # перенос: новый опрос, старые индексы 0,1,2 -> новые 2,0,1
        voting.finish_poll([1, 1, 1])
        voting.start_poll("book", -100, 31, "p2", "Книга?", [
            {"text": "B — Вторая", "book_id": b2, "author": "B", "title": "Вторая"},
            {"text": "C — Третья", "book_id": b3, "author": "C", "title": "Третья"},
            {"text": "A — Первая", "book_id": b1, "author": "A", "title": "Первая"},
        ])
        mapped = voting.remap_votes(snap, {0: 2, 1: 0, 2: 1})
        self.assertEqual(mapped, [
            {"user_id": 5, "user_name": "Аня", "option_ids": [2, 1]},
            {"user_id": 6, "user_name": "Боря", "option_ids": [0]},
        ])
        self.assertEqual(voting.import_votes(mapped), (3, 2))
        counts, voters = voting.count_votes(voting.get_active())
        self.assertEqual(counts, [1, 1, 1])
        self.assertEqual(voters, [["Боря"], ["Аня"], ["Аня"]])
        # голос за вариант, которого нет в новом опросе, отбрасывается
        self.assertEqual(voting.remap_votes(snap, {0: None, 1: 0}), [
            {"user_id": 6, "user_name": "Боря", "option_ids": [0]},
        ])
        # невалидные индексы при импорте игнорируются
        self.assertEqual(voting.import_votes([{"user_id": 7, "option_ids": [0, 99]}]), (1, 1))
        counts, _ = voting.count_votes(voting.get_active())
        self.assertEqual(counts, [1, 0, 0])

    def test_export_last_finished_uses_counters_when_votes_dropped(self):
        """Если при завершении имена не сошлись со счётчиками — переносим обезличенные."""
        voting.start_poll("genre", -100, 40, "pg", "Жанр?", [
            {"text": "Фантастика", "genre": "Фантастика"},
            {"text": "Детектив", "genre": "Детектив"},
        ])
        voting.record_vote("pg", 5, [0], "Аня")
        # счётчики из StopPoll не сходятся — имена удаляются
        voting.finish_poll([2, 1])
        snap = voting.export_last_finished("genre")
        self.assertEqual(snap["kind"], "genre")
        self.assertEqual(snap["votes"], [
            {"user_id": -1, "user_name": "", "option_ids": [0]},
            {"user_id": -2, "user_name": "", "option_ids": [0]},
            {"user_id": -1001, "user_name": "", "option_ids": [1]},
        ])
        self.assertEqual(snap["options"][0]["genre"], "Фантастика")
        # если голоса сохранились — берём их как есть
        voting.start_poll("genre", -100, 41, "pg2", "Жанр?", [
            {"text": "Фантастика", "genre": "Фантастика"},
            {"text": "Детектив", "genre": "Детектив"},
        ])
        voting.record_vote("pg2", 5, [1], "Аня")
        voting.finish_poll([0, 1])
        snap2 = voting.export_last_finished()
        self.assertEqual(snap2["votes"], [
            {"user_id": 5, "user_name": "Аня", "option_ids": [1]},
        ])
        self.assertIsNone(voting.export_votes())  # активного опроса нет
        self.assertIsNone(voting.import_votes([{"user_id": 5, "option_ids": [0]}]))

    def test_poll_snapshot_storage(self):
        self.assertIsNone(storage.load_poll_snapshot())
        snap = {"kind": "book", "question": "Q", "options": [{"text": "X"}],
                "votes": [{"user_id": 5, "user_name": "Аня", "option_ids": [0]}]}
        storage.save_poll_snapshot(1, snap)
        saved = storage.load_poll_snapshot()
        self.assertEqual(saved["owner_id"], 1)
        self.assertEqual(saved["snapshot"], snap)
        storage.clear_poll_snapshot()
        self.assertIsNone(storage.load_poll_snapshot())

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
