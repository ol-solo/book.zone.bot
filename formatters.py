# -*- coding: utf-8 -*-
"""Форматирование текстов для карточек книг, опросов и итогов голосований.

Вынесено из bot2.py: функции чистые (str/словари на входе) и легко тестируются
без Telegram.
"""
from datetime import date

from utils import norm  # noqa: F401  (реэкспорт для хендлеров и тестов)

_MONTHS_PREPOSITIONAL = [
    "январе", "феврале", "марте", "апреле", "мае", "июне",
    "июле", "августе", "сентябре", "октябре", "ноябре", "декабре",
]


def next_month_name() -> str:
    today = date.today()
    month = today.month + 1 if today.month < 12 else 1
    return _MONTHS_PREPOSITIONAL[month - 1]


def plural_votes(n: int) -> str:
    if n % 10 == 1 and n % 100 != 11:
        return "голос"
    if 2 <= n % 10 <= 4 and not 12 <= n % 100 <= 14:
        return "голоса"
    return "голосов"



def book_button_text(row, max_len: int = 60) -> str:
    author = str(row.get("author", "") or "").strip()
    title = str(row.get("title", "") or "").strip()
    text = f"{author} — {title}" if author else title
    return text if len(text) <= max_len else text[:max_len - 1].rstrip() + "…"


def book_option_text(author, title, max_len: int = 100) -> str:
    text = f"{author} — {title}" if author else str(title)
    return text if len(text) <= max_len else text[:max_len - 1].rstrip() + "…"


# Предел Telegram на длину текста сообщения (с запасом на служебные строки).
MESSAGE_LIMIT = 4096
DESCRIPTION_MAX = 600


def clip(text, max_len: int) -> str:
    """Обрезает текст до max_len символов, добавляя многоточие."""
    text = str(text or "")
    if len(text) <= max_len:
        return text
    return text[:max_len - 1].rstrip() + "…"


def format_book_card(row, description_max: int = DESCRIPTION_MAX) -> str:
    """Карточка книги для показа из списков библиотеки."""
    author = str(row.get("author", "") or "").strip()
    title = str(row.get("title", "") or "").strip()
    country = str(row.get("country", "") or "").strip()
    genre = str(row.get("genre", "") or "").strip()
    pages = row.get("pages", 0) or 0
    description = clip(str(row.get("description", "") or "").strip(), description_max)
    link = str(row.get("link", "") or "").strip()
    suggested_by = str(row.get("suggested_by", "") or "").strip()
    lines = [
        f"📘 {title or '—'}",
        f"✍️ {author or '—'}",
        f"🌍 {country or '—'}",
        f"🎭 {genre or '—'}",
        f"🔢 {pages or '—'}" + (" стр." if pages else ""),
        f"📝 {description or '—'}",
        f"🔗 {link or '—'}",
    ]
    if suggested_by:
        lines.append(f"💡 Предложил(а): {suggested_by}")
    return "\n".join(lines)


PAGE_SIZE = 8


def page_slice(items, page: int, page_size: int = PAGE_SIZE):
    """Возвращает (элементы страницы, номер страницы, всего страниц).

    page — с 0; выход за границы обрезается.
    """
    items = list(items)
    total = max(1, (len(items) + page_size - 1) // page_size)
    page = max(0, min(int(page), total - 1))
    start = page * page_size
    return items[start:start + page_size], page, total


def _winner_votes(result):
    """Голоса победителя (или максимум при ничье) — для кратких итогов."""
    counts = result.get("counts") or []
    winner = result.get("winner")
    if winner is not None and 0 <= winner < len(counts):
        return counts[winner]
    return max(counts) if counts else 0


def format_results(result, details: bool = False) -> str:
    """Краткие итоги голосования: только победитель и число его голосов.

    details=True — полная раскладка по вариантам с именами проголосовавших
    (для «Просмотра результатов» в личке админа).
    """
    kind = result.get("type")
    title = "Голосование по жанру" if kind == "genre" else "Голосование по книге месяца"
    options = result.get("options") or []
    counts = result.get("counts") or []
    voters = result.get("voters") or []
    lines = [f"📊 {title} — итоги:"]
    if details:
        for i, opt in enumerate(options):
            c = counts[i] if i < len(counts) else 0
            names = voters[i] if i < len(voters) else []
            line = f"• {opt.get('text', '')} — {c} {plural_votes(c)}"
            if names:
                line += f" ({', '.join(names)})"
            lines.append(line)
    winner = result.get("winner")
    if winner is not None and winner < len(options):
        opt = options[winner]
        votes = _winner_votes(result)
        votes_text = f" — {votes} {plural_votes(votes)}" if not details else ""
        if kind == "genre":
            lines.append(f"🏆 Победил жанр: {opt.get('genre') or opt.get('text', '')}{votes_text}")
        else:
            lines.append(f"🏆 Книга месяца: {opt.get('author', '')} — {opt.get('title', '')}{votes_text}")
    elif any(counts):
        top = max(counts)
        leaders = [options[i].get("text", "") for i, c in enumerate(counts) if c == top and top > 0]
        if kind == "genre":
            lines.append(f"🤝 Ничья: {', '.join(leaders)} — учитываем оба жанра при выборе книг.")
        else:
            lines.append(f"🤝 Ничья: {', '.join(leaders)} — можно переголосовать между лидерами.")
    else:
        lines.append("😕 Никто не проголосовал.")
    return "\n".join(lines)
