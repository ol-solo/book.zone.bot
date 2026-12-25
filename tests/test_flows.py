# -*- coding: utf-8 -*-
"""Сценарии участников и админов: /start, библиотека, ревью, голосования, /export."""
import os
import unittest
from unittest.mock import patch

from tests.helpers import (  # noqa: F401  (порядок импорта важен: окружение)
    TOKEN, FakeSession, bot2, feed, make_callback,
    make_message, runtime, seed, set_book_of_month, set_chosen_genre,
    storage, texts_of,
)
import book_links
import gigachat_meta
import voting
from aiogram import Bot


class BotFlowTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        storage.clear_all()  # пустая временная база bookzone.db
        runtime.bot_admins = set()
        runtime._member_cache.clear()
        from bot_handlers import common as handlers_common
        handlers_common._not_member_notified.clear()
        FakeSession.sent = []
        FakeSession.poll_counts = None
        FakeSession.last_poll_options = None
        FakeSession.closed_threads = set()
        FakeSession.failed = []
        FakeSession.blocked_users = set()
        self.bot = Bot(token=TOKEN, session=FakeSession())
        runtime.bot = self.bot
        self.dp = bot2.dp
        bot2.dp.fsm.storage.storage.clear()  # свежий FSM на каждый тест
        await runtime.refresh_bot_admins()

    async def test_admins_loaded_from_group(self):
        self.assertEqual(runtime.bot_admins, {1, 2})

    async def test_start_user_and_admin(self):
        await feed(self.bot, self.dp, message=make_message(3, "/start"))
        texts = texts_of(FakeSession.sent)
        self.assertIn("📚 Добро пожаловать в книжный клуб!", texts)
        kb = [m.reply_markup for m in FakeSession.sent if getattr(m, "reply_markup", None)][0]
        buttons = [b.text for row in kb.keyboard for b in row]
        self.assertEqual(buttons, ["Библиотека"])
        self.assertEqual([[b.text for b in row] for row in kb.keyboard], [["Библиотека"]])

        FakeSession.sent = []
        await feed(self.bot, self.dp, message=make_message(1, "/start"))
        kb = [m.reply_markup for m in FakeSession.sent if getattr(m, "reply_markup", None)][0]
        buttons = [b.text for row in kb.keyboard for b in row]
        self.assertEqual(buttons, ["Библиотека", "Ревью книг", "Голосование"])
        # админская панель компактная: 3 кнопки в 2 ряда по две
        self.assertEqual([[b.text for b in row] for row in kb.keyboard],
                         [["Библиотека", "Ревью книг"], ["Голосование"]])

    async def test_non_member_is_rejected(self):
        from bot_handlers import common as handlers_common
        handlers_common._not_member_notified.clear()
        await feed(self.bot, self.dp, message=make_message(4, "/start"))
        texts = texts_of(FakeSession.sent)
        self.assertEqual(len(texts), 1)
        self.assertIn("Я Вас не знаю", texts[0])
        # повторные сообщения подряд не засыпают пользователя тем же ответом
        # (первое ещё может уведомить — потому что /start сбросил «отметку»)
        await feed(self.bot, self.dp, message=make_message(4, "Библиотека"))
        FakeSession.sent = []
        await feed(self.bot, self.dp, message=make_message(4, "Прочитанные книги"))
        self.assertEqual(texts_of(FakeSession.sent), [])

    async def test_start_recheck_membership_after_join(self):
        """Кэш «не участник» не должен мешать /start: после вступления в группу
        /start сразу открывает бота, а не отвечает «Я Вас не знаю»."""
        from bot_handlers import common as handlers_common
        handlers_common._not_member_notified.clear()
        runtime._member_cache[4] = (False, -1e9)  # старый кэш — он должен протухнуть
        FakeSession.members.add(4)
        try:
            await feed(self.bot, self.dp, message=make_message(4, "/start"))
            self.assertTrue(any("Добро пожаловать" in t for t in texts_of(FakeSession.sent)))
        finally:
            FakeSession.members.discard(4)

    async def test_suggest_book_flow_and_duplicate(self):
        await feed(self.bot, self.dp, message=make_message(3, "Предложить книгу"))
        await feed(self.bot, self.dp, message=make_message(3, "Фрэнк Герберт"))
        await feed(self.bot, self.dp, message=make_message(3, "Дюна"))
        books = storage.list_books()
        self.assertEqual(len(books), 1)
        self.assertEqual(books[0]["author"], "Фрэнк Герберт")
        self.assertEqual(books[0]["title"], "Дюна")
        self.assertFalse(books[0]["reviewed"])
        self.assertEqual(books[0]["suggested_by"], "U3")
        # уведомление админам ушло
        admin_msgs = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.chat_id in (1, 2)]
        self.assertEqual(len(admin_msgs), 2)

        # повтор
        await feed(self.bot, self.dp, message=make_message(3, "Предложить книгу"))
        await feed(self.bot, self.dp, message=make_message(3, "фрэнк герберт"))
        await feed(self.bot, self.dp, message=make_message(3, "ДЮНА"))
        self.assertEqual(len(storage.list_books()), 1)
        self.assertIn("❗ Такая книга уже есть.", texts_of(FakeSession.sent))

    async def test_library_menu_and_lists(self):
        seed("A", "ToRead", reviewed=True, genre="Фантастика", country="отечественная",
             pages=320, description="Описание ToRead", link="https://flibusta.club/b/1")
        seed("B", "Read", reviewed=True, read=True)
        seed("C", "Pending")

        await feed(self.bot, self.dp, message=make_message(3, "Библиотека"))
        kb_msg = [m for m in FakeSession.sent if getattr(m, "reply_markup", None)][-1]
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.text for b in buttons],
                         ["✍️ Предложить книгу", "📖 Список для чтения", "✅ Прочитанные книги"])
        self.assertEqual([b.callback_data for b in buttons],
                         ["library_offer", "library_reading", "library_read"])

        # список для чтения: только прошедшие ревью и непрочитанные, кнопкой на каждую
        await feed(self.bot, self.dp, callback_query=make_callback(3, "library_reading"))
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("📚 Для чтения (1)", kb_msg.text)
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.text for b in buttons], ["A — ToRead"])
        self.assertEqual([b.callback_data for b in buttons], ["bookcard_1"])

        # карточка книги из списка
        await feed(self.bot, self.dp, callback_query=make_callback(3, "bookcard_1"))
        edits = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"]
        self.assertEqual(len(edits), 1)
        card = edits[0].text
        self.assertIn("📘 ToRead", card)
        self.assertIn("✍️ A", card)
        self.assertIn("🌍 отечественная", card)
        self.assertIn("🎭 Фантастика", card)
        self.assertIn("🔢 320 стр.", card)
        self.assertIn("📝 Описание ToRead", card)
        self.assertIn("🔗 https://flibusta.club/b/1", card)
        back_buttons = [b for row in edits[0].reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in back_buttons], ["back_reading"])

        # назад к списку
        await feed(self.bot, self.dp, callback_query=make_callback(3, "back_reading"))
        edits = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"]
        self.assertEqual(len(edits), 2)
        self.assertIn("📚 Для чтения (1)", edits[1].text)

        # прочитанные
        await feed(self.bot, self.dp, callback_query=make_callback(3, "library_read"))
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("📖 Прочитаны (1)", kb_msg.text)
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["bookcard_2"])

    async def test_admin_marks_book_read_from_card(self):
        """Админ отмечает книгу прочитанной кнопкой в карточке; обычный участник её не видит."""
        seed("A", "ToRead", reviewed=True)

        # обычный участник: кнопки «прочитать» нет
        await feed(self.bot, self.dp, callback_query=make_callback(3, "bookcard_1"))
        edit = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        labels = [b.text for row in edit.reply_markup.inline_keyboard for b in row]
        self.assertEqual(labels, ["← Назад к списку"])

        # участник не может нажать mark_read (даже подделав callback)
        await feed(self.bot, self.dp, callback_query=make_callback(3, "mark_read_1"))
        answers = [m for m in FakeSession.sent if type(m).__name__ == "AnswerCallbackQuery"]
        self.assertTrue(getattr(answers[-1], "show_alert", False))
        self.assertFalse(storage.get_book(1)["read"])

        # админ: кнопки есть: «отметить прочитанной» и «удалить из библиотеки»
        FakeSession.sent = []
        await feed(self.bot, self.dp, callback_query=make_callback(1, "bookcard_1"))
        edit = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        data = [b.callback_data for row in edit.reply_markup.inline_keyboard for b in row]
        self.assertEqual(data, ["mark_read_1", "del_book_1", "back_reading"])

        FakeSession.sent = []
        await feed(self.bot, self.dp, callback_query=make_callback(1, "mark_read_1"))
        self.assertTrue(storage.get_book(1)["read"])
        texts = texts_of(FakeSession.sent)
        self.assertTrue(any("отмечена прочитанной" in t for t in texts), texts)
        # карточка перерисована без кнопки «прочитать», «назад» ведёт в прочитанные,
        # а кнопка удаления остаётся у админа
        edit = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        data = [b.callback_data for row in edit.reply_markup.inline_keyboard for b in row]
        self.assertEqual(data, ["del_book_1", "back_read"])
        self.assertEqual(storage.list_books(read=False, reviewed=True), [])
        self.assertEqual([b["id"] for b in storage.list_books(read=True)], [1])

    async def test_library_offer_starts_suggestion(self):
        await feed(self.bot, self.dp, callback_query=make_callback(3, "library_offer"))
        self.assertIn("✍️ Введите автора:", texts_of(FakeSession.sent))
        await feed(self.bot, self.dp, message=make_message(3, "Фрэнк Герберт"))
        await feed(self.bot, self.dp, message=make_message(3, "Дюна"))
        books = storage.list_books()
        self.assertEqual(len(books), 1)
        self.assertEqual(books[0]["title"], "Дюна")

    async def test_library_lists_empty(self):
        await feed(self.bot, self.dp, callback_query=make_callback(3, "library_reading"))
        await feed(self.bot, self.dp, callback_query=make_callback(3, "library_read"))
        texts = texts_of(FakeSession.sent)
        self.assertEqual(texts.count("📭 Пусто."), 2)

    async def test_bookcard_hidden_for_unreviewed_and_stale(self):
        seed("A", "Pending")
        await feed(self.bot, self.dp, callback_query=make_callback(3, "bookcard_1"))
        answers = [m for m in FakeSession.sent if type(m).__name__ == "AnswerCallbackQuery"]
        self.assertTrue(getattr(answers[-1], "show_alert", False))

        await feed(self.bot, self.dp, callback_query=make_callback(3, "bookcard_99"))
        answers = [m for m in FakeSession.sent if type(m).__name__ == "AnswerCallbackQuery"]
        self.assertTrue(getattr(answers[-1], "show_alert", False))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"], [])

    async def test_old_text_list_buttons_still_work(self):
        """Старые текстовые кнопки оставлены как скрытые алиасы (у кого в чате
        осталась прежняя клавиатура) и открывают те же списки с карточками."""
        seed("A", "ToRead", reviewed=True)
        seed("B", "Read", reviewed=True, read=True)

        await feed(self.bot, self.dp, message=make_message(3, "Список для чтения"))
        await feed(self.bot, self.dp, message=make_message(3, "Прочитанные книги"))
        msgs = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"]
        self.assertIn("📚 Для чтения (1)", msgs[-2].text)
        self.assertIn("📖 Прочитаны (1)", msgs[-1].text)
        kb = [m for m in msgs if getattr(m, "reply_markup", None)][-1].reply_markup
        buttons = [b for row in kb.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["bookcard_2"])

    async def test_book_list_pagination(self):
        for i in range(10):
            seed(f"A{i}", f"Book{i}", reviewed=True)
        await feed(self.bot, self.dp, callback_query=make_callback(3, "library_reading"))
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("стр. 1/2", kb_msg.text)
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual(len([b for b in buttons if b.callback_data.startswith("bookcard_")]), 8)
        nav = [b for b in buttons if b.callback_data.startswith("reading_page_")]
        self.assertEqual([b.callback_data for b in nav], ["reading_page_1"])
        await feed(self.bot, self.dp, callback_query=make_callback(3, "reading_page_1"))
        edits = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"]
        self.assertIn("стр. 2/2", edits[-1].text)
        buttons = [b for row in edits[-1].reply_markup.inline_keyboard for b in row]
        self.assertEqual(len([b for b in buttons if b.callback_data.startswith("bookcard_")]), 2)
        nav = [b for b in buttons if b.callback_data.startswith("reading_page_")]
        self.assertEqual([b.callback_data for b in nav], ["reading_page_0"])

    async def test_review_list_pagination(self):
        for i in range(10):
            seed(f"A{i}", f"Pending{i}")
        await feed(self.bot, self.dp, message=make_message(1, "Ревью книг"))
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("Страница 1/2", kb_msg.text)
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual(len([b for b in buttons if b.callback_data.startswith("review_") and
                              b.callback_data[7:].isdigit()]), 8)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "review_page_1"))
        edits = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"]
        self.assertIn("Страница 2/2", edits[-1].text)

    async def test_review_non_admin_blocked(self):
        seed("A", "Book")
        await feed(self.bot, self.dp, message=make_message(3, "Ревью книг"))
        self.assertIn("❌ Только администраторы группы могут использовать эту команду.", texts_of(FakeSession.sent))
        await feed(self.bot, self.dp, callback_query=make_callback(3, "review_1"))
        await feed(self.bot, self.dp, callback_query=make_callback(3, "save_book"))
        self.assertEqual(storage.get_book(1)["reviewed"], False)

    GIGA_OK = {
        "found": True, "country": "зарубежная", "author_full": "Фрэнк Герберт",
        "title_full": "Дюна", "genre": "Фантастика", "pages": 608,
        "description": "Описание", "reason": "ok",
    }

    async def test_review_full_flow_with_gigachat_and_link(self):
        seed("Фрэнк Герберт", "Дюна")
        seed("Второй", "Книга")

        await feed(self.bot, self.dp, message=make_message(1, "Ревью книг"))
        kbs = [m.reply_markup for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.reply_markup]
        self.assertEqual(len(kbs), 1)
        review_buttons = [b for row in kbs[0].inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in review_buttons], ["review_1", "review_2", "review_all"])

        with patch.object(gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(book_links, "find_link", wraps=None,
                             return_value=("https://books.yandex.ru/books/dyuna-ABC123", "Яндекс Книги")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_1"))
            # GigaChat сам определил страну → кнопки страны нет
            texts = texts_of(FakeSession.sent)
            self.assertTrue(any("🔍 Спрашиваю GigaChat и ищу ссылку" in t for t in texts), texts)
            found = [t for t in texts if t.startswith("✅ Найдено")]
            self.assertEqual(len(found), 1)
            self.assertIn("🌍 зарубежная", found[0])
            self.assertIn("🎭 Фантастика", found[0])
            self.assertIn("🔗 https://books.yandex.ru/books/dyuna-ABC123 (Яндекс Книги)", found[0])
            await feed(self.bot, self.dp, callback_query=make_callback(1, "use_giga_data"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "link_keep"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "save_book"))

        row = storage.get_book(1)
        self.assertTrue(row["reviewed"])
        self.assertEqual(row["author"], "Фрэнк Герберт")
        self.assertEqual(row["title"], "Дюна")
        self.assertEqual(row["genre"], "Фантастика")
        self.assertEqual(row["pages"], 608)
        self.assertEqual(row["description"], "Описание")
        self.assertEqual(row["link"], "https://books.yandex.ru/books/dyuna-ABC123")
        self.assertEqual(row["country"], "зарубежная")
        self.assertIn("✅ Книга добавлена в список!", texts_of(FakeSession.sent))

    async def test_review_link_lookup_uses_gigachat_canonical_names(self):
        seed("стругацкие", "понедельник начинается в субботу")
        giga = dict(self.GIGA_OK, country="отечественная", author_full="Аркадий и Борис Стругацкие",
                    title_full="Понедельник начинается в субботу", genre="Фантастика", pages=320)
        calls = []

        def fake_find(author, title):
            calls.append((author, title))
            return ("https://flibusta.club/b/404638", "Флибуста")

        with patch.object(gigachat_meta, "lookup_book", return_value=giga), \
                patch.object(book_links, "find_link", side_effect=fake_find):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_1"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "use_giga_data"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "link_keep"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "save_book"))
        self.assertEqual(calls, [("Аркадий и Борис Стругацкие", "Понедельник начинается в субботу")])
        found = [t for t in texts_of(FakeSession.sent) if t.startswith("✅ Найдено")][0]
        self.assertIn("https://flibusta.club/b/404638 (Флибуста)", found)
        self.assertIn("📘 Понедельник начинается в субботу", found)
        self.assertIn("✍️ Аркадий и Борис Стругацкие", found)
        self.assertIn("✏️ Написание обновится (было: стругацкие — понедельник начинается в субботу)", found)
        confirm = [t for t in texts_of(FakeSession.sent) if t.startswith("📋 Подтвердите")][0]
        self.assertIn("📘 Понедельник начинается в субботу", confirm)
        self.assertIn("✍️ Аркадий и Борис Стругацкие", confirm)
        # в таблицу сохраняются канонические автор и название
        row = storage.get_book(1)
        self.assertEqual(row["author"], "Аркадий и Борис Стругацкие")
        self.assertEqual(row["title"], "Понедельник начинается в субботу")
        self.assertTrue(row["reviewed"])

    async def test_review_no_rename_note_when_names_already_canonical(self):
        seed("Фрэнк Герберт", "Дюна")
        with patch.object(gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(book_links, "find_link", return_value=(None, None)):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_1"))
        found = [t for t in texts_of(FakeSession.sent) if t.startswith("✅ Найдено")][0]
        self.assertNotIn("Написание обновится", found)

    async def test_review_link_not_found_offers_no_link(self):
        seed("Иван Петров", "Неизвестная")
        with patch.object(gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(book_links, "find_link", return_value=(None, None)):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_1"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "use_giga_data"))
        found = [t for t in texts_of(FakeSession.sent) if t.startswith("✅ Найдено")][0]
        self.assertIn("🔗 не найдена", found)
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.reply_markup][-1]
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["link_yes", "link_none"])

    async def test_review_found_link_question(self):
        seed("Булгаков", "Мастер и Маргарита")
        with patch.object(gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(book_links, "find_link",
                             return_value=("https://books.yandex.ru/books/master-i-margarita-MWxAop5b", "Яндекс Книги")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_1"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "use_giga_data"))
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.reply_markup][-1]
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["link_keep", "link_yes", "link_none"])
        self.assertTrue(any("master-i-margarita-MWxAop5b" in t for t in texts_of(FakeSession.sent)))
        self.assertEqual(len(buttons), 3)

    async def test_review_manual_no_link_flow(self):
        """GigaChat не узнал → страна/жанр/страницы/описание вручную → «⏭ Без ссылки»."""
        seed("A", "Manual")

        with patch.object(
            gigachat_meta, "lookup_book",
            return_value={"found": False, "country": "", "author_full": "", "title_full": "",
                          "genre": "", "pages": 0, "description": "", "reason": "no"},
        ):
            await feed(self.bot, self.dp, message=make_message(2, "Ревью книг"))
            await feed(self.bot, self.dp, callback_query=make_callback(2, "review_1"))
            await feed(self.bot, self.dp, callback_query=make_callback(2, "country_russia"))
            await feed(self.bot, self.dp, callback_query=make_callback(2, "genre_2"))
            await feed(self.bot, self.dp, message=make_message(2, "не число"))
            await feed(self.bot, self.dp, message=make_message(2, "320"))
            await feed(self.bot, self.dp, message=make_message(2, "Аннотация"))
            await feed(self.bot, self.dp, callback_query=make_callback(2, "link_none"))
            await feed(self.bot, self.dp, callback_query=make_callback(2, "save_book"))

        row = storage.get_book(1)
        self.assertTrue(row["reviewed"])
        self.assertEqual(row["genre"], "Детектив")
        self.assertEqual(row["pages"], 320)
        self.assertEqual(row["link"], "")
        self.assertEqual(row["country"], "отечественная")
        self.assertTrue(any("🔗 —" in t for t in texts_of(FakeSession.sent)), texts_of(FakeSession.sent))

    async def test_link_step_has_no_file_upload_button(self):
        seed("A", "Book")
        with patch.object(gigachat_meta, "lookup_book", side_effect=gigachat_meta.GigaChatError("offline")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_1"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "country_russia"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "genre_2"))
            await feed(self.bot, self.dp, message=make_message(1, "10"))
            await feed(self.bot, self.dp, message=make_message(1, "Описание"))
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.reply_markup][-1]
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["link_yes", "link_none"])
        self.assertTrue(any("Нет ссылки" in b.text for b in buttons))
        self.assertFalse(any("Загрузить файл" in b.text for b in buttons))

    async def test_review_gigachat_error_falls_back_to_manual(self):
        seed("A", "Book")
        with patch.object(gigachat_meta, "lookup_book", side_effect=gigachat_meta.GigaChatError("нет связи")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_1"))
        texts = texts_of(FakeSession.sent)
        self.assertTrue(any("GigaChat недоступен" in t for t in texts), texts)
        self.assertTrue(any("Выберите страну вручную" in t for t in texts), texts)
        # после выбора страны — выбор жанра кнопками из канонического списка
        await feed(self.bot, self.dp, callback_query=make_callback(1, "country_russia"))
        self.assertIn("🎭 Выберите жанр:", texts_of(FakeSession.sent))

    async def test_review_edit_manually_keeps_found_link(self):
        seed("Фрэнк Герберт", "Дюна")
        with patch.object(gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(book_links, "find_link",
                             return_value=("https://flibusta.club/b/74415", "Флибуста")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_1"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "edit_manually"))
            await feed(self.bot, self.dp, message=make_message(1, "Фантастика"))
            await feed(self.bot, self.dp, message=make_message(1, "600"))
            await feed(self.bot, self.dp, message=make_message(1, "Аннотация"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "link_keep"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "save_book"))
        row = storage.get_book(1)
        self.assertTrue(row["reviewed"])
        self.assertEqual(row["pages"], 600)
        self.assertEqual(row["country"], "зарубежная")
        self.assertEqual(row["link"], "https://flibusta.club/b/74415")

    async def test_review_list_only_unreviewed(self):
        seed("A", "Reviewed", reviewed=True)
        seed("B", "Pending")
        await feed(self.bot, self.dp, message=make_message(1, "Ревью книг"))
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.reply_markup][-1]
        buttons = [b for row in kb_msg.reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in buttons], ["review_2", "review_all"])
        self.assertEqual(buttons[0].text, "B — Pending")

    async def test_non_admin_cannot_press_review_button(self):
        seed("A", "Book")
        await feed(self.bot, self.dp, callback_query=make_callback(3, "review_1"))
        answers = [m for m in FakeSession.sent if type(m).__name__ == "AnswerCallbackQuery"]
        self.assertTrue(any(getattr(a, "show_alert", False) for a in answers))
        # никаких обычных сообщений (кнопка «Выберите страну» не показана)
        sent_texts = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"]
        self.assertEqual(len(sent_texts), 0)

    # --- Голосования ---

    def _seed_vote_books(self):
        seed("A", "Фантаст 1", reviewed=True, genre="Фантастика", country="отечественная")
        seed("B", "Фантаст 2", reviewed=True, genre="фантастика", country="зарубежная")
        seed("C", "Детектив 1", reviewed=True, genre="Детектив", country="зарубежная")
        seed("D", "Прочитанный детектив", reviewed=True, genre="Детектив", read=True)
        seed("E", "Без ревью", genre="Ужасы")

    def _last_kb(self):
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.reply_markup][-1]
        return [b for row in kb_msg.reply_markup.inline_keyboard for b in row]

    async def test_voting_menu_button(self):
        await feed(self.bot, self.dp, message=make_message(3, "Голосование"))
        self.assertIn("❌ Только администраторы группы могут использовать эту команду.",
                      texts_of(FakeSession.sent))

        FakeSession.sent = []
        await feed(self.bot, self.dp, message=make_message(1, "Голосование"))
        buttons = self._last_kb()
        self.assertEqual([b.text for b in buttons], [
            "🗳 Голосование по жанру",
            "📚 Голосование по книге месяца",
            "⏹ Завершить голосование",
            "📊 Просмотр результатов",
            "📣 Объявление книги месяца",
            "⚙️ Топики",
        ])
        self.assertEqual([b.callback_data for b in buttons], [
            "vote_genre", "vote_book", "vote_finish", "vote_results", "vote_announce", "topics_menu"])

    async def test_voting_callbacks_require_admin(self):
        data_list = ("vote_genre", "vote_book", "vote_finish", "vote_results", "vote_announce",
                     "votebook_any", "votebook_cancel", "votebook_genre",
                     "vote_snapshot_save", "vote_import_votes",
                     "topics_menu", "topics_kind_voting", "topics_kind_announce",
                     "topics_test_voting", "topics_test_announce", "topics_pick_voting_42",
                     "topics_pick_announce_0", "topics_manual_voting", "topics_manual_announce",
                     "vote_menu")
        for data in data_list:
            await feed(self.bot, self.dp, callback_query=make_callback(3, data))
        answers = [m for m in FakeSession.sent if type(m).__name__ == "AnswerCallbackQuery"]
        self.assertEqual(len(answers), len(data_list))
        self.assertTrue(all(getattr(a, "show_alert", False) for a in answers))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ in ("SendPoll", "StopPoll")], [])

    async def test_genre_vote_full_flow(self):
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertEqual(polls[0].chat_id, -100999)
        self.assertFalse(polls[0].is_anonymous)
        # жанры только из прошедших ревью и непрочитанных; «фантастика» и «Фантастика» склеились
        self.assertEqual(polls[0].options, ["Фантастика", "Детектив"])
        self.assertIn("Какой жанр читаем в", polls[0].question)
        active = voting.get_active()
        self.assertEqual(active["type"], "genre")
        self.assertEqual(active["poll_id"], FakeSession.last_poll_id)

        # повторный запуск, пока идёт голосование
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        self.assertEqual(len([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]), 1)
        self.assertTrue(any("Уже идёт голосование" in t for t in texts_of(FakeSession.sent)))

        # голоса приходят через poll_answer (вариант 0 — «Фантастика»: у неё 2 книги)
        poll_id = active["poll_id"]
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": [0],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": [0],
            "user": {"id": 1, "is_bot": False, "first_name": "Оля"},
        })
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": "чужой-poll", "option_ids": [0],
            "user": {"id": 2, "is_bot": False, "first_name": "Миша"},
        })
        active = voting.get_active()
        self.assertEqual(len(active["votes"]), 2)

        # «Просмотр результатов» показывает ход голосования и имена
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_results"))
        preview = texts_of(FakeSession.sent)[-1]
        self.assertIn("Идёт голосование", preview)
        self.assertIn("Фантастика — 2 голоса (Аня, Оля)", preview)
        self.assertIn("Детектив — 0 голосов", preview)

        # завершаем: счётчики из StopPoll
        FakeSession.poll_counts = [2, 0]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        stop = [m for m in FakeSession.sent if type(m).__name__ == "StopPoll"]
        self.assertEqual(len(stop), 1)
        self.assertEqual(stop[0].chat_id, -100999)
        # итоги ушли и в группу, и админу
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999]
        self.assertEqual(len(group_msgs), 1)
        self.assertIn("Победил жанр: Фантастика — 2 голоса", group_msgs[0].text)
        # краткие итоги — без раскладки и имён
        self.assertNotIn("Детектив", group_msgs[0].text)
        self.assertNotIn("Аня", group_msgs[0].text)
        self.assertIsNone(voting.get_active())
        self.assertEqual(voting.get_chosen_genre(), "Фантастика")
        self.assertEqual(voting.get_result("genre")["counts"], [2, 0])

        # без активного голосования
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        self.assertIn("ℹ️ Нет активного голосования.", texts_of(FakeSession.sent))

    async def test_finish_vote_warns_when_stop_poll_fails(self):
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": FakeSession.last_poll_id, "option_ids": [0],
            "user": {"id": 1, "is_bot": False, "first_name": "Аня"},
        })
        with patch.object(runtime.bot, "stop_poll", side_effect=RuntimeError("already stopped")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        texts = texts_of(FakeSession.sent)
        self.assertTrue(any("Голосование завершено" in t for t in texts), texts)
        self.assertTrue(any("могут быть неполными" in t for t in texts), texts)
        self.assertEqual(voting.get_result("genre")["counts"], [1, 0])

    async def test_vote_book_without_genre_uses_all_unread_reviewed(self):
        """Жанр не выбран — сначала предупреждение и подтверждение, затем опрос по всем книгам."""
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        # голосования по жанрам ещё не было → опрос не отправлен, спрашиваем подтверждение
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"], [])
        self.assertIn("Голосования по жанрам ещё не было", texts_of(FakeSession.sent)[-1])
        buttons = self._last_kb()
        self.assertEqual([b.callback_data for b in buttons], ["votebook_any", "votebook_cancel"])
        self.assertEqual([b.text for b in buttons], ["✅ Да, продолжить", "❌ Отмена"])

        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_any"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertFalse(polls[0].is_anonymous)
        # A, B (Фантастика) и C (Детектив); D прочитана, E без ревью
        self.assertEqual(sorted(polls[0].options), ["A — Фантаст 1", "B — Фантаст 2", "C — Детектив 1"])
        active = voting.get_active()
        self.assertEqual(active["type"], "book")
        self.assertEqual([o["book_id"] for o in active["options"]], [1, 2, 3])

        await feed(self.bot, self.dp, poll_answer={
            "poll_id": active["poll_id"], "option_ids": [2],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        FakeSession.poll_counts = [0, 0, 1]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        self.assertEqual(voting.get_book_of_month(),
                         {"author": "C", "title": "Детектив 1", "book_id": 3})
        self.assertIn("🏆 Книга месяца: C — Детектив 1", "\n".join(texts_of(FakeSession.sent)))

    async def test_vote_book_without_genre_cancel(self):
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_cancel"))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"], [])
        self.assertIsNone(voting.get_active())
        edits = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"]
        self.assertEqual(len(edits), 1)
        self.assertIn("Голосование отменено", edits[0].text)

    async def test_vote_book_with_chosen_genre_offers_choice(self):
        self._seed_vote_books()
        set_chosen_genre("Фантастика")

        # выбираем «по жанру»
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"], [])
        buttons = self._last_kb()
        self.assertEqual([b.callback_data for b in buttons], ["votebook_genre", "votebook_any"])
        self.assertIn("Фантастика", buttons[0].text)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_genre"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertEqual(sorted(polls[0].options), ["A — Фантаст 1", "B — Фантаст 2"])
        self.assertEqual([o["book_id"] for o in voting.get_active()["options"]], [1, 2])

        # сбрасываем и выбираем «без жанра»
        voting.clear_active()
        FakeSession.sent = []
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_any"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertEqual(len(polls[0].options), 3)
        self.assertIn("C — Детектив 1", polls[0].options)

    async def test_vote_book_needs_two_books(self):
        seed("A", "Единственная", reviewed=True, genre="Детектив")
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_any"))
        self.assertTrue(any("нужно минимум 2" in t for t in texts_of(FakeSession.sent)))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"], [])

        # жанр выбран, но в нём пусто
        set_chosen_genre("Поэзия")
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_genre"))
        self.assertTrue(any("В жанре «Поэзия» нет книг" in t for t in texts_of(FakeSession.sent)),
                        texts_of(FakeSession.sent))

    async def test_vote_tie_and_zero_votes(self):
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        active = voting.get_active()
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": active["poll_id"], "option_ids": [0],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        # счётчики из StopPoll показывают ничью 1:1
        FakeSession.poll_counts = [1, 1]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        self.assertIsNone(voting.get_result("genre")["winner"])
        # при ничье по жанру применяем оба жанра-лидера
        self.assertEqual(voting.get_chosen_genres(), ["Фантастика", "Детектив"])
        self.assertEqual(voting.get_chosen_genre(), "Фантастика")
        self.assertIn("🤝 Ничья", "\n".join(texts_of(FakeSession.sent)))
        self.assertIn("учитываем оба жанра", "\n".join(texts_of(FakeSession.sent)))

        # нулевое голосование
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        FakeSession.poll_counts = [0, 0]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        self.assertTrue(any("😕 Никто не проголосовал." in t for t in texts_of(FakeSession.sent)))
        # при нуле голосов жанров не выбрано
        self.assertEqual(voting.get_chosen_genres(), [])

    async def test_vote_answer_ignores_stale_and_records_change(self):
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        active = voting.get_active()
        poll_id = active["poll_id"]
        # голос за вариант 0, затем переголосовал за 1 (как в Telegram)
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": [0],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": [1],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        counts, voters = voting.count_votes(voting.get_active())
        self.assertEqual(counts, [0, 1])
        self.assertEqual(voters, [[], ["Аня"]])
        # отзыв голоса
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": [],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        counts, _ = voting.count_votes(voting.get_active())
        self.assertEqual(counts, [0, 0])

    async def test_vote_genre_requires_two_genres(self):
        seed("A", "Книга", reviewed=True, genre="Детектив")
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        self.assertTrue(any("Недостаточно жанров" in t for t in texts_of(FakeSession.sent)))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"], [])

    async def test_announce_book_of_month(self):
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_announce"))
        self.assertTrue(any("Книга месяца ещё не выбрана" in t for t in texts_of(FakeSession.sent)))

        seed("Фрэнк Герберт", "Дюна", country="зарубежная", genre="Фантастика", pages=608,
             description="Описание Дюны", link="https://flibusta.club/b/74415", reviewed=True)
        set_book_of_month(1, "Фрэнк Герберт", "Дюна")

        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_announce"))
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999]
        self.assertEqual(len(group_msgs), 1)
        text = group_msgs[0].text
        self.assertIn("📖 Книга месяца: Фрэнк Герберт — Дюна", text)
        self.assertIn("🌍 зарубежная · 🎭 Фантастика · 🔢 608 стр.", text)
        self.assertIn("📝 Описание Дюны", text)
        self.assertIn("🔗 https://flibusta.club/b/74415", text)
        self.assertTrue(any("Объявление отправлено в группу" in t for t in texts_of(FakeSession.sent)))

    async def test_poll_max_ten_options(self):
        for i in range(12):
            seed(f"Автор {i}", f"Книга {i}", reviewed=True, genre="Жанр %02d" % i)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertEqual(len(polls[0].options), 10)

    async def test_voting_result_view_after_finish(self):
        self._seed_vote_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        active = voting.get_active()
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": active["poll_id"], "option_ids": [0],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        FakeSession.poll_counts = [1, 0]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        await feed(self.bot, self.dp, callback_query=make_callback(2, "vote_results"))
        text = texts_of(FakeSession.sent)[-1]
        self.assertIn("Активного голосования нет", text)
        self.assertIn("Победил жанр: Фантастика", text)
        self.assertIn("🎭 Выбранный жанр: Фантастика", text)

    async def test_poll_send_failure_reports_error(self):
        self._seed_vote_books()
        with patch.object(runtime.bot, "send_poll", side_effect=RuntimeError("нет прав")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        self.assertIsNone(voting.get_active())
        self.assertTrue(any("Не удалось отправить голосование" in t for t in texts_of(FakeSession.sent)))

    async def test_group_message_is_ignored(self):
        await feed(self.bot, self.dp, message={
            "message_id": 1, "date": 0, "chat": {"id": -100999, "type": "supergroup"},
            "from": {"id": 3, "is_bot": False, "first_name": "U"}, "text": "Предложить книгу",
        })
        self.assertEqual(texts_of(FakeSession.sent), [])

    async def test_export_command_admin_only_and_sends_xlsx(self):
        seed("Фрэнк Герберт", "Дюна", reviewed=True)
        await feed(self.bot, self.dp, message=make_message(3, "/export"))
        self.assertIn("❌ Только администраторы группы могут выгружать книги.",
                      texts_of(FakeSession.sent))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendDocument"], [])

        await feed(self.bot, self.dp, message=make_message(1, "/export"))
        docs = [m for m in FakeSession.sent if type(m).__name__ == "SendDocument"]
        self.assertEqual(len(docs), 1)
        self.assertEqual(docs[0].chat_id, 1)
        self.assertIn("1 шт.", docs[0].caption)
        self.assertTrue(os.path.isfile(storage.BOOKS_FILE))

    async def test_review_save_uses_book_id_after_list_changes(self):
        """id книги не сдвигается при добавлении других книг: начатое ревью
        первой книги сохраняется в неё, даже если в списке появились новые."""
        first = seed("Фрэнк Герберт", "Дюна")
        with patch.object(gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(book_links, "find_link", return_value=(None, None)):
            await feed(self.bot, self.dp, callback_query=make_callback(1, f"review_{first}"))
            seed("Новая", "Книга")
            await feed(self.bot, self.dp, callback_query=make_callback(1, "use_giga_data"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "link_none"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "save_book"))
        row = storage.get_book(first)
        self.assertTrue(row["reviewed"])
        self.assertEqual(row["title"], "Дюна")
        self.assertEqual(storage.get_book(first + 1)["reviewed"], False)

    async def test_export_runs_off_event_loop(self):
        """export_xlsx вызывается через to_thread — не блокирует event loop."""
        seed("Фрэнк Герберт", "Дюна", reviewed=True)
        called = {}
        real_export = storage.export_xlsx

        def fake_export():
            import threading
            called["thread"] = threading.get_ident()
            return real_export()

        with patch.object(storage, "export_xlsx", side_effect=fake_export):
            await feed(self.bot, self.dp, message=make_message(1, "/export"))
        import threading
        self.assertNotEqual(called.get("thread"), threading.get_ident())
        docs = [m for m in FakeSession.sent if type(m).__name__ == "SendDocument"]
        self.assertEqual(len(docs), 1)

    async def test_double_click_save_book_saves_once(self):
        """Повторный тот же callback (двойной клик) не создаёт книгу-дубль."""
        seed("Фрэнк Герберт", "Дюна")
        with patch.object(gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(book_links, "find_link", return_value=("https://books.yandex.ru/books/dyuna-ABC123", "Яндекс Книги")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_1"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "use_giga_data"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "link_keep"))
            same_cb = make_callback(1, "save_book")
            await feed(self.bot, self.dp, callback_query=dict(same_cb))
            await feed(self.bot, self.dp, callback_query=dict(same_cb))  # повтор с тем же id
        saved = [t for t in texts_of(FakeSession.sent) if "Книга добавлена в список" in t]
        self.assertEqual(len(saved), 1)
        self.assertTrue(storage.get_book(1)["reviewed"])

    async def test_save_link_ignores_command(self):
        """/start в середине ревью не попадает в поле «ссылка»."""
        seed("Булгаков", "Мастер и Маргарита")
        with patch.object(gigachat_meta, "lookup_book", return_value=dict(self.GIGA_OK)), \
                patch.object(book_links, "find_link", return_value=(None, None)):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_1"))
            await feed(self.bot, self.dp, callback_query=make_callback(1, "use_giga_data"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "link_yes"))
        await feed(self.bot, self.dp, message=make_message(1, "/start"))
        await feed(self.bot, self.dp, message=make_message(1, "https://example.com/book"))
        self.assertFalse(any("https://example.com/book" in t for t in texts_of(FakeSession.sent)))

    async def test_start_clears_pending_suggestion(self):
        """/start сбрасывает начатый ввод книги: следующее сообщение — не название."""
        await feed(self.bot, self.dp, message=make_message(3, "Предложить книгу"))
        await feed(self.bot, self.dp, message=make_message(3, "Автор"))
        await feed(self.bot, self.dp, message=make_message(3, "/start"))
        await feed(self.bot, self.dp, message=make_message(3, "Просто текст"))
        self.assertEqual(storage.list_books(), [])

    async def test_member_cache_respects_limit(self):
        from runtime import MEMBER_CACHE_MAX
        for uid in range(100, 100 + MEMBER_CACHE_MAX + 5):
            runtime._member_cache[uid] = (True, 0.0)
        await runtime.is_user_in_group(1)
        self.assertLessEqual(len(runtime._member_cache), MEMBER_CACHE_MAX)

    # --- Импорт библиотеки (xlsx/csv) ---
    async def test_import_csv_document_from_admin(self):
        data = ("author,title,genre,pages,read\n"
                "Герберт,Дюна,Фантастика,500,да\n"
                "Булгаков,Мастер и Маргарита,Классика,400,\n").encode("utf-8")
        FakeSession.put_file("imp1", data)
        await feed(self.bot, self.dp, message=make_message(
            1, document="books.csv", file_id="imp1", file_size=len(data)))
        self.assertIn("📥 Импорт завершён:\n➕ добавлено: 2\n✏️ обновлено: 0",
                      texts_of(FakeSession.sent)[-1])
        books = storage.list_books()
        self.assertEqual([b["title"] for b in books], ["Дюна", "Мастер и Маргарита"])
        self.assertEqual(books[0]["pages"], 500)
        self.assertTrue(books[0]["read"])

    async def test_import_xlsx_document_updates_existing(self):
        from openpyxl import Workbook
        import io as _io
        seed("Фрэнк Герберт", "Дюна", genre="Фантастика")
        wb = Workbook()
        ws = wb.active
        ws.title = storage.SHEET
        ws.append(list(storage.COLUMNS))
        ws.append(["Фрэнк Герберт", "Дюна", "зарубежная", "Космоопера", 500, True, True,
                   "Описание", "", "Аня"])
        buf = _io.BytesIO()
        wb.save(buf)
        FakeSession.put_file("imp2", buf.getvalue())
        await feed(self.bot, self.dp, message=make_message(
            1, document="books.xlsx", file_id="imp2", file_size=buf.tell()))
        self.assertIn("➕ добавлено: 0\n✏️ обновлено: 1",
                      texts_of(FakeSession.sent)[-1])
        row = storage.get_book(1)
        self.assertEqual(row["genre"], "Фантастика")  # «Космоопера» → канон «Фантастика»
        self.assertTrue(row["reviewed"])
        self.assertEqual(row["pages"], 500)

    async def test_import_document_non_admin_rejected(self):
        FakeSession.put_file("imp3", b"author,title\nX,Y\n")
        await feed(self.bot, self.dp, message=make_message(3, document="books.csv",
                                                           file_id="imp3"))
        self.assertEqual(texts_of(FakeSession.sent),
                         ["❌ Только администраторы группы могут загружать книги."])
        self.assertEqual(storage.list_books(), [])

    async def test_import_unsupported_extension_gives_hint(self):
        await feed(self.bot, self.dp, message=make_message(
            1, document="books.pdf", file_id="imp4", file_size=10))
        self.assertIn("только .xlsx и .csv", texts_of(FakeSession.sent)[-1])
        self.assertFalse([m for m in FakeSession.sent if type(m).__name__ == "GetFile"])

    async def test_import_too_large_file_rejected(self):
        await feed(self.bot, self.dp, message=make_message(
            1, document="big.csv", file_id="imp5", file_size=6 * 1024 * 1024))
        self.assertIn("файл слишком большой", texts_of(FakeSession.sent)[-1])

    async def test_import_broken_file_reports_error(self):
        FakeSession.put_file("imp6", b"not an xlsx")
        await feed(self.bot, self.dp, message=make_message(
            1, document="broken.xlsx", file_id="imp6", file_size=10))
        self.assertIn("❌ Не удалось импортировать", texts_of(FakeSession.sent)[-1])

    async def test_import_hint_command(self):
        await feed(self.bot, self.dp, message=make_message(3, "/import"))
        self.assertEqual(texts_of(FakeSession.sent),
                         ["❌ Только администраторы группы могут загружать книги."])
        FakeSession.sent.clear()
        await feed(self.bot, self.dp, message=make_message(1, "/import"))
        self.assertIn("📥 Импорт библиотеки", texts_of(FakeSession.sent)[-1])

    async def test_document_does_not_break_other_commands(self):
        """Документ не ломает обычные кнопки и текст у не-админа."""
        await feed(self.bot, self.dp, message=make_message(3, "Голосование"))
        self.assertIn("❌ Только администраторы группы могут использовать эту команду.",
                      texts_of(FakeSession.sent))

    async def test_review_all_uses_gigachat_and_marks_reviewed(self):
        seed("Фрэнк Герберт", "Дюна")
        seed("Неизвестный", "Неизвестная книга")
        giga = {"found": True, "country": "зарубежная", "author_full": "Фрэнк Герберт",
                "title_full": "Дюна", "genre": "Фантастика", "pages": 608,
                "description": "Описание", "reason": "ok"}
        not_found = {"found": False, "country": "", "author_full": "", "title_full": "",
                     "genre": "", "pages": 0, "description": "", "reason": "no"}

        def fake_lookup(author, title):
            return dict(giga) if title == "Дюна" else dict(not_found)

        with patch.object(gigachat_meta, "lookup_book", side_effect=fake_lookup), \
                patch.object(book_links, "find_link", return_value=(None, None)):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_all"))

        self.assertTrue(storage.get_book(1)["reviewed"])
        self.assertEqual(storage.get_book(1)["genre"], "Фантастика")
        self.assertFalse(storage.get_book(2)["reviewed"])
        texts = texts_of(FakeSession.sent)
        self.assertTrue(any("Массовое ревью завершено" in t for t in texts), texts)
        self.assertTrue(any("Неизвестный — Неизвестная книга" in t for t in texts), texts)

    async def test_review_all_requires_admin(self):
        seed("A", "Book")
        await feed(self.bot, self.dp, callback_query=make_callback(3, "review_all"))
        answers = [m for m in FakeSession.sent if type(m).__name__ == "AnswerCallbackQuery"]
        self.assertTrue(any(getattr(a, "show_alert", False) for a in answers))

    async def test_admin_deletes_book_from_card_with_confirmation(self):
        """Админ удаляет дубль из библиотеки: карточка → подтверждение → удаление."""
        seed("Сергей Тармашев", "Древний. Катастрофа", reviewed=True)
        # симулируем старую запись-дубль (появилась до ужесточения нормализации)
        conn = storage._connect()
        try:
            conn.execute(
                "INSERT INTO books (author, title, read, reviewed) VALUES (?, ?, 0, 1)",
                ("Сергей Тармашёв", "Древний: Катастрофа"),
            )
            conn.commit()
        finally:
            conn.close()
        self.assertEqual(len(storage.find_duplicates()), 1)
        self.assertEqual(len(storage.list_books()), 2)
        dup_id = storage.list_books()[-1]["id"]

        # обычный участник не может удалить (кнопки нет и callback отклоняется)
        await feed(self.bot, self.dp, callback_query=make_callback(3, "bookcard_1"))
        edit = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        data = [b.callback_data for row in edit.reply_markup.inline_keyboard for b in row]
        self.assertEqual(data, ["back_reading"])
        await feed(self.bot, self.dp, callback_query=make_callback(3, "del_book_yes_1"))
        answers = [m for m in FakeSession.sent if type(m).__name__ == "AnswerCallbackQuery"]
        self.assertTrue(getattr(answers[-1], "show_alert", False))
        self.assertEqual(len(storage.list_books()), 2)

        # админ: нажатие «удалить» просит подтверждение и ничего не удаляет
        FakeSession.sent = []
        await feed(self.bot, self.dp, callback_query=make_callback(1, "del_book_1"))
        edit = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        self.assertIn("Удалить книгу из библиотеки?", edit.text)
        data = [b.callback_data for row in edit.reply_markup.inline_keyboard for b in row]
        self.assertEqual(data, ["del_book_yes_1", "back_reading"])
        self.assertEqual(len(storage.list_books()), 2)

        # подтверждение удаляет дубль и показывает обновлённый список
        FakeSession.sent = []
        await feed(self.bot, self.dp, callback_query=make_callback(1, f"del_book_yes_{dup_id}"))
        self.assertIsNone(storage.get_book(dup_id))
        self.assertEqual([b["id"] for b in storage.list_books()], [1])
        self.assertEqual(storage.find_duplicates(), [])
        edit = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        self.assertIn("Удалено: Сергей Тармашёв — Древний: Катастрофа", edit.text)
        self.assertIn("Для чтения (1)", edit.text)

        # нажатие «удалить» без подтверждения ничего не удаляет
        await feed(self.bot, self.dp, callback_query=make_callback(1, "del_book_1"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "back_reading"))
        self.assertIsNotNone(storage.get_book(1))

    async def test_manual_genre_rejects_unknown_and_accepts_button(self):
        seed("A", "Manual")
        with patch.object(gigachat_meta, "lookup_book", side_effect=gigachat_meta.GigaChatError("offline")):
            await feed(self.bot, self.dp, callback_query=make_callback(1, "review_1"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "country_russia"))
        await feed(self.bot, self.dp, message=make_message(1, "Абракадабра"))
        self.assertTrue(any("Выберите жанр из списка" in t for t in texts_of(FakeSession.sent)))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "genre_2"))
        await feed(self.bot, self.dp, message=make_message(1, "100"))
        await feed(self.bot, self.dp, message=make_message(1, "Описание"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "link_none"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "save_book"))
        self.assertEqual(storage.get_book(1)["genre"], "Детектив")


class GenreNormalizationTests(unittest.TestCase):
    def test_canonical_and_normalize(self):
        import genres
        self.assertEqual(genres.canonical("фантастика"), "Фантастика")
        self.assertEqual(genres.canonical("Научная фантастика"), "Фантастика")
        self.assertEqual(genres.canonical("Космоопера"), "Фантастика")
        self.assertEqual(genres.canonical("фентези"), "Фэнтези")
        self.assertEqual(genres.canonical("Классика"), "Классическая проза")
        self.assertIsNone(genres.canonical("Абракадабра"))
        self.assertIsNone(genres.canonical(""))
        self.assertEqual(genres.normalize("космоопера"), "Фантастика")
        self.assertEqual(genres.normalize("Абракадабра"), "Абракадабра")
        self.assertEqual(genres.normalize(""), "")
        for g in genres.GENRES:
            self.assertEqual(genres.canonical(g), g)


class VoteTieTieTests(unittest.IsolatedAsyncioTestCase):
    """Ничья по жанрам (оба жанра) и по книгам (переголосование между лидерами)."""

    async def asyncSetUp(self):
        storage.clear_all()
        runtime.bot_admins = {1, 2}
        runtime._member_cache.clear()
        FakeSession.sent = []
        FakeSession.poll_counts = None
        FakeSession.last_poll_options = None
        FakeSession.failed = []
        self.bot = Bot(token=TOKEN, session=FakeSession())
        runtime.bot = self.bot
        self.dp = bot2.dp
        bot2.dp.fsm.storage.storage.clear()

    def _seed(self):
        seed("A", "Фантаст 1", reviewed=True, genre="Фантастика")
        seed("B", "Детектив 1", reviewed=True, genre="Детектив")
        seed("C", "Детектив 2", reviewed=True, genre="Детектив")

    async def test_genre_tie_applies_both_genres_to_book_poll(self):
        self._seed()
        voting.start_poll("genre", -100999, 1, "tg", "Жанр?",
                          [{"text": "Фантастика", "genre": "Фантастика"},
                           {"text": "Детектив", "genre": "Детектив"}])
        voting.finish_poll([1, 1])  # ничья
        self.assertEqual(voting.get_chosen_genres(), ["Фантастика", "Детектив"])
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        kb = self._last_kb()
        self.assertIn("Фантастика", kb[0].text)
        self.assertIn("Детектив", kb[0].text)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_genre"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        # объединение книг обоих жанров
        self.assertEqual(sorted(polls[0].options),
                         ["A — Фантаст 1", "B — Детектив 1", "C — Детектив 2"])

    async def test_book_tie_offers_rerun_between_leaders(self):
        seed("A", "Книга 1", reviewed=True, genre="Фантастика")
        seed("B", "Книга 2", reviewed=True, genre="Фантастика")
        seed("C", "Книга 3", reviewed=True, genre="Фантастика")
        # жанр выбран -> просим голосование по книге, выбираем «без жанра»,
        # чтобы все 3 книги попали в опрос
        voting.start_poll("genre", -100999, 1, "tg", "Жанр?",
                          [{"text": "Фантастика", "genre": "Фантастика"},
                           {"text": "Детектив", "genre": "Детектив"}])
        voting.finish_poll([1, 0])
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_any"))
        active = voting.get_active()
        poll_id = active["poll_id"]
        # Аню — за Книгу 1 (индекс 0), Олю — за Книгу 2 (индекс 1): ничья 1:1
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": [0],
            "user": {"id": 3, "is_bot": False, "first_name": "Аня"},
        })
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": [1],
            "user": {"id": 1, "is_bot": False, "first_name": "Оля"},
        })
        FakeSession.poll_counts = [1, 1, 0]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        self.assertIsNone(voting.get_result("book")["winner"])
        # кнопка переголосования — в личке админа (плюс отдельное сообщение
        # с сохранением голосов для нового опроса)
        kb_msgs = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"
                   and m.reply_markup]
        all_btns = [b.callback_data for m in kb_msgs
                    for row in m.reply_markup.inline_keyboard for b in row]
        self.assertIn("rerun_book_tie", all_btns)
        self.assertIn("vote_snapshot_save", all_btns)
        btns = [b for row in kb_msgs[-1].reply_markup.inline_keyboard for b in row]
        self.assertEqual([b.callback_data for b in btns], ["vote_snapshot_save"])
        # жмём — голосуем только между лидерами (Книга 1 и Книга 2)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "rerun_book_tie"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 2)  # первый опрос + переголосование
        self.assertEqual(sorted(polls[-1].options), ["A — Книга 1", "B — Книга 2"])

    async def test_book_poll_dedupes_legacy_duplicate_entries(self):
        """Старый дубль в базе не попадает в опрос дважды: остаётся одна карточка."""
        seed("Сергей Тармашев", "Древний. Катастрофа", reviewed=True, genre="Фантастика",
             pages=512)
        conn = storage._connect()
        try:
            conn.execute(
                "INSERT INTO books (author, title, genre, read, reviewed) "
                "VALUES (?, ?, ?, 0, 1)",
                ("Сергей Тармашёв", "Древний: Катастрофа", "Фантастика"),
            )
            conn.commit()
        finally:
            conn.close()
        seed("Другая", "Книга", reviewed=True, genre="Фантастика")
        voting.start_poll("genre", -100999, 1, "tg", "Жанр?",
                          [{"text": "Фантастика", "genre": "Фантастика"},
                           {"text": "Детектив", "genre": "Детектив"}])
        voting.finish_poll([1, 0])
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_genre"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertEqual(sorted(polls[0].options),
                         ["Другая — Книга", "Сергей Тармашев — Древний. Катастрофа"])

    def _last_kb(self):
        kb_msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"
                  and m.reply_markup][-1]
        return [b for row in kb_msg.reply_markup.inline_keyboard for b in row]


class VoteSnapshotFlowTests(unittest.IsolatedAsyncioTestCase):
    """Сохранить голоса опроса и перенести их в новый опрос (кнопки админа)."""

    async def asyncSetUp(self):
        storage.clear_all()
        runtime.bot_admins = {1, 2}
        runtime._member_cache.clear()
        FakeSession.sent = []
        FakeSession.poll_counts = None
        FakeSession.last_poll_options = None
        FakeSession.failed = []
        self.bot = Bot(token=TOKEN, session=FakeSession())
        runtime.bot = self.bot
        self.dp = bot2.dp
        bot2.dp.fsm.storage.storage.clear()

    def _seed_books(self):
        return [
            seed("A", "Фантаст 1", reviewed=True, genre="Фантастика"),
            seed("B", "Фантаст 2", reviewed=True, genre="Фантастика"),
            seed("C", "Детектив 1", reviewed=True, genre="Детектив"),
        ]

    async def _answer(self, poll_id, option_ids, uid, name):
        await feed(self.bot, self.dp, poll_answer={
            "poll_id": poll_id, "option_ids": option_ids,
            "user": {"id": uid, "is_bot": False, "first_name": name},
        })

    def _menu_buttons(self):
        msg = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"
               and m.reply_markup][-1]
        return [b.callback_data for row in msg.reply_markup.inline_keyboard for b in row]

    async def test_save_after_finish_and_import_into_new_genre_poll(self):
        self._seed_books()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        active = voting.get_active()
        await self._answer(active["poll_id"], [0], 3, "Аня")
        await self._answer(active["poll_id"], [1], 2, "Миша")
        FakeSession.poll_counts = [1, 1]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        # после завершения — кнопка сохранения голосов
        kb_btns = [b.callback_data for m in FakeSession.sent
                   if type(m).__name__ == "SendMessage" and m.reply_markup
                   for row in m.reply_markup.inline_keyboard for b in row]
        self.assertIn("vote_snapshot_save", kb_btns)
        FakeSession.sent = []
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_snapshot_save"))
        self.assertTrue(any("Голоса сохранены: 2 отметок от 2" in t
                            for t in texts_of(FakeSession.sent)), texts_of(FakeSession.sent))
        saved = storage.load_poll_snapshot()
        self.assertEqual(saved["owner_id"], 1)
        self.assertEqual(saved["snapshot"]["kind"], "genre")
        # в меню появилась кнопка переноса; у другого админа — нет
        FakeSession.sent = []
        await feed(self.bot, self.dp, message=make_message(1, "Голосование"))
        self.assertIn("vote_import_votes", self._menu_buttons())
        FakeSession.sent = []
        await feed(self.bot, self.dp, message=make_message(2, "Голосование"))
        self.assertNotIn("vote_import_votes", self._menu_buttons())
        # другой админ не может воспользоваться чужим снимком
        FakeSession.sent = []
        await feed(self.bot, self.dp, callback_query=make_callback(2, "vote_import_votes"))
        self.assertTrue(any("Сохранённых голосов нет" in t for t in texts_of(FakeSession.sent)))
        # админ запускает новый опрос с перенесёнными голосами
        FakeSession.sent = []
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_import_votes"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        active = voting.get_active()
        self.assertEqual(active["type"], "genre")
        counts, voters = voting.count_votes(active)
        self.assertEqual(counts, [1, 1])
        self.assertEqual(voters, [["Аня"], ["Миша"]])
        self.assertTrue(any("Перенесено голосов: 2 от 2" in t
                            for t in texts_of(FakeSession.sent)), texts_of(FakeSession.sent))
        # после переноса снимок больше не нужен
        self.assertIsNone(storage.load_poll_snapshot())

    async def test_import_book_poll_remaps_and_keeps_unmatched_option(self):
        books = self._seed_books()
        voting.start_poll("genre", -100999, 1, "tg", "Жанр?",
                          [{"text": "Фантастика", "genre": "Фантастика"},
                           {"text": "Детектив", "genre": "Детектив"}])
        voting.finish_poll([1, 0])  # выбран жанр «Фантастика»
        # старый опрос по книге: варианты в другом порядке + вариант, которого
        # больше нет в списке (книга прочитана), но за него голосовали
        removed = seed("D", "Прочитанная", reviewed=True, genre="Фантастика")
        voting.start_poll("book", -100999, 2, "old", "Какую книгу?", [
            {"text": "D — Прочитанная", "book_id": removed, "author": "D", "title": "Прочитанная"},
            {"text": "B — Фантаст 2", "book_id": books[1], "author": "B", "title": "Фантаст 2"},
            {"text": "A — Фантаст 1", "book_id": books[0], "author": "A", "title": "Фантаст 1"},
        ])
        await self._answer("old", [0, 1], 3, "Аня")
        await self._answer("old", [2], 2, "Миша")
        storage.update_book(removed, read=True)
        # сохраняем голоса активного опроса через меню (кнопка есть, пока он идёт)
        await feed(self.bot, self.dp, message=make_message(1, "Голосование"))
        self.assertIn("vote_snapshot_save", self._menu_buttons())
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_snapshot_save"))
        saved = storage.load_poll_snapshot()
        self.assertEqual(saved["snapshot"]["kind"], "book")
        self.assertTrue(any("Голоса сохранены" in t for t in texts_of(FakeSession.sent)))
        FakeSession.poll_counts = [1, 1, 1]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        # новый опрос с перенесёнными голосами: спрашивает охват, как обычно
        FakeSession.sent = []
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_import_votes"))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendPoll"], [])
        btns = [b.callback_data for m in FakeSession.sent
                if type(m).__name__ == "SendMessage" and m.reply_markup
                for row in m.reply_markup.inline_keyboard for b in row]
        self.assertEqual(btns, ["votebook_genre", "votebook_any"])
        FakeSession.sent = []
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_genre"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        active = voting.get_active()
        # A и B из жанра + несматченный D (за него был голос) в конце
        self.assertEqual(polls[0].options, ["A — Фантаст 1", "B — Фантаст 2", "D — Прочитанная"])
        counts, voters = voting.count_votes(active)
        self.assertEqual(counts, [1, 1, 1])
        self.assertEqual(voters, [["Миша"], ["Аня"], ["Аня"]])
