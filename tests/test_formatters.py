# -*- coding: utf-8 -*-
"""Чистые форматтеры: карточка книги, итоги голосований, пагинация."""
import unittest

import tests._env  # noqa: F401


class FormattersTests(unittest.TestCase):
    """Чистые форматтеры (вынесены из bot2.py в formatters.py)."""

    def test_page_slice_clamps(self):
        import formatters
        items = list(range(20))
        chunk, page, pages = formatters.page_slice(items, 0, 8)
        self.assertEqual((page, pages, chunk), (0, 3, list(range(8))))
        chunk, page, pages = formatters.page_slice(items, 5, 8)
        self.assertEqual((page, pages, chunk), (2, 3, list(range(16, 20))))

    def test_long_description_is_clipped_in_card(self):
        import formatters
        card = formatters.format_book_card({"title": "T", "description": "x" * 5000})
        self.assertLess(len(card), formatters.MESSAGE_LIMIT)
        self.assertIn("…", card)

    def test_plural_votes(self):
        import formatters
        self.assertEqual(formatters.plural_votes(1), "голос")
        self.assertEqual(formatters.plural_votes(2), "голоса")
        self.assertEqual(formatters.plural_votes(5), "голосов")
        self.assertEqual(formatters.plural_votes(11), "голосов")
        self.assertEqual(formatters.plural_votes(21), "голос")
        self.assertEqual(formatters.plural_votes(22), "голоса")

    def test_book_card_has_all_fields(self):
        import formatters
        card = formatters.format_book_card({
            "author": "А", "title": "Т", "country": "зарубежная", "genre": "Фантастика",
            "pages": 320, "description": "Описание", "link": "https://x", "suggested_by": "Аня",
        })
        for part in ("А", "Т", "зарубежная", "Фантастика", "320", "Описание", "https://x", "Аня"):
            self.assertIn(part, card)

    def test_book_button_text_truncates(self):
        import formatters
        row = {"author": "Очень длинный автор " * 4, "title": "Название"}
        self.assertTrue(len(formatters.book_button_text(row)) <= 60)
        self.assertTrue(formatters.book_button_text(row).endswith("…"))

    def test_results_format_winner_and_tie(self):
        import formatters
        result = {
            "type": "genre", "question": "Q",
            "options": [{"text": "А", "genre": "А"}, {"text": "Б", "genre": "Б"}],
            "counts": [2, 1], "voters": [["Иван"], []], "winner": 0,
        }
        # краткие итоги — только победитель и число голосов (без имён и раскладки)
        text = formatters.format_results(result)
        self.assertIn("Победил жанр: А — 2 голоса", text)
        self.assertNotIn("Иван", text)
        self.assertNotIn("Б — 1", text)
        # подробный вид (Просмотр результатов) — с раскладкой и именами
        details = formatters.format_results(result, details=True)
        self.assertIn("Победил жанр: А", details)
        self.assertIn("Иван", details)
        self.assertIn("Б — 1 голос", details)
        tie = dict(result, counts=[1, 1], winner=None)
        self.assertIn("Ничья", formatters.format_results(tie))
        book = {
            "type": "book", "question": "Q",
            "options": [{"text": "A — Книга", "author": "A", "title": "Книга"},
                        {"text": "B — Другая", "author": "B", "title": "Другая"}],
            "counts": [1, 3], "voters": [[], []], "winner": 1,
        }
        self.assertIn("🏆 Книга месяца: B — Другая — 3 голоса",
                      formatters.format_results(book))
