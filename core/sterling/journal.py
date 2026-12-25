"""The work journal: George talks, Sterling writes it down, then tidies it into notes.

An entry is open from "start my work journal" (or the Start button) until "end journal" (or End). While it's open,
what he says is only written down, never answered:
- through the Jabra: when it was started by voice or on the wall, the voice service sends everything it hears
  (no wake word needed) and the hub adds it here;
- on the phone: he types or dictates (the keyboard's mic) in the Work journal section.
At the end, Claude tidies the transcript into notes in his own plain words and gives it a short title. The entry is
saved with the date and time, the notes and the original transcript (memory.py, table `journal`), and goes into
the recall index so Sterling can be asked about it. Without Claude the transcript is saved as it is.

The open entry is kept in memory's kv too, so a restart in the middle of one loses nothing.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import re
import time

from . import costs
from .actions import Result, fail
from .recall import with_dates

log = logging.getLogger("sterling.journal")

MAX_TOKENS = 8000
MAX_CHARS = 60000          # the most one entry's transcript keeps
TITLE_WORDS = 7
OPEN_KEY = "journal_open"

SYSTEM = """You turn George's spoken work journal into tidy notes. He dictated it, so the transcript has filler words,
false starts, repeats and speech-to-text mistakes.

- Keep his meaning and his own plain wording. Write it in the first person, as he said it. British English.
- Take out filler (um, like, you know, sort of), repeats and false starts. Fix a mis-heard word only when it's obvious.
- Don't add anything he didn't say: no advice, no interpretation, no praise, no conclusions, no action points he
  didn't give.
- Short paragraphs; use "- " bullet points only where he lists things.
- No AI-sounding phrasing: never "In summary", "Overall", "Key takeaways", "It's worth noting", "delve", "navigate",
  "journey". No headings, no bold, no emojis.
- title: 3 to 7 plain words on what the entry is about, e.g. "Ward handover and the new rota". No date, no full stop."""

SCHEMA = {
    "type": "object",
    "properties": {"title": {"type": "string"}, "notes": {"type": "string"}},
    "required": ["title", "notes"], "additionalProperties": False,
}


def when(ts: float) -> str:
    """The date and time an entry shows, e.g. "Mon 21 Dec 2026, 18:05"."""
    return dt.datetime.fromtimestamp(ts).astimezone().strftime("%a %d %b %Y, %H:%M")


def plain_title(text: str) -> str:
    """A title from the first few words of the first sentence, when Claude can't write one."""
    first = re.split(r"[.!?\n]", text.strip(), maxsplit=1)[0]
    words = re.findall(r"[\w'’-]+", first)[:TITLE_WORDS]
    t = " ".join(words)
    return (t[:1].upper() + t[1:]) if t else "Journal entry"


def item(e: dict) -> dict:
    """An entry as a list shows it."""
    return {"id": e["id"], "title": e["title"], "when": when(e["ts"]), "ts": e["ts"],
            "preview": " ".join(e["notes"].split())[:140]}


def full(e: dict) -> dict:
    return {**item(e), "notes": e["notes"], "transcript": e["transcript"]}


class Journal:
    def __init__(self, memory, brain, settings):
        self.mem, self.brain, self.s = memory, brain, settings
        self.active = False
        self.jabra = False          # the voice service writes down everything it hears
        self.lines: list[str] = []
        self.since: float | None = None
        self.busy = False           # writing up the notes
        try:
            saved = json.loads(self.mem.get(OPEN_KEY, "") or "null")
        except ValueError:
            saved = None
        if isinstance(saved, dict):
            self.active, self.jabra = True, bool(saved.get("jabra"))
            self.lines = [str(x) for x in saved.get("lines", [])]
            self.since = float(saved.get("since") or time.time())

    def _keep(self) -> None:
        self.mem.set(OPEN_KEY, json.dumps({"jabra": self.jabra, "lines": self.lines, "since": self.since}) if self.active else "")

    def state(self) -> dict:
        return {"on": self.active, "jabra": self.jabra, "busy": self.busy, "lines": self.lines[-40:],
                "since": when(self.since) if self.since else ""}

    # ---------- an entry ----------
    def start(self, jabra: bool = False) -> Result:
        if self.busy:
            return fail("I'm still writing up your last entry. Give me a moment.")
        if self.active:
            self.jabra = self.jabra or jabra
            self._keep()
            return Result("Your work journal is already open. Carry on, and say \"end journal\" when you're done.", ["Journal"])
        self.active, self.jabra, self.lines, self.since = True, jabra, [], time.time()
        self._keep()
        how = "Go ahead, I'm writing it down." if jabra else "Type or dictate it in the Work journal section."
        return Result(f"Work journal started. {how} Say \"end journal\" when you're done.", ["Journal"], changed=True)

    def add(self, text: str) -> bool:
        text = " ".join(str(text).split())
        if not self.active or self.busy or not text:
            return False
        if sum(len(x) + 1 for x in self.lines) + len(text) > MAX_CHARS:
            return False
        self.lines.append(text)
        self._keep()
        return True

    def discard(self) -> Result:
        if not self.active or self.busy:
            return fail("There's no journal entry open.")
        self.active, self.jabra, self.lines, self.since = False, False, [], None
        self._keep()
        return Result("Journal entry thrown away. Nothing was saved.", ["Journal"], changed=True)

    async def end(self) -> tuple[Result, int | None]:
        """Close the entry and save it, tidied. Returns the reply and the new entry's id (None if nothing was saved)."""
        if self.busy:
            return Result("I'm already writing up your notes."), None
        if not self.active:
            return fail("There's no journal entry open. Say \"start my work journal\" to begin one."), None
        transcript = "\n".join(self.lines).strip()
        since = self.since or time.time()
        if not transcript:
            self.active, self.jabra, self.since = False, False, None
            self._keep()
            return Result("Journal closed. You didn't say anything, so nothing was saved.", ["Journal"], changed=True), None
        self.busy, self.jabra = True, False   # stop writing down straight away, while the notes are written
        try:
            title, notes = await self.tidy(transcript)
            jid = self.mem.add_journal(title, notes, transcript, ts=since)
        finally:
            self.busy = False
        self.active, self.lines, self.since = False, [], None
        self._keep()
        return Result(f"Saved to your work journal: \"{title}\".", ["Journal"], changed=True), jid

    async def tidy(self, transcript: str) -> tuple[str, str]:
        """(title, notes) from Claude; the first words and the transcript as it is if that isn't possible."""
        fallback = plain_title(transcript), transcript
        if not self.brain.available or self.mem.tokens_this_month() >= self.s.monthly_token_cap:
            return fallback
        try:
            resp = await self.brain.client.messages.create(
                model=self.s.background_model, max_tokens=MAX_TOKENS, system=SYSTEM,
                messages=[{"role": "user", "content": f"Today is {dt.date.today():%A %d %B %Y}. The transcript:\n\n{transcript}"}],
                output_config={"effort": "low", "format": {"type": "json_schema", "schema": SCHEMA}})
            costs.charge(self.mem, self.s.background_model, resp.usage)
            out = json.loads("".join(b.text for b in resp.content if b.type == "text") or "{}")
        except Exception as e:   # network, auth, not JSON
            log.warning("journal notes failed, saving the transcript as it is: %s", e)
            return fallback
        title = " ".join(str(out.get("title", "")).split()).strip(" .\"'")[:80]
        notes = str(out.get("notes", "")).strip()
        return title or fallback[0], notes or transcript

    # ---------- past entries ----------
    def list(self, query: str = "", day: str = "") -> list[dict]:
        return [item(e) for e in self.mem.journal(query, day)]

    def get(self, jid: int) -> dict | None:
        e = self.mem.journal_entry(jid)
        return full(e) if e else None

    def search(self, query: str = "", day: str = "", limit: int = 5) -> Result:
        """Claude's journal tool: entries by keyword and/or date, newest first, with their notes."""
        day = (day or "").strip()
        if day and not re.fullmatch(r"\d{4}-\d{2}(-\d{2})?", day):
            return fail("Give the date as YYYY-MM-DD, or YYYY-MM for a month.")
        found = self.mem.journal(query, day, limit=max(1, min(limit, 20)))
        if not found:
            return Result("No work journal entries match that.")
        return Result("\n\n".join(f"[{when(e['ts'])}] {e['title']}\n{with_dates(e['notes'][:3000])}" for e in found))
