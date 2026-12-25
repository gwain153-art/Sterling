"""Contextual memory: find what Sterling knows that bears on what George just said.

Everything Sterling could know is split into short pieces and embedded with a small local model
(BAAI/bge-small-en-v1.5 through fastembed, on the CPU, no API cost):
- facts: the long-term facts in memory (the core ones, about who he is, are always in the prompt anyway)
- chat: George's older messages, each with Sterling's reply
- vault: George's own notes (his brain vault, a git repo kept in sync on the host and mounted read-only)
- journal: his work journal entries (journal.py), the tidied notes

Each turn, the message is embedded and the closest pieces above a score go into that turn's note, so
Claude sees what's relevant and not the rest. The `recall` tool searches the same index on demand.

Each piece carries the marks in audience.py: private (from a private chat) and quiet (about money or health, or a note on
his quiet list). Whoever searches says which of those the answer may have, and the rest is passed over.

Vectors are cached in SQLite by a hash of their text, so a restart, an unchanged note or a changed mark costs nothing."""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .actions import cal_label
from .audience import quiet_note, quiet_topic

log = logging.getLogger("sterling.recall")

MODEL = "BAAI/bge-small-en-v1.5"
CORE_TOPICS = ("about", "people", "preferences")   # facts always in the prompt, never retrieved (unless private)
MIN_SCORE = 0.6            # bge-small cosine: related pieces score 0.63-0.8, loose matches up to about 0.6
BAND = 0.08               # and only those within this of the best match, so a strong hit isn't padded with weak ones
TOP_K = 6
NOTE_CHARS = 900           # the most of one vault piece shown in a turn
CHUNK_CHARS = 900          # vault notes are cut at headings, then at about this length
SKIP_DIRS = {".git", ".obsidian", ".github", ".trash"}
SKIP_FILES = {"CLAUDE.md", "Review.md", "README.md", "Home.md"}   # instructions and indexes, not knowledge
SKIP_HEADS = {"related", "see also", "links"}
WIKILINK = re.compile(r"\[\[[^\]]*\]\]")
# Dates as he writes them: 2026-12-22, 22/12/2026, "Tuesday 22nd of December 2026", "Dec 22".
MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_MONTH = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?"
          r"|nov(?:ember)?|dec(?:ember)?)(?![a-z])")
_DAY = r"mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:rs?(?:day)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?"
DATE = re.compile(r"(?<![\w/-])(?:(?P<y1>\d{4})-(?P<m1>\d\d)-(?P<d1>\d\d)(?!\d)|(?P<d2>\d{1,2})/(?P<m2>\d{1,2})/(?P<y2>\d{4})(?!\d)"
                  r"|(?:(?P<wd>mon|tue|wed|thu|fri|sat|sun)(?:day|s|sday|nesday|r|rs|rsday|urday)?,?\s+(?:the\s+)?)?"
                  rf"(?:(?P<d3>\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<m3>{_MONTH})|(?P<m4>{_MONTH})\s+(?P<d4>\d{{1,2}})(?!\d)(?:st|nd|rd|th)?)"
                  r"(?:,?\s+(?P<y3>\d{4})(?!\d))?)", re.I)
RELATIVE = re.compile(r"\b(?:today|tonight|tomorrow|(?:this|next)\s+(?:morning|afternoon|evening|week|weekend|month|"
                      rf"{_DAY}))\b", re.I)

SCHEMA = """
create table if not exists recall(key text primary key, kind text, ref text, title text, text text,
                                  hash text, vec blob, updated real, private integer default 1, quiet integer default 1);
create index if not exists recall_kind on recall(kind);
"""


@dataclass
class Hit:
    kind: str       # fact, chat or vault
    ref: str        # fact id, message id, or note path#n
    title: str      # vault: the note's title and its status/updated line; chat: the date
    text: str
    score: float
    private: bool = False
    quiet: bool = False


class Embedder:
    """The local embedding model, loaded on first use (about a second)."""

    def __init__(self, cache_dir: str | None = None):
        self.cache_dir = cache_dir
        self._m = None
        self._lock = threading.Lock()

    def _model(self):
        with self._lock:
            if self._m is None:
                from fastembed import TextEmbedding
                self._m = TextEmbedding(MODEL, cache_dir=self.cache_dir)
            return self._m

    def embed(self, texts: list[str]) -> np.ndarray:
        return np.array(list(self._model().embed(texts, batch_size=32)), dtype=np.float32)

    def embed_query(self, text: str) -> np.ndarray:
        return np.array(list(self._model().query_embed([text])), dtype=np.float32)[0]


# ---------- the vault ----------
def _frontmatter(raw: str) -> tuple[dict, str]:
    if not raw.startswith("---"):
        return {}, raw
    end = raw.find("\n---", 3)
    if end < 0:
        return {}, raw
    meta = {}
    for line in raw[3:end].splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip().strip("'\"")
    return meta, raw[end + 4:].lstrip("\n")


def note_chunks(path: Path, root: Path) -> list[tuple[str, str, str]]:
    """One note -> [(ref, title line, text)]: cut at headings, long sections cut again near CHUNK_CHARS."""
    try:
        raw = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    meta, body = _frontmatter(raw)
    rel = path.relative_to(root).as_posix()
    name = meta.get("title") or path.stem.replace("-", " ")
    tags = [t for t in (meta.get("status"), f"updated {meta['updated']}" if meta.get("updated") else "") if t]
    if rel.startswith("90-archive/"):
        tags.insert(0, "archived")
    title = name + (f" ({', '.join(tags)})" if tags else "")
    lead = meta.get("description", "")
    sections, cur, head = [], [], ""
    for line in body.splitlines():
        if re.match(r"#{1,4} ", line):
            if any(l.strip() for l in cur):
                sections.append((head, cur))
            head, cur = line.lstrip("# ").strip(), []
        elif not line.strip().startswith("```") and "dataview" not in line:
            cur.append(line)
    if any(l.strip() for l in cur):
        sections.append((head, cur))
    out: list[tuple[str, str, str]] = []

    def flush(head: str, buf: list[str]) -> None:
        body = "\n".join(buf).strip()
        if not body:
            return
        label = name + (f" > {head}" if head else "")
        first = not out and lead
        out.append((f"{rel}#{len(out)}", title, f"{label}\n{lead}\n{body}" if first else f"{label}\n{body}"))

    for head, lines in sections:
        if head.lower() in SKIP_HEADS:
            continue
        if not WIKILINK.sub("", "\n".join(lines)).strip(" \n-·,"):   # nothing but links
            continue
        buf: list[str] = []
        for line in lines:
            if buf and sum(len(b) + 1 for b in buf) + len(line) > CHUNK_CHARS:
                flush(head, buf)
                buf = []
            buf.append(line)
        flush(head, buf)
    return out


def vault_chunks(root: Path) -> list[tuple[str, str, str]]:
    out = []
    if not root or not root.is_dir():
        return out
    for p in sorted(root.rglob("*.md")):
        if SKIP_DIRS & set(p.relative_to(root).parts) or p.name in SKIP_FILES:
            continue
        out += note_chunks(p, root)
    return out


def journal_pieces(notes: str) -> list[str]:
    """A journal entry's notes, cut at paragraphs near CHUNK_CHARS."""
    out, buf = [], ""
    for para in [p.strip() for p in notes.split("\n") if p.strip()]:
        if buf and len(buf) + len(para) > CHUNK_CHARS:
            out.append(buf)
            buf = ""
        buf = f"{buf}\n{para}" if buf else para
    return out + ([buf] if buf else [])


def _hash(text: str) -> str:
    return hashlib.sha1(text.encode()).hexdigest()


class Recall:
    def __init__(self, mem, embedder, vault_dir: Path | str | None = None, quiet: tuple[str, ...] = ()):
        self.mem, self.e = mem, embedder
        self.vault = Path(vault_dir) if vault_dir else None
        self.quiet = quiet                  # words that make a vault note quiet if they're in its path (VAULT_QUIET)
        self._lock = threading.Lock()       # one sync at a time
        self._keys: list[str] = []
        self._rows: list[tuple] = []        # kind, ref, title, text, private, quiet, matching _keys
        self._mat = np.zeros((0, 1), dtype=np.float32)
        self.ready = False
        self.failed = False
        with mem.lock:
            mem.db.executescript(SCHEMA)
            for col in {"private", "quiet"} - {r[1] for r in mem.db.execute("pragma table_info(recall)")}:
                # Not known yet, so everything already there counts as both until a sync has looked at it.
                mem.db.execute(f"alter table recall add column {col} integer default 1")
            mem.db.commit()

    # ---------- keeping the index current ----------
    def _wanted(self, kinds: tuple[str, ...]) -> dict[str, tuple]:
        """Every piece there should be, by key: kind, ref, title, text, private, quiet."""
        want: dict[str, tuple] = {}
        if "fact" in kinds:
            for f in self.mem.facts():
                topic, private = f.get("topic") or "", bool(f["private"])
                if private or topic not in CORE_TOPICS:   # a private one is never in the prompt, whatever its topic
                    want[f"fact:{f['id']}"] = ("fact", str(f["id"]), topic, f["text"], private, f["quiet"])
        if "chat" in kinds:
            chats: dict[int, list[dict]] = {}
            for m in self.mem.messages_since(0, limit=100000, visible_only=True):
                chats.setdefault(m.get("chat") or 0, []).append(m)
            seen: set[tuple[bool, str]] = set()
            for m, nxt in ((m, n) for msgs in chats.values() for m, n in zip(msgs, msgs[1:] + [None])):
                private = bool(m["private"])
                if nxt and (nxt["role"] == "user" or bool(nxt["private"]) != private):
                    nxt = None   # his next message, or something said in between: not the reply to this one
                # Device commands (the reply did something) and one-liners ("is that 20") tell nothing about him.
                if m["role"] != "user" or len(m["text"].split()) < 5 or (nxt and (nxt.get("kind") == "fast" or nxt.get("actions"))):
                    continue
                if (private, m["text"].lower().strip()) in seen:
                    continue
                seen.add((private, m["text"].lower().strip()))
                text = f"George: {m['text'][:500]}" + (f"\nYou: {nxt['text'][:400]}" if nxt else "")
                when = time.strftime("%d %b %Y", time.localtime(m["ts"]))
                want[f"chat:{m['id']}"] = ("chat", str(m["id"]), when, text, private, bool(quiet_topic(text)))
        if "vault" in kinds and self.vault:
            for ref, title, text in vault_chunks(self.vault):
                quiet = quiet_note(ref.rsplit("#", 1)[0], self.quiet) or bool(quiet_topic(text))
                want[f"vault:{ref}"] = ("vault", ref, title, text, False, quiet)
        if "journal" in kinds:
            for e in self.mem.journal(limit=100000):
                when = time.strftime("%a %d %b %Y", time.localtime(e["ts"]))
                for n, piece in enumerate(journal_pieces(e["notes"])):
                    text = f"Work journal, {when}: {e['title']}\n{piece}"
                    want[f"journal:{e['id']}#{n}"] = ("journal", f"{e['id']}#{n}", f"{e['title']}, {when}", text, False, bool(quiet_topic(text)))
        return want

    def sync(self, kinds: tuple[str, ...] = ("fact", "chat", "vault", "journal"), wait: bool = True) -> int:
        """Embed what's new or changed, drop what's gone. Blocking: call it in a thread. Returns pieces embedded.
        wait=False: if a sync is already running (e.g. the vault at startup), skip rather than queue behind it."""
        if not self._lock.acquire(blocking=wait):
            return 0
        try:
            return self._sync(kinds)
        finally:
            self._lock.release()

    def _sync(self, kinds: tuple[str, ...]) -> int:
        want = self._wanted(kinds)
        with self.mem.lock:
            have = {r[0]: (r[1], (bool(r[2]), bool(r[3]))) for r in self.mem.db.execute(
                f"select key, hash, private, quiet from recall where kind in ({','.join('?' * len(kinds))})", kinds)}
        gone = [k for k in have if k not in want]
        same = {k for k, v in want.items() if k in have and have[k][0] == _hash(v[2] + "\n" + v[3])}
        todo = [k for k in want if k not in same]           # new words get their marks with their vector, in one go
        marks = [k for k in same if have[k][1] != want[k][4:6]]
        if marks:
            with self.mem.lock:
                self.mem.db.executemany("update recall set private=?, quiet=? where key=?", [(*map(int, want[k][4:6]), k) for k in marks])
                self.mem.db.commit()
        n = 0
        for i in range(0, len(todo), 64):
            batch = todo[i:i + 64]
            vecs = self.e.embed([want[k][3] for k in batch])
            now = time.time()
            with self.mem.lock:
                self.mem.db.executemany(
                    "insert or replace into recall(key,kind,ref,title,text,private,quiet,hash,vec,updated) values(?,?,?,?,?,?,?,?,?,?)",
                    [(k, *want[k][:4], *map(int, want[k][4:6]), _hash(want[k][2] + "\n" + want[k][3]),
                      v.astype(np.float32).tobytes(), now) for k, v in zip(batch, vecs)])
                self.mem.db.commit()
            n += len(batch)
        if gone:
            with self.mem.lock:
                self.mem.db.executemany("delete from recall where key=?", [(k,) for k in gone])
                self.mem.db.commit()
        if n or gone or marks or not self.ready:
            self._load()
        if n or gone or marks:
            log.info("recall index: %d embedded, %d removed, %d marked again, %d in all", n, len(gone), len(marks), len(self._keys))
        return n

    def _load(self) -> None:
        with self.mem.lock:
            rows = self.mem.db.execute("select key, kind, ref, title, text, vec, private, quiet from recall order by key").fetchall()
        self._keys = [r[0] for r in rows]
        self._rows = [(r[1], r[2], r[3], r[4], bool(r[6]), bool(r[7])) for r in rows]
        self._mat = np.stack([np.frombuffer(r[5], dtype=np.float32) for r in rows]) if rows else np.zeros((0, 1), np.float32)
        self.ready = True

    # ---------- searching ----------
    def search(self, query: str, k: int = TOP_K, min_score: float = MIN_SCORE,
               skip_chat_after: int | None = None, band: float | None = None,
               skip_refs: set[str] | None = None, include_private: bool = True, include_quiet: bool = True) -> list[Hit]:
        """The closest pieces to `query`. skip_chat_after: leave out chat from this message id on;
        skip_refs: leave out these message ids (either way, it's already in the conversation Claude reads).
        include_private, include_quiet: whether those may be found (see audience.py)."""
        query = query.strip()
        if not query or not self.ready or not len(self._keys):
            return []
        q = self.e.embed_query(query)
        scores = self._mat @ q
        out: list[Hit] = []
        for i in np.argsort(-scores):
            s = float(scores[i])
            if s < min_score or len(out) >= k or (band is not None and out and s < out[0].score - band):
                break
            kind, ref, title, text, private, quiet = self._rows[i]
            if (private and not include_private) or (quiet and not include_quiet):
                continue
            if kind == "chat" and ((skip_chat_after is not None and int(ref) >= skip_chat_after)
                                   or (skip_refs and ref in skip_refs)):
                continue
            out.append(Hit(kind, ref, title, text, s, private, quiet))
        return out


# ---------- dates in what's remembered ----------
def with_dates(text: str, now: dt.datetime | None = None) -> str:
    """The text, then how each date in it stands against the house clock, so Claude never has to work it out:
    "... [by the house clock: Tuesday 22 December: 3 days ago, past]". A date with no year is only placed if its weekday
    settles which year; "tonight" and the like were true when it was written, so they're marked expired."""
    now = now or dt.datetime.now().astimezone()
    notes = []
    for m in DATE.finditer(text):
        g = m.groupdict()
        day, year = int(g["d1"] or g["d2"] or g["d3"] or g["d4"]), g["y1"] or g["y2"] or g["y3"]
        month = int(g["m1"] or g["m2"] or 0) or MONTHS.index((g["m3"] or g["m4"])[:3].lower()) + 1
        fits = []
        for y in [int(year)] if year else [now.year - 1, now.year, now.year + 1]:
            try:
                d = dt.date(y, month, day)
            except ValueError:
                continue
            if not g["wd"] or d.weekday() == WEEKDAYS.index(g["wd"].lower()):
                fits.append(d)
        label = cal_label({"all_day": True, "start": fits[0].isoformat()}, fits[0], now) if len(fits) == 1 else "unclear which day or year"
        notes.append(f"{' '.join(m[0].split())}: {label}")
    notes += [f'"{" ".join(m[0].lower().split())}": said when it was written, expired' for m in RELATIVE.finditer(text)]
    return f"{text} [by the house clock: {'; '.join(dict.fromkeys(notes))}]" if notes else text


def format_hits(hits: list[Hit], limit: int = NOTE_CHARS, now: dt.datetime | None = None) -> str:
    lines = []
    for h in hits:
        if h.kind == "fact":
            tags = ", ".join(x for x in (h.title, "private" if h.private else "") if x)
            lines.append(f"- F{h.ref}" + (f" [{tags}]" if tags else "") + f": {with_dates(h.text, now)}")
        elif h.kind == "chat":
            lines.append(f"- Past {'private ' if h.private else ''}chat, {h.title}:\n  " + with_dates(h.text[:limit], now).replace("\n", "\n  "))
        elif h.kind == "journal":
            lines.append(f"- His work journal, \"{h.title}\":\n  " + with_dates(h.text[:limit], now).replace("\n", "\n  "))
        else:
            body = h.text if len(h.text) <= limit else h.text[:limit].rsplit(" ", 1)[0] + "…"
            lines.append(f"- His note \"{h.title}\":\n  " + with_dates(body, now).replace("\n", "\n  "))
    return "\n".join(lines)
