# -*- coding: utf-8 -*-
"""Поиск ссылки: Яндекс Книги и Флибуста (парсинг, сопоставление, сессия)."""
import unittest
from unittest.mock import patch

import tests._env  # noqa: F401
import book_links


class BookLinksTests(unittest.TestCase):
    def test_title_match_and_brackets(self):
        bl = book_links
        self.assertTrue(bl._title_matches("Дюна [litres]", "Дюна"))
        self.assertTrue(bl._title_matches("Мастер и Маргарита", "мастер и маргарита"))
        self.assertFalse(bl._title_matches("Дюна: Пол", "Дюна"))
        self.assertFalse(bl._title_matches("Долгая дорога в дюнах", "Дюна"))
        self.assertTrue(bl._title_matches("Понедельник начинается в субботу [иллюстрации]", "Понедельник начинается в субботу"))

    def test_author_match(self):
        bl = book_links
        self.assertTrue(bl._author_matches("Фрэнк Херберт", "Фрэнк Герберт"))  # варианты транслитерации
        self.assertFalse(bl._author_matches("Брайан Герберт", "Фрэнк Герберт"))  # Фрэнк ≠ Брайан
        self.assertFalse(bl._author_matches("Стивен Кинг", "Фрэнк Герберт"))
        self.assertTrue(bl._author_matches("Фрэнк Герберт", "Фрэнк Герберт"))
        self.assertTrue(bl._author_matches("Михаил Афанасьевич Булгаков", "Булгаков"))
        self.assertTrue(bl._author_matches("Аркадий Стругацкий, Борис Стругацкий", "стругацкие"))
        self.assertTrue(bl._author_matches("Кто угодно", ""))

    def test_parse_flibusta_search(self):
        html = """<html><body><li><a href=/b/352448>Демон в дюнах</a> - <a href=/a/1>Крис Грабенштайн</a>
        <li><a href=/b/193863><b>Дюна</b></a> - <a href=/a/4717>Фрэнк Херберт</a>
        <li><a href=/s/666>Дюна</a></li></body></html>"""
        books = book_links.parse_flibusta_search(html)
        self.assertEqual(len(books), 2)
        self.assertEqual(books[1], {"id": "193863", "name": "Дюна", "authors": ["Фрэнк Херберт"]})

    def test_parse_yandex_search(self):
        import json
        payload = {"rehydrate": {}, "events": [{"type": "next", "value": {"data": {"search": {"page": [
            {"book": {"initUuid": "MWxAop5b", "name": "Мастер и Маргарита",
                      "authors": [{"name": "Михаил Булгаков"}]}},
            {"book": {"initUuid": "TKUkSwtS", "name": "Мастер и Маргарита",
                      "authors": [{"name": "Михаил Булгаков"}]}},
            {"__typename": "Person"},
        ]}}}}]}
        html = ('<script>(window[Symbol.for("ApolloSSRDataTransport")] ??= []).push('
                + json.dumps(payload, ensure_ascii=False) + ');</script>')
        books = book_links.parse_yandex_search(html)
        self.assertEqual([b["uuid"] for b in books], ["MWxAop5b", "TKUkSwtS"])
        self.assertEqual(books[0]["authors"], ["Михаил Булгаков"])

    def test_get_uses_shared_session_and_timeout(self):
        sess = book_links._get_session()
        self.assertIs(book_links._get_session(), sess)  # один экземпляр на процесс
        self.assertIn("User-Agent", sess.headers)
        self.assertEqual(book_links.TIMEOUT, 10)

    def test_find_link_prefers_yandex_then_flibusta(self):
        with patch.object(book_links, "search_yandex_books", return_value="https://books.yandex.ru/books/x"):
            self.assertEqual(book_links.find_link("A", "B"), ("https://books.yandex.ru/books/x", "Яндекс Книги"))
        with patch.object(book_links, "search_yandex_books", return_value=None), \
                patch.object(book_links, "search_flibusta", return_value="https://flibusta.club/b/1"):
            self.assertEqual(book_links.find_link("A", "B"), ("https://flibusta.club/b/1", "Флибуста"))
        with patch.object(book_links, "search_yandex_books", side_effect=RuntimeError("net")), \
                patch.object(book_links, "search_flibusta", return_value=None):
            self.assertEqual(book_links.find_link("A", "B"), (None, None))
