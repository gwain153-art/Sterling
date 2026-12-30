"""Local memory on the box, in SQLite (data/sterling.db, which survives rebuilds and upgrades).

Chat log: every message has a kind, which decides whether Claude reads it back as conversation history:
- chat: George's messages and Sterling's normal replies (read back)
- fast: a fast-lane or tile command Sterling carried out (read back, with what was done)
- proactive: something Sterling said unprompted (read back, so "less of that" makes sense)
- error: "couldn't reach Claude", "no key", the token cap, crashes (never read back)
- notice: system announcements such as upgrade results and approvals (never read back)
Sterling's replies also carry `actions`: what its tools actually did that turn, so later turns can see it.
Every message belongs to a chat (the Chats tab). Chat 0 is the default "Hey Sterling" chat: voice, the wall's
quick box, announcements, and everything from before chats existed. Long-term memory is shared by all chats.

Long-term memory: facts about George and his standing rules ("from now on…"), each editable on the phone.
Also reminders, approvals, upgrade notices, ideas, missed requests, the work journal and API usage.

What's stored carries the marks in audience.py, private and quiet (a fact is quiet by its topic, a calendar entry by its
title), and is read with include_private and include_quiet.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import sqlite3
import threading
import time
from pathlib import Path

from .audience import QUIET_TOPICS, allowed, quiet_topic

log = logging.getLogger("sterling.memory")
HIDDEN_KINDS = ("error", "notice")

SCHEMA = """
create table if not exists messages(id integer primary key, ts real, device text, role text, text text, private integer default 0);
create table if not exists kv(k text primary key, v text);
create table if not exists facts(id integer primary key, text text, topic text default '', created real, updated real, source text default '');
create table if not exists rules(id integer primary key, text text, created real, updated real, source text default '');
create table if not exists reminders(id integer primary key, ts real, text text, due real, notified integer default 0, done integer default 0);
create table if not exists approvals(id integer primary key, ts real, title text, detail text, action text, status text default 'waiting');
create table if not exists usage(month text primary key, tokens integer);
create table if not exists upgrade_notices(job text, status text, ts real, primary key(job, status));
create table if not exists ideas(id integer primary key, batch real, title text, why text, details text, status text default 'new');
create table if not exists missed(id integer primary key, ts real, text text);
create table if not exists chats(id integer primary key, title text default '', created real, updated real, private integer default 0);
create table if not exists journal(id integer primary key, ts real, title text, notes text, transcript text);
create table if not exists journal_edits(id integer primary key, ts real, jid integer, title text, notes text);
create table if not exists failures(id integer primary key, ts real, kind text, what text, request text default '');
create table if not exists pending(id integer primary key, ts real, text text, done integer default 0);
create table if not exists played(id integer primary key, ts real, title text, artist text, album text, uri text, how text default '', private integer default 0);
create table if not exists alarm_history(id integer primary key, ts real, what text, alarm text, cause text);
"""
PLAYED_KEEP = 500
ALARM_HISTORY_KEEP = 200
JOURNAL_LIST = 200        # the most entries one list on a screen shows
MISSED_KEEP = 20
FAILURES_KEEP = 200
FAILURE_REPEAT = 600      # the same failure again within this many seconds (from anywhere) is one, not two
# What went wrong, for the upgrade ideas (each one is a cause worth fixing):
#   failed      a tool or command Sterling ran failed
#   unconfirmed Sterling did it, but checking afterwards showed it hadn't happened (e.g. music not playing)
#   late        music George asked for failed after he'd had his reply
#   letdown     the background pass saw George let down: wrong thing done, he had to repeat himself, frustrated
FAILURE_KINDS = ("failed", "unconfirmed", "late", "letdown")
MARKS = {"facts": ("private",), "reminders": ("private", "quiet"), "approvals": ("private", "quiet"), "pending": ("private", "quiet")}
PRIVATE_EVENTS_KEEP = 200
DEFAULT_CHAT = 0          # the "Hey Sterling" chat: voice, the wall's quick box, and everything from before chats
DEFAULT_TITLE = "Hey Sterling"
TITLE_CHARS = 48

# Old Sterling replies (from before message kinds) that were errors, announcements, fast-lane actions,
# or false "corrections" where it doubted actions it had in fact done. Used once, by _clean_history.
_OLD_ERRORS = ("I couldn't reach Claude", "I don't have an answer for that", "There's no Claude key",
               "I've hit this month's", "Sorry, I can't do that yet", "That took more steps",
               "That one needed more thought", "Sorry, something went wrong", "Not sure what you meant")
_OLD_NOTICES = ('Upgrade "', "Approved. Upgrade", "Approved.", "Cancelled: ")
_FALSE_DOUBT = ("weren't backed", "not backed by", "hadn't actually sent", "never actually sent", "didn't send any",
                "owe you a correction", "own up", "I resent", "correct myself", "correct my earlier",
                "correct two earlier", "wrongly said", "I didn't have a tool result",
                # from the first, misconfigured setup: no longer true
                "can't show you the instructions", "can't edit my own configuration", "Adding a tool is outside")
_FAST = [re.compile(p) for p in (r"^(Playing on|Paused|Skipped on|Going back on|Volume (up|down) on) .{1,60}\.$",
                                 r"^.{1,50} (on|off)\.$", r"^.{1,50} at \d{1,3}%\.$", r"^.{1,50} set to [\d.]+°\.$",
                                 r"^Saved: ")]


def classify_old_reply(text: str) -> str | None:
    if text.strip() == "Done.":  # said once with nothing behind it
        return "error"
    if any(text.startswith(p) for p in _OLD_ERRORS):
        return "error"
    if any(text.startswith(p) for p in _OLD_NOTICES):
        return "notice"
    if any(p in text for p in _FALSE_DOUBT):
        return "error"
    if any(p.match(text) for p in _FAST):
        return "fast"
    return None


def chat_title(text: str) -> str:
    """A chat's name: one line, cut at a word near TITLE_CHARS."""
    t = " ".join(str(text).split())
    if len(t) <= TITLE_CHARS:
        return t
    return t[:TITLE_CHARS].rsplit(" ", 1)[0].rstrip(" ,.;:") + "…"


def _event_title(title: str) -> str:
    return " ".join(str(title or "").lower().split())


def _fact_topic(topic: str, text: str) -> str:
    """A fact that's plainly about money or health is filed there, whatever topic it came with."""
    return topic if topic in QUIET_TOPICS else quiet_topic(text) or topic


def _row(r) -> dict:
    d = dict(r)
    if "actions" in d:
        try:
            d["actions"] = json.loads(d["actions"]) if d["actions"] else []
        except ValueError:
            d["actions"] = []
    return d


class Memory:
    def __init__(self, path: Path | str):
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(SCHEMA)
            cols = {r[1] for r in self.db.execute("pragma table_info(messages)")}
            if "kind" not in cols:
                self.db.execute("alter table messages add column kind text default 'chat'")
            if "actions" not in cols:
                self.db.execute("alter table messages add column actions text default ''")
            if "chat" not in cols:   # every message from before chats belongs to the default chat
                self.db.execute(f"alter table messages add column chat integer default {DEFAULT_CHAT}")
            ucols = {r[1] for r in self.db.execute("pragma table_info(usage)")}
            if "usd" not in ucols:
                self.db.execute("alter table usage add column usd real default 0")
            for table, marks in MARKS.items():
                have = {r[1] for r in self.db.execute(f"pragma table_info({table})")}
                for mark in marks:
                    if mark not in have:
                        self.db.execute(f"alter table {table} add column {mark} integer default 0")
            self.db.commit()
        if self.get("history_cleaned") != "1":
            self._clean_history()
            self.set("history_cleaned", "1")
        if self.get("audience_marked") != "1":
            self._mark_what_is_there()
            self.set("audience_marked", "1")

    def _q(self, sql: str, args=()):
        with self.lock:
            cur = self.db.execute(sql, args)
            self.db.commit()
            return cur

    # ---------- small settings and cursors ----------
    def get(self, k: str, default: str | None = None) -> str | None:
        row = self._q("select v from kv where k=?", (k,)).fetchone()
        return row["v"] if row else default

    def set(self, k: str, v) -> None:
        self._q("insert into kv(k,v) values(?,?) on conflict(k) do update set v=excluded.v", (k, str(v)))

    # ---------- alarms: the list, its last good copy, and what happened to each ----------
    def save_alarms(self, alarms: str, events=()) -> None:
        """The list, its copy and the history (what, alarm, cause) in one go: all of it is saved, or none of it."""
        with self.lock, self.db:
            for k in ("alarms", "alarms_good"):
                self.db.execute("insert into kv(k,v) values(?,?) on conflict(k) do update set v=excluded.v", (k, alarms))
            self.db.executemany("insert into alarm_history(ts,what,alarm,cause) values(?,?,?,?)", [(time.time(), *e) for e in events])
            self.db.execute("delete from alarm_history where id not in (select id from alarm_history order by id desc limit ?)",
                            (ALARM_HISTORY_KEEP,))

    def add_alarm_history(self, what: str, alarm: str, cause: str) -> None:
        self._q("insert into alarm_history(ts,what,alarm,cause) values(?,?,?,?)", (time.time(), what, alarm, cause))

    def alarm_history(self, limit: int = 15) -> list[dict]:
        """Newest first."""
        return [dict(r) for r in self._q("select ts,what,alarm,cause from alarm_history order by id desc limit ?", (limit,)).fetchall()]

    # ---------- chat ----------
    def log(self, device: str, role: str, text: str, private: bool = False, kind: str = "chat",
            actions: list | None = None, chat: int = DEFAULT_CHAT) -> int:
        now = time.time()
        if chat != DEFAULT_CHAT:
            if role == "user":   # a new chat is named after George's first message in it
                self._q("update chats set title=?, private=? where id=? and title=''",
                        (chat_title(text), int(private), chat))
            self._q("update chats set updated=? where id=?", (now, chat))
        return self._q("insert into messages(ts,device,role,text,private,kind,actions,chat) values(?,?,?,?,?,?,?,?)",
                       (now, device, role, text, int(private), kind,
                        json.dumps(actions) if actions else "", chat)).lastrowid

    def recent(self, limit: int = 30, include_private: bool = True, visible_only: bool = False,
               chat: int | None = None) -> list[dict]:
        """The newest `limit` messages, oldest first. visible_only drops errors and notices.
        chat: only that chat's messages (None: every chat)."""
        where, args = [], []
        if not include_private:
            where.append("private=0")
        if visible_only:
            where.append("kind not in ('error','notice')")
        if chat is not None:
            where.append("chat=?")
            args.append(chat)
        w = ("where " + " and ".join(where)) if where else ""
        rows = self._q(f"select * from messages {w} order by id desc limit ?", (*args, limit)).fetchall()
        return [_row(r) for r in reversed(rows)]

    def messages_since(self, after_id: int, limit: int = 400, visible_only: bool = True,
                       chat: int | None = None) -> list[dict]:
        w = " and kind not in ('error','notice')" if visible_only else ""
        args: list = [after_id]
        if chat is not None:
            w += " and chat=?"
            args.append(chat)
        rows = self._q(f"select * from messages where id>?{w} order by id limit ?", (*args, limit)).fetchall()
        return [_row(r) for r in rows]

    # ---------- chats (the Chats tab): each keeps its own history; memory is shared by all ----------
    def chats(self, include_private: bool = True) -> list[dict]:
        """The default chat first, then the rest, most recently used first."""
        last = self._q("select max(ts) as ts from messages where chat=?" + ("" if include_private else " and private=0"),
                       (DEFAULT_CHAT,)).fetchone()["ts"]
        out = [{"id": DEFAULT_CHAT, "title": DEFAULT_TITLE, "updated": last or 0.0, "default": True}]
        w = "" if include_private else "where private=0"
        rows = self._q(f"select id,title,updated from chats {w} order by updated desc, id desc").fetchall()
        return out + [{"id": r["id"], "title": r["title"] or "New chat", "updated": r["updated"], "default": False} for r in rows]

    def has_chat(self, cid: int) -> bool:
        return cid == DEFAULT_CHAT or self._q("select 1 from chats where id=?", (cid,)).fetchone() is not None

    def chat_private(self, cid: int) -> bool:
        row = self._q("select private from chats where id=?", (cid,)).fetchone()
        return bool(row and row["private"])

    def add_chat(self, private: bool = False) -> int:
        now = time.time()
        return self._q("insert into chats(title,created,updated,private) values('',?,?,?)", (now, now, int(private))).lastrowid

    def rename_chat(self, cid: int, title: str) -> bool:
        title = chat_title(title)
        if cid == DEFAULT_CHAT or not title:
            return False
        return self._q("update chats set title=? where id=?", (title, cid)).rowcount > 0

    def delete_chat(self, cid: int) -> bool:
        """A chat and its messages. What Sterling learned from it stays in long-term memory."""
        if cid == DEFAULT_CHAT:
            return False
        ok = self._q("delete from chats where id=?", (cid,)).rowcount > 0
        if ok:
            self._q("delete from messages where chat=?", (cid,))
        return ok

    def last_message(self) -> dict | None:
        row = self._q("select * from messages order by id desc limit 1").fetchone()
        return _row(row) if row else None

    def search_messages(self, query: str, limit: int = 12, include_private: bool = True) -> list[dict]:
        """Past messages containing every word of the query (errors and announcements left out)."""
        words = [w for w in re.findall(r"\w+", query.lower()) if len(w) > 1][:6]
        if not words:
            return []
        cond = " and ".join("lower(text) like ?" for _ in words) + ("" if include_private else " and private=0")
        rows = self._q(f"select * from messages where kind not in ('error','notice') and {cond} order by id desc limit ?",
                       [f"%{w}%" for w in words] + [limit]).fetchall()
        return [_row(r) for r in reversed(rows)]

    def _clean_history(self) -> None:
        """One-off tidy of chats logged before message kinds existed: mark error replies and announcements,
        mark fast-lane replies as real actions, and hide the replies where Sterling wrongly "corrected"
        itself for actions it had in fact done (they taught it to doubt every action it took)."""
        rows = self._q("select id, text from messages where role='sterling' and kind='chat'").fetchall()
        for r in rows:
            kind = classify_old_reply(r["text"])
            if kind == "fast":
                self._q("update messages set kind='fast', actions=? where id=?",
                        (json.dumps([{"r": r["text"], "ok": True}]), r["id"]))
            elif kind:
                self._q("update messages set kind=? where id=?", (kind, r["id"]))

    def _mark_what_is_there(self) -> None:
        """One-off, for what was stored before it carried a mark. Anything saved close behind a private message is taken
        to have come from that chat (George can open up a wrong one: "that's not private"), a summary that private
        messages were folded into is started again, as they can't be picked out of it, and facts that are plainly about
        money or health get that topic. The chats themselves are left alone. Only the counts are logged."""
        near = "exists(select 1 from messages m where m.private=1 and {t}.{c}>=m.ts and {t}.{c}<=m.ts+{s})"
        facts = self._q("update facts set private=1 where private=0 and (" + near.format(t="facts", c="created", s=1800)
                        + " or " + near.format(t="facts", c="updated", s=1800) + ")").rowcount
        others = {table: self._q(f"update {table} set private=1 where private=0 and {still_open} and "
                                 + near.format(t=table, c="ts", s=120)).rowcount
                  for table, still_open in (("reminders", "done=0"), ("approvals", "status='waiting'"), ("pending", "done=0"))}
        mixed = self.get("summary") and self._q("select 1 from messages where private=1 and chat=? and id<=?",
                                                (DEFAULT_CHAT, int(self.get("history_from", "0") or 0))).fetchone()
        if mixed:
            self.set("summary", "")
        filed = [(t, f["id"]) for f in self.facts() if (t := _fact_topic(f["topic"], f["text"])) != f["topic"]]
        for topic, iid in filed:
            self._q("update facts set topic=? where id=?", (topic, iid))
        if facts or any(others.values()) or mixed or filed:
            log.info("marked private: facts %d, reminders %d, approvals %d, unfinished %d; summary %s; facts filed under money or health: %d",
                     facts, *others.values(), "started again" if mixed else "kept", len(filed))

    # ---------- long-term memory: facts and standing rules ----------
    def facts(self, include_private: bool = True, include_quiet: bool = True) -> list[dict]:
        rows = self._q("select id,text,topic,updated,private from facts order by topic, id").fetchall()
        return allowed([{**dict(r), "quiet": r["topic"] in QUIET_TOPICS} for r in rows], include_private, include_quiet)

    def rules(self) -> list[dict]:
        return [dict(r) for r in self._q("select id,text,updated from rules order by id").fetchall()]

    def add_fact(self, text: str, topic: str = "", source: str = "", private: bool = False) -> int:
        now = time.time()
        return self._q("insert into facts(text,topic,created,updated,source,private) values(?,?,?,?,?,?)",
                       (text, _fact_topic(topic, text), now, now, source, int(private))).lastrowid

    def add_rule(self, text: str, source: str = "") -> int:
        now = time.time()
        return self._q("insert into rules(text,created,updated,source) values(?,?,?,?)", (text, now, now, source)).lastrowid

    def update_item(self, table: str, iid: int, text: str, topic: str | None = None, private: bool | None = None) -> bool:
        """private (facts only): None leaves its mark as it is."""
        assert table in ("facts", "rules")
        sets = {"text": text, "updated": time.time()}
        if table == "facts":
            row = self._q("select topic from facts where id=?", (iid,)).fetchone()
            sets["topic"] = _fact_topic(topic if topic is not None else row["topic"] if row else "", text)
            if private is not None:
                sets["private"] = int(private)
        return self._q(f"update {table} set {', '.join(f'{k}=?' for k in sets)} where id=?", (*sets.values(), iid)).rowcount > 0

    def delete_item(self, table: str, iid: int) -> bool:
        assert table in ("facts", "rules")
        return self._q(f"delete from {table} where id=?", (iid,)).rowcount > 0

    # ---------- reminders ----------
    def add_reminder(self, text: str, due: float | None, private: bool = False, quiet: bool = False) -> int:
        return self._q("insert into reminders(ts,text,due,private,quiet) values(?,?,?,?,?)",
                       (time.time(), text, due, int(private), int(quiet))).lastrowid

    def reminders(self, include_private: bool = True, include_quiet: bool = True) -> list[dict]:
        rows = self._q("select * from reminders where done=0 order by coalesce(due, 9e18), id").fetchall()
        return allowed([dict(r) for r in rows], include_private, include_quiet)

    def due_reminders(self, now: float | None = None) -> list[dict]:
        """All of them, marks and all: the hub decides who each one goes to."""
        now = now or time.time()
        rows = self._q("select * from reminders where done=0 and notified=0 and due is not null and due<=?", (now,)).fetchall()
        return [dict(r) for r in rows]

    def mark_notified(self, rid: int) -> None:
        self._q("update reminders set notified=1 where id=?", (rid,))

    def update_reminder(self, rid: int, text: str, due: float | None, private: bool, quiet: bool) -> None:
        """One that's given a new time goes off then, even if it already has at the old one."""
        self._q("update reminders set text=?, notified=case when due is ? then notified else 0 end, due=?, private=?, quiet=? where id=?",
                (text, due, due, int(private), int(quiet), rid))

    def finish_reminder(self, rid: int) -> None:
        self._q("update reminders set done=1 where id=?", (rid,))

    # ---------- approvals ----------
    def add_approval(self, title: str, detail: str, action: dict, private: bool = False, quiet: bool = False) -> int:
        return self._q("insert into approvals(ts,title,detail,action,private,quiet) values(?,?,?,?,?,?)",
                       (time.time(), title, detail, json.dumps(action), int(private), int(quiet))).lastrowid

    def approvals(self, include_private: bool = True, include_quiet: bool = True) -> list[dict]:
        rows = self._q("select id,title,detail,private,quiet from approvals where status='waiting' order by id").fetchall()
        return allowed([dict(r) for r in rows], include_private, include_quiet)

    def resolve_approval(self, aid: int, ok: bool, include_private: bool = True, include_quiet: bool = True) -> dict | None:
        """One that the screen asking doesn't show can't be answered from it."""
        row = self._q("select * from approvals where id=? and status='waiting'", (aid,)).fetchone()
        if not row or not allowed([dict(row)], include_private, include_quiet):
            return None
        self._q("update approvals set status=? where id=?", ("approved" if ok else "rejected", aid))
        return {"id": aid, "ts": row["ts"], "title": row["title"], "action": json.loads(row["action"]), "private": bool(row["private"]), "quiet": bool(row["quiet"])}

    def reopen_approval(self, aid: int) -> None:
        """He said yes but it couldn't be done: it waits for him again."""
        self._q("update approvals set status='waiting' where id=? and status='approved'", (aid,))

    def waiting_upgrades(self, include_private: bool = True, include_quiet: bool = True) -> list[dict]:
        """The upgrades among the approvals still waiting, with the title and full details they were proposed with."""
        rows = self._q("select id,action,private,quiet from approvals where status='waiting' order by id").fetchall()
        items = [(r, json.loads(r["action"])) for r in rows]
        return allowed([{"id": r["id"], "title": a.get("title", ""), "details": a.get("details", ""), "private": r["private"], "quiet": r["quiet"]}
                        for r, a in items if a.get("kind") in ("upgrade", "change")], include_private, include_quiet)

    def withdraw_approval(self, aid: int) -> bool:
        """Take back one that's still waiting, so it can't be approved any more. False if it has already been answered."""
        return self._q("update approvals set status='withdrawn' where id=? and status='waiting'", (aid,)).rowcount > 0

    # ---------- upgrade outcomes already announced (so a restart doesn't repeat them) ----------
    def announced(self, job: str, status: str) -> bool:
        return self._q("select 1 from upgrade_notices where job=? and status=?", (job, status)).fetchone() is not None

    def mark_announced(self, job: str, status: str) -> None:
        self._q("insert or ignore into upgrade_notices(job,status,ts) values(?,?,?)", (job, status, time.time()))

    def announced_since(self, ts: float) -> list[dict]:
        rows = self._q("select job,status,ts from upgrade_notices where ts>=? order by ts", (ts,)).fetchall()
        return [dict(r) for r in rows]

    # ---------- upgrade ideas (suggestions only; one becomes an approval when George asks for it) ----------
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
        """Earlier ideas (proposed or replaced), so they aren't suggested again. turned_down has the rest."""
        rows = self._q("select title from ideas where status in ('proposed','replaced') order by id desc limit ?", (limit,)).fetchall()
        return [r["title"] for r in rows]

    def drop_upgrade(self, title: str, details: str) -> None:
        """An upgrade George took off the list: remembered here, so it isn't suggested again. It has no batch: it was never an idea."""
        self._q("insert into ideas(title,why,details,status) values(?,'',?,'dropped')", (title, details))

    def turned_down(self, status: str) -> list[dict]:
        """Ideas he dismissed ('dismissed') or upgrades he took off the list ('dropped'), newest first."""
        rows = self._q("select title,details from ideas where status=? order by id desc", (status,)).fetchall()
        return [dict(r) for r in rows]

    # ---------- the work journal: George's spoken notes, tidied, with what he actually said ----------
    def add_journal(self, title: str, notes: str, transcript: str, ts: float | None = None) -> int:
        return self._q("insert into journal(ts,title,notes,transcript) values(?,?,?,?)",
                       (ts or time.time(), title, notes, transcript)).lastrowid

    def journal(self, query: str = "", day: str = "", limit: int = JOURNAL_LIST) -> list[dict]:
        """Entries, newest first. query: every word must be in the title, notes or transcript.
        day: YYYY-MM-DD (that day, local time) or YYYY-MM (that month)."""
        where, args = [], []
        for w in [w for w in re.findall(r"\w+", query.lower()) if len(w) > 1][:6]:
            where.append("lower(title || ' ' || notes || ' ' || transcript) like ?")
            args.append(f"%{w}%")
        if re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", day or ""):
            where.append("strftime(?, ts, 'unixepoch', 'localtime')=?")
            args += ["%Y-%m-%d" if len(day) == 10 else "%Y-%m", day]
        w = ("where " + " and ".join(where)) if where else ""
        rows = self._q(f"select * from journal {w} order by ts desc, id desc limit ?", (*args, limit)).fetchall()
        return [dict(r) for r in rows]

    def journal_entry(self, jid: int) -> dict | None:
        row = self._q("select * from journal where id=?", (jid,)).fetchone()
        return dict(row) if row else None

    def change_journal(self, jid: int, title: str, notes: str) -> None:
        """New words for an entry. The ones it had are kept first (journal_edits), so the change can be undone."""
        self._q("insert into journal_edits(ts,jid,title,notes) select ?,id,title,notes from journal where id=?", (time.time(), jid))
        self._q("update journal set title=?, notes=? where id=?", (title, notes, jid))

    def last_journal_edit(self, jid: int | None = None) -> dict | None:
        """The newest change (to that entry, or to any), with the words from before it."""
        row = self._q("select * from journal_edits where ? is null or jid=? order by id desc limit 1", (jid, jid)).fetchone()
        return dict(row) if row else None

    def undo_journal_edit(self, edit: dict) -> None:
        self._q("update journal set title=?, notes=? where id=?", (edit["title"], edit["notes"], edit["jid"]))
        self._q("delete from journal_edits where id=?", (edit["id"],))

    # ---------- requests Sterling couldn't do because the device isn't connected (newest 20 only) ----------
    def add_missed(self, text: str) -> None:
        self._q("insert into missed(ts,text) values(?,?)", (time.time(), text))
        self._q("delete from missed where id not in (select id from missed order by id desc limit ?)", (MISSED_KEEP,))

    def missed(self) -> list[dict]:
        rows = self._q("select id,ts,text from missed order by id desc").fetchall()
        return [dict(r) for r in rows]

    # ---------- what went wrong (Sterling's own record, so upgrade ideas go after real causes) ----------
    def add_failure(self, kind: str, what: str, request: str = "") -> bool:
        what, request = " ".join(str(what).split())[:400], " ".join(str(request or "").split())[:300]
        if kind not in FAILURE_KINDS or not what:
            return False
        if self._q("select 1 from failures where what=? and ts>?", (what, time.time() - FAILURE_REPEAT)).fetchone():
            return False
        self._q("insert into failures(ts,kind,what,request) values(?,?,?,?)", (time.time(), kind, what, request))
        self._q("delete from failures where id not in (select id from failures order by id desc limit ?)", (FAILURES_KEEP,))
        return True

    def failures(self, since: float = 0.0, limit: int = 30) -> list[dict]:
        """Newest first."""
        rows = self._q("select id,ts,kind,what,request from failures where ts>=? order by id desc limit ?",
                       (since, limit)).fetchall()
        return [dict(r) for r in rows]

    # ---------- songs played on the Soundbar (newest 500 only) ----------
    def add_played(self, title: str, artist: str = "", album: str = "", uri: str = "", how: str = "", private: bool = False,
                   again: bool = False, ts: float | None = None) -> bool:
        """False if it's the song already at the top, still playing. again: it was started afresh, so it counts anyway."""
        last = self._q("select title,artist,uri from played order by id desc limit 1").fetchone()
        if not title or (last and not again and tuple(last) == (title, artist, uri)):
            return False
        self._q("insert into played(ts,title,artist,album,uri,how,private) values(?,?,?,?,?,?,?)",
                (ts or time.time(), title, artist, album, uri, how, int(private)))
        self._q("delete from played where id not in (select id from played order by id desc limit ?)", (PLAYED_KEEP,))
        return True

    def played(self, start: float = 0.0, end: float = 9e18) -> list[dict]:
        """Newest first, marks and all."""
        rows = self._q("select * from played where ts>=? and ts<? order by id desc", (start, end)).fetchall()
        return [dict(r) for r in rows]

    # ---------- things Sterling couldn't finish for George, to pick up again later ----------
    def add_pending(self, text: str, private: bool = False, quiet: bool = False) -> int:
        return self._q("insert into pending(ts,text,private,quiet) values(?,?,?,?)",
                       (time.time(), " ".join(text.split())[:300], int(private), int(quiet))).lastrowid

    def pending(self, include_private: bool = True, include_quiet: bool = True) -> list[dict]:
        rows = self._q("select id,ts,text,private,quiet from pending where done=0 order by id").fetchall()
        return allowed([dict(r) for r in rows], include_private, include_quiet)

    def clear_pending(self, pid: int) -> bool:
        return self._q("update pending set done=1 where id=? and done=0", (pid,)).rowcount > 0

    # ---------- calendar entries: the calendar has nowhere to keep a mark, so they go by title ----------
    def _private_events(self) -> list[str]:
        try:
            return json.loads(self.get("private_events", "[]") or "[]")
        except ValueError:
            return []

    def mark_event_private(self, title: str) -> None:
        t = _event_title(title)
        if t:
            self.set("private_events", json.dumps(([x for x in self._private_events() if x != t] + [t])[-PRIVATE_EVENTS_KEEP:]))

    def has_private_events(self) -> bool:
        return bool(self._private_events())

    def events_for(self, evs: list[dict], include_private: bool = True, include_quiet: bool = True) -> list[dict]:
        """Calendar entries as this audience may have them. One with a title he gave in a private chat is left out. One
        that's plainly about money or health keeps its time and loses its words, so that he's busy then still shows."""
        private = () if include_private else self._private_events()
        out = [e for e in evs if _event_title(e.get("summary", "")) not in private]
        return out if include_quiet else [
            {**e, "summary": "", "location": "", "kept": True} if quiet_topic(f"{e.get('summary', '')}\n{e.get('location', '')}") else e
            for e in out]

    # ---------- API usage cap ----------
    @staticmethod
    def _month() -> str:
        return dt.date.today().strftime("%Y-%m")

    def add_tokens(self, n: int, usd: float = 0.0) -> None:
        self._q("insert into usage(month,tokens,usd) values(?,?,?) on conflict(month) do update set "
                "tokens=tokens+excluded.tokens, usd=usd+excluded.usd", (self._month(), int(n), float(usd)))

    def tokens_this_month(self) -> int:
        row = self._q("select tokens from usage where month=?", (self._month(),)).fetchone()
        return row["tokens"] if row else 0

    def usd_this_month(self) -> float:
        row = self._q("select usd from usage where month=?", (self._month(),)).fetchone()
        return float(row["usd"] or 0) if row else 0.0
