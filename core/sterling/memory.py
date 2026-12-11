"""Local memory on the box: chat log, reminders, approvals and API usage, in SQLite."""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
create table if not exists messages(id integer primary key, ts real, device text, role text, text text, private integer default 0);
create table if not exists reminders(id integer primary key, ts real, text text, due real, notified integer default 0, done integer default 0);
create table if not exists approvals(id integer primary key, ts real, title text, detail text, action text, status text default 'waiting');
create table if not exists usage(month text primary key, tokens integer);
create table if not exists upgrade_notices(job text, status text, ts real, primary key(job, status));
create table if not exists ideas(id integer primary key, batch real, title text, why text, details text, status text default 'new');
create table if not exists missed(id integer primary key, ts real, text text);
"""
MISSED_KEEP = 20


class Memory:
    def __init__(self, path: Path | str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(SCHEMA)

    def _q(self, sql: str, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    # chat
    def log(self, device: str, role: str, text: str, private: bool = False) -> None:
        self._q("insert into messages(ts,device,role,text,private) values(?,?,?,?,?)",
                (time.time(), device, role, text, int(private)))

    def recent(self, limit: int = 30, include_private: bool = True) -> list[dict]:
        where = "" if include_private else "where private=0"
        rows = self._q(f"select * from messages {where} order by id desc limit ?", (limit,)).fetchall()
        return [dict(r) for r in reversed(rows)]

    # reminders
    def add_reminder(self, text: str, due: float | None) -> int:
        return self._q("insert into reminders(ts,text,due) values(?,?,?)", (time.time(), text, due)).lastrowid

    def reminders(self) -> list[dict]:
        rows = self._q("select * from reminders where done=0 order by coalesce(due, 9e18), id").fetchall()
        return [dict(r) for r in rows]

    def due_reminders(self, now: float | None = None) -> list[dict]:
        now = now or time.time()
        rows = self._q("select * from reminders where done=0 and notified=0 and due is not null and due<=?", (now,)).fetchall()
        return [dict(r) for r in rows]

    def mark_notified(self, rid: int) -> None:
        self._q("update reminders set notified=1 where id=?", (rid,))

    def finish_reminder(self, rid: int) -> None:
        self._q("update reminders set done=1 where id=?", (rid,))

    # approvals
    def add_approval(self, title: str, detail: str, action: dict) -> int:
        return self._q("insert into approvals(ts,title,detail,action) values(?,?,?,?)",
                       (time.time(), title, detail, json.dumps(action))).lastrowid

    def approvals(self) -> list[dict]:
        rows = self._q("select id,title,detail from approvals where status='waiting' order by id").fetchall()
        return [dict(r) for r in rows]

    def resolve_approval(self, aid: int, ok: bool) -> dict | None:
        row = self._q("select * from approvals where id=? and status='waiting'", (aid,)).fetchone()
        if not row:
            return None
        self._q("update approvals set status=? where id=?", ("approved" if ok else "rejected", aid))
        return {"id": aid, "title": row["title"], "action": json.loads(row["action"])}

    # upgrade outcomes already announced (so a restart doesn't repeat them)
    def announced(self, job: str, status: str) -> bool:
        return self._q("select 1 from upgrade_notices where job=? and status=?", (job, status)).fetchone() is not None

    def mark_announced(self, job: str, status: str) -> None:
        self._q("insert or ignore into upgrade_notices(job,status,ts) values(?,?,?)", (job, status, time.time()))

    # upgrade ideas (suggestions only; one becomes an approval when George asks for it)
    def ideas(self) -> list[dict]:
        rows = self._q("select id,title,why,details from ideas where status='new' order by id").fetchall()
        return [dict(r) for r in rows]

    def replace_ideas(self, ideas: list[dict]) -> None:
        now = time.time()
        self._q("update ideas set status='replaced' where status='new'")
        for i in ideas:
            self._q("insert into ideas(batch,title,why,details) values(?,?,?,?)", (now, i["title"], i.get("why", ""), i["details"]))

    def last_ideas_batch(self) -> float | None:
        row = self._q("select max(batch) as b from ideas").fetchone()
        return row["b"] if row and row["b"] is not None else None

    def take_idea(self, iid: int) -> dict | None:
        row = self._q("select id,title,why,details from ideas where id=? and status='new'", (iid,)).fetchone()
        if not row:
            return None
        self._q("update ideas set status='proposed' where id=?", (iid,))
        return dict(row)

    def drop_idea(self, iid: int) -> None:
        self._q("update ideas set status='dismissed' where id=? and status='new'", (iid,))

    def idea_titles(self, limit: int = 40) -> list[str]:
        """Earlier ideas (proposed, dismissed or replaced), so they aren't suggested again."""
        rows = self._q("select title, status from ideas where status!='new' order by id desc limit ?", (limit,)).fetchall()
        return [r["title"] for r in rows]

    # requests Sterling couldn't do because the device or service isn't connected (kept local, newest 20 only)
    def add_missed(self, text: str) -> None:
        self._q("insert into missed(ts,text) values(?,?)", (time.time(), text))
        self._q("delete from missed where id not in (select id from missed order by id desc limit ?)", (MISSED_KEEP,))

    def missed(self) -> list[dict]:
        rows = self._q("select id,ts,text from missed order by id desc").fetchall()
        return [dict(r) for r in rows]

    # API usage cap
    @staticmethod
    def _month() -> str:
        return dt.date.today().strftime("%Y-%m")

    def add_tokens(self, n: int) -> None:
        self._q("insert into usage(month,tokens) values(?,?) on conflict(month) do update set tokens=tokens+excluded.tokens",
                (self._month(), n))

    def tokens_this_month(self) -> int:
        row = self._q("select tokens from usage where month=?", (self._month(),)).fetchone()
        return row["tokens"] if row else 0
