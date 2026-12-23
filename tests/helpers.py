# -*- coding: utf-8 -*-
"""Общая обвязка оффлайн-тестов: FakeSession и хелперы.

Тестовое окружение (переменные и временная папка) задаётся в tests/_env.py —
он импортируется первым, см. его docstring.
"""
import itertools
import os

from tests import _env

TOKEN = _env.TOKEN
_TMP = _env._TMP

import storage

storage.DB_FILE = os.path.join(_TMP, "bookzone.db")
storage.BOOKS_FILE = os.path.join(_TMP, "books.xlsx")

import bot2  # noqa: F401  (импорт регистрирует хендлеры в роутерах)
import config
import runtime  # noqa: F401  (переэкспорт для тестов)
import settings
import voting

from aiogram.client.session.base import BaseSession
from aiogram.types import Update


class FakeSession(BaseSession):
    """Перехватывает все запросы к Telegram и записывает их."""

    sent = []
    admins = {1: ("creator",), 2: ("administrator",)}
    members = {1, 2, 3}  # 4 — не участник группы
    next_message_id = 1000
    poll_counts = None
    last_poll_options = None
    last_poll_id = None
    closed_threads = set()  # message_thread_id, при отправке в которые Telegram отвечает TOPIC_CLOSED
    failed = []              # запросы, отвергнутые Telegram (в sent не попадают)
    blocked_users = set()    # user_id, которые заблокировали бота в личке
    files = {}               # file_id -> содержимое файла (bytes) для Bot.download

    @classmethod
    def put_file(cls, file_id, data):
        """Регистрирует файл для скачивания ботом (Bot.download по file_id)."""
        cls.files[file_id] = data

    async def close(self):
        pass

    async def stream_content(self, url, **kwargs):
        from aiogram.exceptions import TelegramBadRequest
        file_path = url.rsplit("/", 1)[-1]
        if file_path not in self.files:
            raise TelegramBadRequest(method=object(), message="Bad Request: invalid file_id")
        yield self.files[file_path]

    async def make_request(self, bot, method, timeout=None):
        name = type(method).__name__
        if name in ("SendMessage", "SendPoll") and \
                getattr(method, "message_thread_id", None) in self.closed_threads:
            from aiogram.exceptions import TelegramBadRequest
            self.failed.append(method)
            raise TelegramBadRequest(method=method, message="Bad Request: TOPIC_CLOSED")
        if name == "SendMessage" and method.chat_id in self.blocked_users:
            from aiogram.exceptions import TelegramForbiddenError
            self.failed.append(method)
            raise TelegramForbiddenError(method=method, message="Forbidden: bot was blocked by the user")
        self.sent.append(method)
        if name == "DeleteMessage":
            return True
        if name == "GetMe":
            from aiogram.types import User
            return User(id=bot.id, is_bot=True, first_name="BookBot", username="book_bot")
        if name == "GetChatMember":
            uid = method.user_id
            if config.GROUP_CHAT_ID == -100999 and uid in self.members:
                from aiogram.types import ChatMemberMember, User
                return ChatMemberMember(user=User(id=uid, is_bot=False, first_name="U"))
            from aiogram.types import ChatMemberLeft, User
            return ChatMemberLeft(user=User(id=uid, is_bot=False, first_name="U"))
        if name == "GetChatAdministrators":
            from aiogram.types import ChatMemberOwner, ChatMemberAdministrator, User
            out = []
            for uid, (st,) in self.admins.items():
                user = User(id=uid, is_bot=False, first_name="A%d" % uid)
                if st == "creator":
                    out.append(ChatMemberOwner(user=user, is_anonymous=False))
                else:
                    out.append(ChatMemberAdministrator(user=user, can_be_edited=False, is_anonymous=False,
                                                       can_manage_chat=True, can_delete_messages=True,
                                                       can_manage_video_chats=True, can_restrict_members=True,
                                                       can_promote_members=False, can_change_info=True,
                                                       can_invite_users=True, can_post_messages=False))
            return out
        if name == "SendMessage":
            from aiogram.types import Message
            self.next_message_id += 1
            return Message(message_id=self.next_message_id, date=0,
                           chat={"id": method.chat_id, "type": "private"}, text=method.text)
        if name == "SendPoll":
            from aiogram.types import Message, Poll, PollOption
            self.next_message_id += 1
            poll = Poll(
                id="poll-%d" % self.next_message_id,
                question=method.question,
                options=[PollOption(text=t, voter_count=0) for t in method.options],
                total_voter_count=0,
                is_closed=False,
                is_anonymous=bool(method.is_anonymous),
                type="regular",
                allows_multiple_answers=False,
            )
            self.last_poll_options = list(method.options)
            FakeSession.last_poll_id = poll.id
            return Message(message_id=self.next_message_id, date=0,
                           chat={"id": method.chat_id, "type": "supergroup"},
                           text=method.question, poll=poll)
        if name == "StopPoll":
            from aiogram.types import Poll, PollOption
            active = voting.get_active()
            counts = self.poll_counts if self.poll_counts is not None else [0] * len(active["options"])
            poll = Poll(
                id=str(active.get("poll_id", "p")) if active else "p",
                question=active.get("question", "") if active else "",
                options=[PollOption(text=o["text"], voter_count=c)
                         for o, c in zip(active["options"], counts)] if active else [],
                total_voter_count=sum(counts),
                is_closed=True,
                is_anonymous=False,
                type="regular",
                allows_multiple_answers=False,
            )
            return poll
        if name == "EditMessageText":
            from aiogram.types import Message
            return Message(message_id=method.message_id or 11, date=0,
                           chat={"id": method.chat_id, "type": "private"}, text=method.text)
        if name == "SendDocument":
            from aiogram.types import Message
            self.next_message_id += 1
            return Message(message_id=self.next_message_id, date=0,
                           chat={"id": method.chat_id, "type": "private"}, caption=method.caption)
        if name == "GetFile":
            from aiogram.types import File
            if method.file_id not in self.files:
                from aiogram.exceptions import TelegramBadRequest
                self.failed.append(method)
                raise TelegramBadRequest(method=method, message="Bad Request: invalid file_id")
            return File(file_id=method.file_id, file_unique_id="u-" + method.file_id,
                        file_size=len(self.files[method.file_id]), file_path=method.file_id)
        if name == "AnswerCallbackQuery":
            return True
        if name == "GetUpdates":
            return []
        raise AssertionError("Неожиданный запрос к Telegram: %s" % name)


FakeSession.sent = []


def make_message(user_id, text=None, document=None, file_id="f1", file_size=None, mime_type=None):
    data = {
        "message_id": 10,
        "date": 0,
        "chat": {"id": user_id, "type": "private"},
        "from": {"id": user_id, "is_bot": False, "first_name": "U%d" % user_id},
    }
    if text is not None:
        data["text"] = text
    if document is not None:
        doc = {"file_id": file_id, "file_unique_id": "u1", "file_name": document}
        if file_size is not None:
            doc["file_size"] = file_size
        if mime_type is not None:
            doc["mime_type"] = mime_type
        data["document"] = doc
    return data


_callback_seq = itertools.count(1)


def make_callback(user_id, data, text="x"):
    return {
        "id": "cb%d" % next(_callback_seq),
        "from": {"id": user_id, "is_bot": False, "first_name": "U%d" % user_id},
        "chat_instance": "ci",
        "data": data,
        "message": {"message_id": 11, "date": 0,
                    "chat": {"id": user_id, "type": "private"}, "text": text},
    }


async def feed(bot, dispatcher, **update_body):
    update = Update.model_validate({"update_id": 1, **update_body})
    await dispatcher.feed_update(bot, update)


def seed(author, title, **fields):
    """Добавляет книгу (reviewed=False) и, если нужно, сразу проставляет поля."""
    book_id = storage.add_suggestion(author, title)
    if fields:
        storage.update_book(book_id, **fields)
    return book_id


def set_chosen_genre(genre):
    """Создаёт и завершает голосование по жанру с победителем genre."""
    voting.start_poll(
        "genre", -100999, 1, "test-genre", "Жанр?",
        [{"text": genre, "genre": genre}, {"text": "Другой", "genre": "Другой"}],
    )
    voting.finish_poll([1, 0])


def set_book_of_month(book_id, author, title):
    """Создаёт и завершает голосование по книге с победителем book_id."""
    voting.start_poll(
        "book", -100999, 1, "test-book", "Книга?",
        [
            {"text": f"{author} — {title}", "book_id": book_id, "author": author, "title": title},
            {"text": "Другая — Книга", "book_id": None, "author": "Другая", "title": "Книга"},
        ],
    )
    voting.finish_poll([1, 0])


def set_all_topics(thread_id):
    """Как команда /topic: один топик сразу для голосований и объявлений."""
    for kind in settings.TOPIC_KINDS:
        settings.set_topic(kind, thread_id)


def texts_of(sent):
    out = []
    for m in sent:
        text = getattr(m, "text", None)
        if text:
            out.append(text)
    return out


def make_group_message(user_id, text, thread_id=None, chat_id=-100999):
    data = {
        "message_id": 50,
        "date": 0,
        "chat": {"id": chat_id, "type": "supergroup", "is_forum": True},
        "from": {"id": user_id, "is_bot": False, "first_name": "U%d" % user_id},
        "text": text,
    }
    if thread_id is not None:
        data["message_thread_id"] = thread_id
        data["is_topic_message"] = True
    return data
