"""Contextual memory: find what Sterling knows that bears on what George just said.

Everything Sterling could know is split into short pieces and embedded with a small local model
(BAAI/bge-small-en-v1.5 through fastembed, on the CPU, no API cost):
- facts: the long-term facts in memory (the core ones, about who he is, are always in the prompt anyway)
- chat: George's older messages, each with Sterling's reply
- vault: George's own notes (his brain vault, a git repo kept in sync on the host and mounted read-only)
- journal: his work journal entries (journal.py), the tidied notes

Each turn, the message is embedded and the closest pieces above a score go into that turn's note, so
Claude sees what's relevant and not the rest. The `recall` tool searches the same index on demand.

Vectors are cached in SQLite by a hash of their text, so a restart or an unchanged note costs nothing."""
from __future__ import annotations

import hashlib
import logging
import re
import threading
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

log = logging.getLogger("sterling.recall")

MODEL = "BAAI/bge-small-en-v1.5"
CORE_TOPICS = ("about", "people", "preferences")   # facts always in the prompt, never retrieved
MIN_SCORE = 0.6            # bge-small cosine: related pieces score 0.63-0.8, loose matches up to about 0.6
BAND = 0.08               # and only those within this of the best match, so a strong hit isn't padded with weak ones
TOP_K = 6
NOTE_CHARS = 900           # the most of one vault piece shown in a turn
CHUNK_CHARS = 900          # vault notes are cut at headings, then at about this length
SKIP_DIRS = {".git", ".obsidian", ".github", ".trash"}
SKIP_FILES = {"CLAUDE.md", "Review.md", "README.md", "Home.md"}   # instructions and indexes, not knowledge
SKIP_HEADS = {"related", "see also", "links"}
WIKILINK = re.compile(r"\[\[[^\]]*\]\]")

SCHEMA = """
create table if not exists recall(key text primary key, kind text, ref text, title text, text text,
                                  hash text, vec blob, updated real);
create index if not exists recall_kind on recall(kind);
"""


@dataclass
class Hit:
    kind: str       # fact, chat or vault
    ref: str        # fact id, message id, or note path#n
    title: str      # vault: the note's title and its status/updated line; chat: the date
    text: str
    score: float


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
    def __init__(self, mem, embedder, vault_dir: Path | str | None = None):
        self.mem, self.e = mem, embedder
        self.vault = Path(vault_dir) if vault_dir else None
        self._lock = threading.Lock()       # one sync at a time
        self._keys: list[str] = []
        self._rows: list[tuple[str, str, str, str]] = []   # kind, ref, title, text, matching _keys
        self._mat = np.zeros((0, 1), dtype=np.float32)
        self.ready = False
        self.failed = False
        with mem.lock:
            mem.db.executescript(SCHEMA)
            mem.db.commit()

    # ---------- keeping the index current ----------
    def _wanted(self, kinds: tuple[str, ...]) -> dict[str, tuple[str, str, str, str]]:
        want: dict[str, tuple[str, str, str, str]] = {}
        if "fact" in kinds:
            for f in self.mem.facts():
                if f.get("topic") not in CORE_TOPICS:
                    want[f"fact:{f['id']}"] = ("fact", str(f["id"]), f.get("topic") or "", f["text"])
        if "chat" in kinds:
            msgs = self.mem.messages_since(0, limit=100000, visible_only=True)
            seen: set[str] = set()
            for i, m in enumerate(msgs):
                # Device commands (the reply did something) and one-liners ("is that 20") tell nothing about him.
                nxt = msgs[i + 1] if i + 1 < len(msgs) and msgs[i + 1]["role"] != "user" else None
                if m["role"] != "user" or len(m["text"].split()) < 5 or (nxt and (nxt.get("kind") == "fast" or nxt.get("actions"))):
                    continue
                if m["text"].lower().strip() in seen:
                    continue
                seen.add(m["text"].lower().strip())
                text = f"George: {m['text'][:500]}" + (f"\nYou: {nxt['text'][:400]}" if nxt else "")
                when = time.strftime("%d %b %Y", time.localtime(m["ts"]))
                want[f"chat:{m['id']}"] = ("chat", str(m["id"]), when, text)
        if "vault" in kinds and self.vault:
            for ref, title, text in vault_chunks(self.vault):
                want[f"vault:{ref}"] = ("vault", ref, title, text)
        if "journal" in kinds:
            for e in self.mem.journal(limit=100000):
                when = time.strftime("%a %d %b %Y", time.localtime(e["ts"]))
                for n, piece in enumerate(journal_pieces(e["notes"])):
                    want[f"journal:{e['id']}#{n}"] = ("journal", f"{e['id']}#{n}", f"{e['title']}, {when}",
                                                      f"Work journal, {when}: {e['title']}\n{piece}")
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
            have = {r[0]: r[1] for r in self.mem.db.execute(
                f"select key, hash from recall where kind in ({','.join('?' * len(kinds))})", kinds)}
        gone = [k for k in have if k not in want]
        todo = [k for k, v in want.items() if have.get(k) != _hash(v[2] + "\n" + v[3])]
        n = 0
        for i in range(0, len(todo), 64):
            batch = todo[i:i + 64]
            vecs = self.e.embed([want[k][3] for k in batch])
            now = time.time()
            with self.mem.lock:
                self.mem.db.executemany(
                    "insert or replace into recall(key,kind,ref,title,text,hash,vec,updated) values(?,?,?,?,?,?,?,?)",
                    [(k, *want[k], _hash(want[k][2] + "\n" + want[k][3]), v.astype(np.float32).tobytes(), now)
                     for k, v in zip(batch, vecs)])
                self.mem.db.commit()
            n += len(batch)
        if gone:
            with self.mem.lock:
                self.mem.db.executemany("delete from recall where key=?", [(k,) for k in gone])
                self.mem.db.commit()
        if n or gone or not self.ready:
            self._load()
        if n or gone:
            log.info("recall index: %d embedded, %d removed, %d in all", n, len(gone), len(self._keys))
        return n

    def _load(self) -> None:
        with self.mem.lock:
            rows = self.mem.db.execute("select key, kind, ref, title, text, vec from recall order by key").fetchall()
        self._keys = [r[0] for r in rows]
        self._rows = [(r[1], r[2], r[3], r[4]) for r in rows]
        self._mat = np.stack([np.frombuffer(r[5], dtype=np.float32) for r in rows]) if rows else np.zeros((0, 1), np.float32)
        self.ready = True

    # ---------- searching ----------
    def search(self, query: str, k: int = TOP_K, min_score: float = MIN_SCORE,
               skip_chat_after: int | None = None, band: float | None = None,
               skip_refs: set[str] | None = None) -> list[Hit]:
        """The closest pieces to `query`. skip_chat_after: leave out chat from this message id on;
        skip_refs: leave out these message ids (either way, it's already in the conversation Claude reads)."""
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
            kind, ref, title, text = self._rows[i]
            if kind == "chat" and ((skip_chat_after is not None and int(ref) >= skip_chat_after)
                                   or (skip_refs and ref in skip_refs)):
                continue
            out.append(Hit(kind, ref, title, text, s))
        return out


def format_hits(hits: list[Hit], limit: int = NOTE_CHARS) -> str:
    lines = []
    for h in hits:
        if h.kind == "fact":
            lines.append(f"- F{h.ref}" + (f" [{h.title}]" if h.title else "") + f": {h.text}")
        elif h.kind == "chat":
            lines.append(f"- Past chat, {h.title}:\n  " + h.text[:limit].replace("\n", "\n  "))
        elif h.kind == "journal":
            lines.append(f"- His work journal, \"{h.title}\":\n  " + h.text[:limit].replace("\n", "\n  "))
        else:
            body = h.text if len(h.text) <= limit else h.text[:limit].rsplit(" ", 1)[0] + "…"
            lines.append(f"- His note \"{h.title}\":\n  " + body.replace("\n", "\n  "))
    return "\n".join(lines)
