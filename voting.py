# -*- coding: utf-8 -*-
"""Голосования книжного клуба в SQLite (bookzone.db).

Таблицы (см. storage.py):
  polls        — все голосования: активное (status='active'), завершённые
                 ('finished', с winner_idx) и отменённые/удалённые ('cancelled')
  poll_options — варианты ответа; votes — итоговые счётчики после завершения
  poll_votes   — голоса участников активного опроса (а также последние
                 известные голоса завершённого, пока их счётчики совпадают)

Выбранный жанр и книга месяца не дублируются отдельным полем: это победители
последнего завершённого голосования по жанру/книге (get_chosen_genre,
get_book_of_month), поэтому не могут разойтись с историей голосований.
"""
import storage


def _connect():
    return storage._connect()


def _option_dicts(conn, poll_db_id, kind):
    rows = conn.execute(
        "SELECT * FROM poll_options WHERE poll_id = ? ORDER BY idx", (poll_db_id,)
    ).fetchall()
    out = []
    for r in rows:
        if kind == "genre":
            out.append({"text": r["text"], "genre": r["genre"]})
        else:
            out.append({
                "text": r["text"],
                "book_id": r["book_id"],
                "author": r["author"],
                "title": r["title"],
            })
    return out


def _poll_dict(conn, row):
    poll_db_id = row["id"]
    options = _option_dicts(conn, poll_db_id, row["kind"])
    votes = {}
    for v in conn.execute(
        "SELECT user_id, option_idx, user_name FROM poll_votes WHERE poll_id = ? "
        "ORDER BY user_id, option_idx", (poll_db_id,)
    ).fetchall():
        entry = votes.setdefault(str(v["user_id"]),
                                 {"option_id": None, "option_ids": [], "name": v["user_name"] or ""})
        idx = int(v["option_idx"])
        entry["option_ids"].append(idx)
        if entry["option_id"] is None:
            entry["option_id"] = idx
    return {
        "id": poll_db_id,
        "type": row["kind"],
        "chat_id": row["chat_id"],
        "message_id": row["message_id"],
        "poll_id": row["poll_id"],
        "question": row["question"],
        "options": options,
        "votes": votes,
        "thread_id": row["thread_id"],
        "created_at": row["created_at"],
    }


def _result_dict(conn, row):
    poll_db_id = row["id"]
    options = _option_dicts(conn, poll_db_id, row["kind"])
    counts = [
        int(r["votes"]) for r in conn.execute(
            "SELECT votes FROM poll_options WHERE poll_id = ? ORDER BY idx", (poll_db_id,)
        ).fetchall()
    ]
    voters = [[] for _ in counts]
    vote_rows = conn.execute(
        "SELECT user_id, option_idx, user_name FROM poll_votes WHERE poll_id = ? ORDER BY rowid",
        (poll_db_id,),
    ).fetchall()
    # имена показываем, только если сохранённые голоса сходятся со счётчиками
    if sum(counts) == len(vote_rows):
        for v in vote_rows:
            idx = int(v["option_idx"])
            if 0 <= idx < len(voters):
                voters[idx].append(v["user_name"] or str(v["user_id"]))
    leaders = []
    if counts and max(counts) > 0:
        top = max(counts)
        leaders = [i for i, c in enumerate(counts) if c == top]
    return {
        "type": row["kind"],
        "question": row["question"],
        "options": options,
        "counts": counts,
        "voters": voters,
        "winner": row["winner_idx"],
        "leaders": leaders,  # индексы вариантов с максимумом голосов (серия при ничье)
        "thread_id": row["thread_id"],
        "finished_at": row["finished_at"],
    }


def _active_row(conn):
    return conn.execute(
        "SELECT * FROM polls WHERE status = 'active' ORDER BY id DESC LIMIT 1"
    ).fetchone()


def get_active():
    conn = _connect()
    try:
        row = _active_row(conn)
        return _poll_dict(conn, row) if row is not None else None
    finally:
        conn.close()


def clear_active():
    """Удаляет активное голосование, не записывая результат."""
    conn = _connect()
    try:
        conn.execute(
            "DELETE FROM polls WHERE status = 'active'"
        )  # варианты и голоса удаляются каскадно (PRAGMA foreign_keys=ON)
        conn.commit()
    finally:
        conn.close()


def start_poll(kind, chat_id, message_id, poll_id, question, options, thread_id=None):
    """Сохраняет созданный опрос как активный.

    options — список словарей; у каждого обязателен "text", остальные поля
    (genre / book_id / author / title) используются при завершении.
    thread_id — топик форума, где размещён опрос (None — общий чат).
    """
    conn = _connect()
    try:
        cur = conn.execute(
            "INSERT INTO polls (kind, chat_id, message_id, poll_id, question, thread_id, "
            "status, created_at) VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
            (kind, chat_id, message_id, str(poll_id), question, thread_id, storage._now()),
        )
        poll_db_id = cur.lastrowid
        for idx, opt in enumerate(options):
            conn.execute(
                "INSERT INTO poll_options (poll_id, idx, text, genre, book_id, author, title) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    poll_db_id,
                    idx,
                    str(opt.get("text", "")),
                    str(opt.get("genre", "") or ""),
                    opt.get("book_id"),
                    str(opt.get("author", "") or ""),
                    str(opt.get("title", "") or ""),
                ),
            )
        conn.commit()
        row = conn.execute("SELECT * FROM polls WHERE id = ?", (poll_db_id,)).fetchone()
        return _poll_dict(conn, row)
    finally:
        conn.close()


def record_vote(poll_id, user_id, option_ids, name=""):
    """Запоминает голос (один или несколько вариантов) или отзыв, если пусто.

    option_ids — список индексов вариантов (Telegram присылает его в PollAnswer;
    при мультивыборе там несколько индексов). Прошлый голос пользователя
    заменяется целиком.
    """
    conn = _connect()
    try:
        row = _active_row(conn)
        if row is None or str(row["poll_id"]) != str(poll_id):
            return False
        poll_db_id = row["id"]
        uidx = int(user_id)
        if option_ids:
            n = conn.execute(
                "SELECT COUNT(*) AS n FROM poll_options WHERE poll_id = ?", (poll_db_id,)
            ).fetchone()["n"]
            idxs = []
            for raw in option_ids:
                try:
                    idx = int(raw)
                except (TypeError, ValueError):
                    return False
                if not (0 <= idx < n):
                    return False
                if idx not in idxs:
                    idxs.append(idx)
            conn.execute(
                "DELETE FROM poll_votes WHERE poll_id = ? AND user_id = ?", (poll_db_id, uidx)
            )
            for idx in idxs:
                conn.execute(
                    "INSERT OR REPLACE INTO poll_votes (poll_id, user_id, option_idx, user_name) "
                    "VALUES (?, ?, ?, ?)",
                    (poll_db_id, uidx, idx, name or ""),
                )
        else:
            conn.execute(
                "DELETE FROM poll_votes WHERE poll_id = ? AND user_id = ?", (poll_db_id, uidx)
            )
        conn.commit()
        return True
    finally:
        conn.close()


def count_votes(poll):
    """Возвращает (counts, voters) по сохранённым ответам участников активного опроса."""
    options = poll.get("options") or []
    counts = [0] * len(options)
    voters = [[] for _ in counts]
    poll_db_id = poll.get("id")
    if poll_db_id is not None:
        conn = _connect()
        try:
            rows = conn.execute(
                "SELECT user_id, option_idx, user_name FROM poll_votes WHERE poll_id = ? "
                "ORDER BY rowid",
                (poll_db_id,),
            ).fetchall()
        finally:
            conn.close()
        for v in rows:
            idx = int(v["option_idx"])
            if 0 <= idx < len(counts):
                counts[idx] += 1
                voters[idx].append(v["user_name"] or str(v["user_id"]))
        return counts, voters
    # запасной вариант для словаря «в старом формате» без id
    for uid, v in (poll.get("votes") or {}).items():
        oid = v.get("option_id")
        if isinstance(oid, int) and 0 <= oid < len(counts):
            counts[oid] += 1
            voters[oid].append(v.get("name") or str(uid))
    return counts, voters


def finish_poll(counts):
    """Завершает активный опрос: сохраняет результат и выбирает победителя.

    counts — число голосов по вариантам (обычно из StopPoll). Если сумма из
    StopPoll не совпадает с сохранёнными голосами участников, имена
    проголосовавших в итогах не показываются (счётчики могли разойтись).
    Возвращает сохранённый результат или None, если активного опроса нет.
    """
    conn = _connect()
    try:
        row = _active_row(conn)
        if row is None:
            return None
        poll_db_id = row["id"]
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM poll_options WHERE poll_id = ?", (poll_db_id,)
        ).fetchone()["n"]
        counts = [int(c) if c else 0 for c in (counts or [])]
        counts = (counts + [0] * n)[:n]

        stored_total = conn.execute(
            "SELECT COUNT(*) AS n FROM poll_votes WHERE poll_id = ?", (poll_db_id,)
        ).fetchone()["n"]
        if sum(counts) != stored_total:
            conn.execute("DELETE FROM poll_votes WHERE poll_id = ?", (poll_db_id,))

        winner = None
        if n and max(counts) > 0:
            top = max(counts)
            leaders = [i for i, c in enumerate(counts) if c == top]
            if len(leaders) == 1:
                winner = leaders[0]

        now = storage._now()
        conn.execute(
            "UPDATE polls SET status = 'finished', winner_idx = ?, finished_at = ? WHERE id = ?",
            (winner, now, poll_db_id),
        )
        for idx, c in enumerate(counts):
            conn.execute(
                "UPDATE poll_options SET votes = ? WHERE poll_id = ? AND idx = ?",
                (c, poll_db_id, idx),
            )
        conn.commit()
        row = conn.execute("SELECT * FROM polls WHERE id = ?", (poll_db_id,)).fetchone()
        return _result_dict(conn, row)
    finally:
        conn.close()


def _replace_votes(conn, poll_db_id, votes):
    """Заменяет голоса опроса набором [(user_id, user_name, [option_idx, ...])]."""
    conn.execute("DELETE FROM poll_votes WHERE poll_id = ?", (poll_db_id,))
    saved = 0
    for user_id, user_name, option_ids in votes:
        uid = int(user_id)
        idxs = []
        for raw in option_ids:
            idx = int(raw)
            if idx not in idxs:
                idxs.append(idx)
        for idx in idxs:
            conn.execute(
                "INSERT OR REPLACE INTO poll_votes (poll_id, user_id, option_idx, user_name) "
                "VALUES (?, ?, ?, ?)",
                (poll_db_id, uid, idx, str(user_name or "")),
            )
            saved += 1
    return saved


def _snapshot_from_poll(poll):
    votes = []
    for uid, entry in (poll.get("votes") or {}).items():
        idxs = sorted(set(entry.get("option_ids") or []))
        if idxs:
            votes.append({
                "user_id": int(uid),
                "user_name": entry.get("name") or "",
                "option_ids": idxs,
            })
    return {
        "kind": poll.get("type", ""),
        "question": poll.get("question", ""),
        "options": poll.get("options") or [],
        "votes": votes,
    }


def export_votes():
    """Снимок голосов активного опроса для переноса в новый опрос.

    Возвращает None, если активного опроса нет, иначе словарь:
    {kind, question, options: [{text, book_id, author, title, ...}],
     votes: [{user_id, user_name, option_ids: [idx, ...]}]}.
    option_ids — индексы вариантов старого опроса как есть.
    """
    conn = _connect()
    try:
        row = _active_row(conn)
        if row is None:
            return None
        poll = _poll_dict(conn, row)
    finally:
        conn.close()
    return _snapshot_from_poll(poll)


def export_last_finished(kind=None):
    """Снимок голосов последнего завершённого опроса (kind — 'genre'/'book' или None).

    Нужен, чтобы сохранить голоса, когда опрос уже завершён (кнопка «Завершить»).
    Если имена не сохранились (счётчики из StopPoll разошлись), остаются только
    счётчики — тогда переносятся обезличенные голоса участников-заглушек.
    """
    conn = _connect()
    try:
        if kind:
            row = conn.execute(
                "SELECT * FROM polls WHERE kind = ? AND status = 'finished' "
                "ORDER BY finished_at DESC, id DESC LIMIT 1", (kind,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM polls WHERE status = 'finished' "
                "ORDER BY finished_at DESC, id DESC LIMIT 1"
            ).fetchone()
        if row is None:
            return None
        poll = _poll_dict(conn, row)
        snapshot = _snapshot_from_poll(poll)
        if not snapshot["votes"]:
            # голоса удалены при завершении (счётчики не сошлись) — берём счётчики
            counts = [
                int(r["votes"]) for r in conn.execute(
                    "SELECT votes FROM poll_options WHERE poll_id = ? ORDER BY idx", (row["id"],)
                ).fetchall()
            ]
            votes = []
            for idx, c in enumerate(counts):
                for n in range(c):
                    votes.append({
                        "user_id": -(idx * 1000 + n + 1),  # уникальный обезличенный id
                        "user_name": "",
                        "option_ids": [idx],
                    })
            snapshot["votes"] = votes
    finally:
        conn.close()
    return snapshot



def remap_votes(snapshot, option_map):
    """Переносит голоса снимка на варианты нового опроса.

    option_map — {старый_idx: новый_idx или None}; голоса за вариант,
    которого нет в новом опросе (None), отбрасываются. Возвращает
    [{user_id, user_name, option_ids: [новый_idx, ...]}].
    """
    out = []
    for vote in (snapshot or {}).get("votes") or []:
        mapped = []
        for old_idx in vote.get("option_ids") or []:
            new_idx = option_map.get(int(old_idx))
            if new_idx is not None and new_idx not in mapped:
                mapped.append(new_idx)
        if mapped:
            out.append({
                "user_id": vote.get("user_id"),
                "user_name": vote.get("user_name") or "",
                "option_ids": mapped,
            })
    return out


def import_votes(votes):
    """Записывает голоса в активный опрос. votes — [{user_id, user_name, option_ids}].

    Возвращает (saved, users) — сколько отметок и уникальных участников
    записано; None, если активного опроса нет.
    """
    conn = _connect()
    try:
        row = _active_row(conn)
        if row is None:
            return None
        poll_db_id = row["id"]
        n = conn.execute(
            "SELECT COUNT(*) AS n FROM poll_options WHERE poll_id = ?", (poll_db_id,)
        ).fetchone()["n"]
        clean = []
        for vote in votes or []:
            idxs = []
            for raw in vote.get("option_ids") or []:
                try:
                    idx = int(raw)
                except (TypeError, ValueError):
                    continue
                if 0 <= idx < n and idx not in idxs:
                    idxs.append(idx)
            if idxs:
                clean.append((int(vote["user_id"]), vote.get("user_name") or "", idxs))
        saved = _replace_votes(conn, poll_db_id, clean)
        conn.commit()
        return saved, len(clean)
    finally:
        conn.close()


def get_result(kind):
    """Итоги последнего завершённого голосования по типу (genre/book) или None."""
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM polls WHERE kind = ? AND status = 'finished' "
            "ORDER BY finished_at DESC, id DESC LIMIT 1",
            (kind,),
        ).fetchone()
        return _result_dict(conn, row) if row is not None else None
    finally:
        conn.close()


def get_chosen_genres():
    """Жанры-победители последнего голосования по жанру (список).

    Обычно один жанр. При ничьей (winner не задан, но есть лидеры) — все
    жанры-лидеры: их применяем вместе при выборе книг. Пустой список — жанр
    ещё не выбран (или никто не голосовал).
    """
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT * FROM polls WHERE kind = 'genre' AND status = 'finished' "
            "ORDER BY finished_at DESC, id DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return []
        res = _result_dict(conn, row)
    finally:
        conn.close()
    options = res.get("options") or []
    counts = res.get("counts") or []
    winner = res.get("winner")
    if winner is not None and 0 <= winner < len(options):
        idxs = [winner]
    else:
        # ничья — берём всех лидеров (если голоса были)
        idxs = res.get("leaders") or []
    out = []
    for i in idxs:
        opt = options[i] if 0 <= i < len(options) else None
        if not opt:
            continue
        genre = (opt.get("genre") or opt.get("text") or "").strip()
        if genre and genre not in out:
            out.append(genre)
    return out


def get_chosen_genre():
    """Жанр — первый победитель последнего голосования по жанру (или "")."""
    genres = get_chosen_genres()
    return genres[0] if genres else ""


def get_book_of_month():
    """Книга месяца — победитель последнего голосования по книге, или None.

    Возвращает {author, title, book_id}; book_id — id книги в таблице books
    (None, если книга с тех пор удалена).
    """
    conn = _connect()
    try:
        row = conn.execute(
            "SELECT o.author, o.title, o.book_id FROM polls p "
            "JOIN poll_options o ON o.poll_id = p.id AND o.idx = p.winner_idx "
            "WHERE p.kind = 'book' AND p.status = 'finished' AND p.winner_idx IS NOT NULL "
            "ORDER BY p.finished_at DESC, p.id DESC LIMIT 1"
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        return None
    return {"author": row["author"] or "", "title": row["title"] or "", "book_id": row["book_id"]}
