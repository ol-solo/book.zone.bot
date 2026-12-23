# -*- coding: utf-8 -*-
"""Тестовое окружение: тестовые значения переменных окружения и временная папка.

Модуль подставляется ДО импорта bot2 и модулей бота (они читают .env при импорте
и работают с относительными путями данных), поэтому импортируется первым в каждом
тестовом файле:

    import tests._env  # noqa: F401
"""
import os
import tempfile

TOKEN = "123456:TEST_TOKEN_FOR_OFFLINE_TESTS"

_TMP = tempfile.mkdtemp(prefix="bookzone_test_")
os.environ["BOT_TOKEN"] = TOKEN
os.environ["GROUP_CHAT_ID"] = "-100999"
os.environ["GROUP_THREAD_ID"] = ""
os.environ["GIGACHAT_CREDENTIALS"] = "dGVzdDp0ZXN0"
os.environ["GIGACHAT_SCOPE"] = "GIGACHAT_API_PERS"
os.environ["GIGACHAT_BASE_URL"] = "https://api.giga.chat/v1"
os.environ["GIGACHAT_MODEL"] = "GigaChat-2-Max"

PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.environ["GIGACHAT_CA_FILE"] = os.path.join(PROJECT_DIR, "certs", "russian_trusted_root_ca_pem.crt")
# Тесты работают в отдельной временной папке, чтобы не трогать настоящий books.xlsx:
# storage и bot2 обращаются к относительному пути "books.xlsx".
os.chdir(_TMP)
