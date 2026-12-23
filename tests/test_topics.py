# -*- coding: utf-8 -*-
"""Топики форума: команда /topic, настройка в личке, закрытые топики."""
import unittest

from tests.helpers import (  # noqa: F401
    TOKEN, FakeSession, bot2, feed, make_callback, make_group_message, make_message,
    runtime, seed, set_all_topics, set_book_of_month, storage, texts_of,
)
from bot_handlers import topics as topics_handlers
from bot_handlers.common import target_thread_id
from bot_handlers.topics import parse_topic_input
import settings
import voting
from texts import VOTING_MENU_TEXT
from aiogram import Bot


class TopicTests(unittest.IsolatedAsyncioTestCase):
    """Привязка опросов (жанр и книга месяца) и объявления книги месяца к топикам форума."""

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
        bot2.dp.fsm.storage.storage.clear()
        await runtime.refresh_bot_admins()

    def _seed(self):
        seed("A", "Фантаст 1", reviewed=True, genre="Фантастика")
        seed("B", "Детектив 1", reviewed=True, genre="Детектив")

    async def test_default_no_thread_id(self):
        self._seed()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        polls = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"]
        self.assertEqual(len(polls), 1)
        self.assertIsNone(polls[0].message_thread_id)
        self.assertIsNone(voting.get_active().get("thread_id"))

    async def test_topic_command_sets_atomic_thread(self):
        # /topic в топике 42 от админа группы
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic", thread_id=42))
        self.assertEqual(settings.get_topic("voting"), 42)
        self.assertEqual(settings.get_topic("announce"), 42)
        reply = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("топик 42", reply.text)
        self.assertEqual(reply.chat_id, -100999)
        self.assertEqual(reply.message_thread_id, 42)

        # теперь опрос уходит в этот топик
        self._seed()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        poll = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"][0]
        self.assertEqual(poll.message_thread_id, 42)
        self.assertEqual(voting.get_active()["thread_id"], 42)

        # и итоги — в тот же топик, где был опрос
        FakeSession.poll_counts = [2, 0]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999
                      and "итоги" in (m.text or "")]
        self.assertEqual(len(group_msgs), 1)
        self.assertEqual(group_msgs[0].message_thread_id, 42)

    async def test_topic_off_goes_to_general(self):
        set_all_topics(7)
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic off", thread_id=7))
        self.assertIsNone(settings.get_topic("voting"))
        self.assertIsNone(settings.get_topic("announce"))
        self._seed()
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        poll = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"][0]
        self.assertIsNone(poll.message_thread_id)

    async def test_topic_in_general_clears_thread(self):
        set_all_topics(9)
        # сообщение в General: без message_thread_id/is_topic_message
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic"))
        self.assertIsNone(settings.get_topic("voting"))

    async def test_topic_manual_id_and_status(self):
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic 123"))
        self.assertEqual(settings.get_topic("voting"), 123)
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic status"))
        reply = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("топик 123", reply.text)

    async def test_topic_command_only_for_admins(self):
        await feed(self.bot, self.dp, message=make_group_message(3, "/topic", thread_id=42))
        self.assertIsNone(settings.get_topic("voting"))
        self.assertEqual([m for m in FakeSession.sent if type(m).__name__ == "SendMessage"], [])

    async def test_topic_command_ignored_in_private_and_other_chats(self):
        await feed(self.bot, self.dp, message=make_message(1, "/topic"))
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic", thread_id=42, chat_id=-100111))
        self.assertIsNone(settings.get_topic("voting"))

    async def test_announce_goes_to_topic(self):
        set_all_topics(55)
        seed("Фрэнк Герберт", "Дюна", reviewed=True)
        set_book_of_month(1, "Фрэнк Герберт", "Дюна")
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_announce"))
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999]
        self.assertEqual(len(group_msgs), 1)
        self.assertEqual(group_msgs[0].message_thread_id, 55)
        self.assertIn("Книга месяца: Фрэнк Герберт — Дюна", group_msgs[0].text)
        self.assertIn("топик 55", texts_of(FakeSession.sent)[-1])

    async def test_settings_roundtrip(self):
        # пока топик не настроен, берётся default (GROUP_THREAD_ID из .env)
        self.assertIsNone(settings.get_topic("voting"))
        self.assertEqual(settings.get_topic("voting", 99), 99)
        settings.set_topic("voting", 3)
        self.assertEqual(settings.get_topic("voting"), 3)
        self.assertEqual(settings.get_topic("voting", 99), 3)
        # «общий чат» — явная настройка и перекрывает default
        settings.set_topic("voting", 0)
        self.assertIsNone(settings.get_topic("voting"))
        self.assertIsNone(settings.get_topic("voting", 99))
        settings.set_topic("voting", None)
        self.assertIsNone(settings.get_topic("voting"))

    async def test_separate_topics_for_voting_and_announce(self):
        self._seed()
        settings.set_topic("voting", 11)
        settings.set_topic("announce", 22)
        self.assertEqual(target_thread_id("voting"), 11)
        self.assertEqual(target_thread_id("announce"), 22)

        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        poll = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"][0]
        self.assertEqual(poll.message_thread_id, 11)

        # объявление — в свой топик, голосование остаётся в своём
        seed("Фрэнк Герберт", "Дюна", reviewed=True)
        set_book_of_month(1, "Фрэнк Герберт", "Дюна")
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_announce"))
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999
                      and "Книга месяца" in (m.text or "")]
        self.assertEqual(len(group_msgs), 1)
        self.assertEqual(group_msgs[0].message_thread_id, 22)

    async def test_topic_command_in_closed_topic_replies_to_admin_in_private(self):
        FakeSession.closed_threads = {42}
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic", thread_id=42))
        # в закрытый топик настройку не сохраняем
        self.assertIsNone(settings.get_topic("voting"))
        # в группу (общий чат) ничего не пишем
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999]
        self.assertEqual(group_msgs, [])
        # ошибка ушла админу (id 1) в личку
        dm = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"]
        self.assertEqual(len(dm), 1)
        self.assertEqual(dm[0].chat_id, 1)
        self.assertIsNone(dm[0].message_thread_id)
        self.assertIn("в топике 42 не выполнена", dm[0].text)
        self.assertIn("Настройки не изменились", dm[0].text)

    async def test_topic_command_in_closed_topic_falls_back_to_group_when_dm_blocked(self):
        FakeSession.closed_threads = {42}
        FakeSession.blocked_users = {1}  # админ заблокировал личку бота
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic", thread_id=42))
        self.assertIsNone(settings.get_topic("voting"))
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999]
        self.assertEqual(len(group_msgs), 1)
        self.assertIsNone(group_msgs[0].message_thread_id)  # запасной вариант — общий чат
        self.assertIn("в топике 42 не выполнена", group_msgs[0].text)

    async def test_topic_off_in_closed_topic_replies_to_admin_in_private(self):
        FakeSession.closed_threads = {42}
        set_all_topics(42)
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic off", thread_id=42))
        self.assertIsNone(settings.get_topic("voting"))
        group_msgs = [m for m in FakeSession.sent
                      if type(m).__name__ == "SendMessage" and m.chat_id == -100999]
        self.assertEqual(group_msgs, [])
        dm = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.chat_id == 1]
        self.assertEqual(len(dm), 1)
        self.assertIn("общий чат (General)", dm[0].text)

    async def test_topic_command_in_closed_topic_status_replies_to_admin_in_private(self):
        FakeSession.closed_threads = {42}
        settings.set_topic("voting", 7)
        await feed(self.bot, self.dp, message=make_group_message(1, "/topic status", thread_id=42))
        self.assertEqual(settings.get_topic("voting"), 7)
        dm = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage" and m.chat_id == 1]
        self.assertEqual(len(dm), 1)
        self.assertIn("в топике 42 не получилось", dm[0].text)
        self.assertIn("опросы (жанр и книга месяца) идут в топик 7", dm[0].text)

    async def test_poll_into_closed_topic_offers_general_chat(self):
        self._seed()
        FakeSession.closed_threads = {42}
        settings.set_topic("voting", 42)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        self.assertIsNone(voting.get_active())
        last = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("топик 42", last.text)
        self.assertIn("TOPIC_CLOSED", last.text)
        datas = [b.callback_data for row in last.reply_markup.inline_keyboard for b in row]
        self.assertIn("topics_pick_voting_0", datas)
        # кнопка «слать в общий чат» переключает настройку (опрос сам не перезапускается)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_pick_voting_0", last.text))
        self.assertIsNone(settings.get_topic("voting"))
        self.assertIsNone(voting.get_active())
        confirm = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        self.assertIn("общий чат (General)", confirm.text)
        # и теперь голосование уходит в General
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        poll = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"][0]
        self.assertIsNone(poll.message_thread_id)
        self.assertIsNotNone(voting.get_active())

    async def test_announce_into_closed_topic_offers_general_chat(self):
        FakeSession.closed_threads = {55}
        settings.set_topic("announce", 55)
        seed("Фрэнк Герберт", "Дюна", reviewed=True)
        set_book_of_month(1, "Фрэнк Герберт", "Дюна")
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_announce"))
        # попытка в закрытый топик не прошла, в группе ничего не появилось
        self.assertEqual([type(m).__name__ for m in FakeSession.failed], ["SendMessage"])
        self.assertEqual([m for m in FakeSession.sent
                          if type(m).__name__ == "SendMessage" and m.chat_id == -100999], [])
        last = [m for m in FakeSession.sent if type(m).__name__ == "SendMessage"][-1]
        self.assertIn("топик 55", last.text)
        datas = [b.callback_data for row in last.reply_markup.inline_keyboard for b in row]
        self.assertIn("topics_pick_announce_0", datas)

    async def test_seen_topics_remembered_from_group_messages(self):
        await feed(self.bot, self.dp, message=make_group_message(3, "привет", thread_id=77))
        await feed(self.bot, self.dp, message=make_group_message(3, "в General"))
        await feed(self.bot, self.dp, message=make_group_message(3, "чужой чат", thread_id=88, chat_id=-100111))
        self.assertEqual(list(settings.seen_topics()), [77])

    async def test_topics_menu_in_private_chat(self):
        await feed(self.bot, self.dp, message=make_message(1, "Голосование"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_menu"))
        # сообщение меню уже с текстом — бот редактирует его (EditMessageText)
        edits = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"]
        self.assertEqual(len(edits), 1)
        self.assertIn("общий чат (General)", edits[0].text)
        labels = [b.text for row in edits[0].reply_markup.inline_keyboard for b in row]
        self.assertIn("🗳 Топик для опросов (жанр и книга месяца)", labels)
        self.assertIn("📣 Топик для объявления книги месяца", labels)
        self.assertIn("🧪 Проверить опросы", labels)
        self.assertIn("🧪 Проверить объявление", labels)
        datas = [b.callback_data for row in edits[0].reply_markup.inline_keyboard for b in row]
        self.assertEqual(datas, [
            "topics_kind_voting", "topics_kind_announce",
            "topics_test_voting", "topics_test_announce", "vote_menu"])
        self.assertEqual(edits[0].chat_id, 1)  # личка админа

        # «← Назад» возвращает меню голосования со всеми шестью кнопками
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_menu", edits[0].text))
        back = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        self.assertEqual(back.text, VOTING_MENU_TEXT)
        self.assertEqual(len([b for row in back.reply_markup.inline_keyboard for b in row]), 6)

    async def test_manual_topic_input_in_private_chat(self):
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_manual_voting"))
        await feed(self.bot, self.dp, message=make_message(1, "abc"))
        self.assertTrue(any("Нужно число" in t for t in texts_of(FakeSession.sent)))
        await feed(self.bot, self.dp, message=make_message(1, "321"))
        self.assertEqual(target_thread_id("voting"), 321)
        self.assertIsNone(target_thread_id("announce"))
        self.assertTrue(any("топик 321" in t for t in texts_of(FakeSession.sent)))

        # «общий» возвращает в General
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_manual_announce"))
        await feed(self.bot, self.dp, message=make_message(1, "общий"))
        self.assertIsNone(target_thread_id("announce"))

    async def test_manual_topic_input_requires_admin(self):
        await feed(self.bot, self.dp, message=make_message(1, "321"))
        self.assertIsNone(target_thread_id("voting"))

    async def test_test_topic_success_deletes_probe(self):
        settings.set_topic("voting", 42)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_test_voting"))
        names = [type(m).__name__ for m in FakeSession.sent]
        self.assertIn("DeleteMessage", names)
        self.assertTrue(any("Проверка пройдена" in t for t in texts_of(FakeSession.sent)))

    async def test_test_topic_closed_offers_switch(self):
        FakeSession.closed_threads = {3}
        settings.set_topic("voting", 3)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_test_voting", "x"))
        self.assertTrue(any("недоступен" in t for t in texts_of(FakeSession.sent)))

    def test_parse_topic_input_variants(self):
        self.assertIsNone(parse_topic_input("общий"))
        self.assertIsNone(parse_topic_input("0"))
        self.assertEqual(parse_topic_input("42"), 42)
        with self.assertRaises(ValueError):
            parse_topic_input("topic_xyz")

    def test_private_topic_picker_text_and_kb(self):
        settings.remember_topic(3)
        text = topics_handlers._topics_picker_text("announce")
        self.assertIn("Скопировать ссылку", text)
        datas = [b.callback_data for row in topics_handlers._topics_picker_kb("voting").inline_keyboard for b in row]
        self.assertEqual(datas, ["topics_pick_voting_3", "topics_pick_voting_0",
                                 "topics_manual_voting", "topics_menu"])
        labels = [b.text for row in topics_handlers._topics_picker_kb("voting").inline_keyboard for b in row]
        self.assertIn("💬 Общий чат (General)", labels)
        self.assertIn("Топик 3", labels)

    async def test_topics_kind_screen_in_private_chat(self):
        settings.remember_topic(3)
        settings.set_topic("voting", 42)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_kind_voting", topics_handlers._topics_text()))
        edit = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        self.assertIn("сейчас: топик 42", edit.text)
        self.assertIn("Скопировать ссылку", edit.text)
        labels = [b.text for row in edit.reply_markup.inline_keyboard for b in row]
        self.assertIn("Топик 3", labels)
        # выбор топика сохраняет его для опросов и не трогает объявления
        await feed(self.bot, self.dp, callback_query=make_callback(1, "topics_pick_voting_3", edit.text))
        self.assertEqual(target_thread_id("voting"), 3)
        self.assertIsNone(target_thread_id("announce"))
        confirm = [m for m in FakeSession.sent if type(m).__name__ == "EditMessageText"][-1]
        self.assertIn("Опросы (жанр и книга месяца) и их итоги теперь идут в топик 3", confirm.text)

    async def test_both_polls_go_to_voting_topic(self):
        # опрос по жанру и опрос по книге месяца идут в один и тот же топик опросов
        self._seed()
        settings.set_topic("voting", 11)
        settings.set_topic("announce", 22)
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_genre"))
        genre_poll = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"][-1]
        self.assertEqual(genre_poll.message_thread_id, 11)
        FakeSession.poll_counts = [2, 0]
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_finish"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "vote_book"))
        await feed(self.bot, self.dp, callback_query=make_callback(1, "votebook_genre"))
        book_poll = [m for m in FakeSession.sent if type(m).__name__ == "SendPoll"][-1]
        self.assertEqual(book_poll.message_thread_id, 11)
