# -*- coding: utf-8 -*-
"""GigaChat: разбор ответа и повтор запроса после 401."""
import os
import unittest
from unittest.mock import patch

import tests._env  # noqa: F401  (тестовое окружение до импорта модулей бота)  # noqa: F401
import gigachat_meta


class GigaChatParseTests(unittest.TestCase):
    def ok(self, data):
        import json
        return {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(data, ensure_ascii=False)}}]}

    def full(self, **kw):
        d = {"found": True, "country": "зарубежная", "author_full": "Фрэнк Герберт",
             "title_full": "Дюна", "genre": "Фантастика", "pages": 608,
             "description": "Описание", "reason": "по сюжету"}
        d.update(kw)
        return d

    def test_parse_ok(self):
        r = gigachat_meta.parse_response(self.ok(self.full(genre=" Фантастика ", description=" Описание ")))
        self.assertEqual(r, self.full(genre="Фантастика", description="Описание"))

    def test_parse_truncated(self):
        resp = self.ok(self.full())
        resp["choices"][0]["finish_reason"] = "length"
        with self.assertRaises(gigachat_meta.GigaChatError):
            gigachat_meta.parse_response(resp)

    def test_parse_bad_contract(self):
        for bad in (self.full(found="true"),
                    self.full(pages="0"),
                    {k: v for k, v in self.full().items() if k != "country"},
                    self.full(country=None)):
            with self.assertRaises(gigachat_meta.GigaChatError):
                gigachat_meta.parse_response(self.ok(bad))

    def test_negative_pages_clamped(self):
        r = gigachat_meta.parse_response(self.ok(self.full(pages=-5)))
        self.assertEqual(r["pages"], 0)

    def test_settings_missing_raises_gigachat_error(self):
        with patch.dict(os.environ, {"GIGACHAT_MODEL": ""}):
            with self.assertRaises(gigachat_meta.GigaChatError):
                gigachat_meta.lookup_book("A", "B")


class GigaChatTokenRetryTests(unittest.TestCase):
    """401 от GigaChat: токен сбрасывается и запрос повторяется один раз."""

    def _resp(self, status, data=None):
        class R:
            status_code = status
            def json(self):
                return data or {}
        return R()

    def test_401_retries_once_with_new_token(self):
        ok = {"choices": [{"finish_reason": "stop", "message": {"content":
              '{"found": false, "country": "", "author_full": "", "title_full": "", '
              '"genre": "", "pages": 0, "description": "", "reason": "no"}'}}]}
        tokens = iter(["old-token", "new-token"])
        gigachat_meta._token_cache.clear()
        with patch.object(gigachat_meta, "_get_token", side_effect=lambda *a: next(tokens)):
            with patch.object(gigachat_meta.requests, "post",
                              side_effect=[self._resp(401), self._resp(200, ok)]) as post:
                res = gigachat_meta.lookup_book("A", "B")
        self.assertEqual(post.call_count, 2)
        self.assertFalse(res["found"])
        self.assertEqual(gigachat_meta._token_cache, {})
