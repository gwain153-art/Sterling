"""The background memory pass: when the conversation goes quiet, a cheap model reads what was said since
last time and files any durable facts or standing rules Sterling missed, updating existing facts instead
of duplicating them. When the recent chat has grown past its budget, the oldest part is folded into a
running summary, and the recent history starts after it (so the history Claude reads stays small and its
start stays fixed between passes, which keeps the prompt cache warm).

Only George's own words count as evidence. Nothing is filed from Sterling's replies, web pages, calendar
text or anything else, and nothing that looks like a password, number or code is ever stored.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import time

from . import costs
from .brain import HISTORY_TOKENS, TOPICS, est_tokens
from .memory import DEFAULT_CHAT
from .privacy import looks_secret

log = logging.getLogger("sterling.memorypass")

QUIET = 600                 # seconds without a message before the pass runs
COMPACT_AT = 0.8            # fold older chat into the summary once history passes this share of its budget
KEEP_AFTER = 0.4            # ...keeping about this share as recent history

SYSTEM = """You keep the long-term memory of Sterling, George's home assistant.
You get what Sterling already knows (facts and standing rules, with ids), and the new conversation.

File only what George himself said about himself, in his own messages (lines starting "George:"):
- facts: durable things about him: who he is, work, routine, people in his life, preferences, plans with dates.
  Write each as a short sentence in the third person ("Works nights at St Thomas' on Tuesdays.").
  If what he says changes, contradicts or replaces a known fact (a new job, a move, a changed plan), put the
  corrected fact in update_facts with that fact's id. Never add a second fact on the same subject.
  Turn relative dates ("Sunday", "next week") into real dates using the time of his message.
  Skip anything already known, small talk, one-off requests, moods and device commands.
  Never file anything about devices, gadgets, Sterling itself, its setup, upgrades or what's connected:
  Sterling sees its room live. A fact must still be worth knowing about George as a person in a month.
- rules: standing instructions to Sterling ("from now on…", "always…", "never…", "stop…", "don't tell me
  about…", "less of that") that are not already in the rules. Write them as instructions to Sterling.
Never infer, guess or embellish. Never file anything from Sterling's lines. Never file passwords, PINs,
card or bank numbers, codes or keys. When in doubt, leave it out; empty lists are the normal answer.

letdowns: times in the new conversation when Sterling let George down, so the cause can be fixed: it said it
did something that hadn't happened (he says it isn't playing or working), did the wrong thing or misunderstood
him, made him repeat or rephrase himself, or he is plainly frustrated with it. Sterling's lines show in [brackets]
what its tools actually did. One entry each: request = what he wanted, in his words; what = what went wrong and
the likely cause, in one sentence. Not when Sterling rightly said it can't do something, or when he simply
changed his mind, and never from lines marked (private). Empty is normal.

summary: only when there is a "Leaving the recent history" section: rewrite the running summary so it also
covers those messages, in at most 200 words of plain prose (what was discussed, decided, asked for,
promised). Otherwise return the current summary unchanged."""

SCHEMA = {
    "type": "object",
    "properties": {
        "add_facts": {"type": "array", "items": {"type": "object", "properties": {
            "text": {"type": "string"}, "topic": {"type": "string", "enum": TOPICS}},
            "required": ["text", "topic"], "additionalProperties": False}},
        "update_facts": {"type": "array", "items": {"type": "object", "properties": {
            "id": {"type": "integer"}, "text": {"type": "string"}},
            "required": ["id", "text"], "additionalProperties": False}},
        "add_rules": {"type": "array", "items": {"type": "object", "properties": {"text": {"type": "string"}},
                                                  "required": ["text"], "additionalProperties": False}},
        "letdowns": {"type": "array", "items": {"type": "object", "properties": {
            "request": {"type": "string"}, "what": {"type": "string"}},
            "required": ["request", "what"], "additionalProperties": False}},
        "summary": {"type": "string"},
    },
    "required": ["add_facts", "update_facts", "add_rules", "letdowns", "summary"],
    "additionalProperties": False,
}


def _did(m: dict) -> str:
    """What Sterling's tools actually did on that turn, e.g. " [did: Playing X on Soundbar. | FAILED: ...]"."""
    acts = [("" if a.get("ok", True) else "FAILED: ") + str(a.get("r", ""))[:160] for a in m.get("actions") or [] if a.get("r")]
    return f" [did: {' | '.join(acts[:4])}]" if acts and m["role"] != "user" else ""


def _lines(msgs: list[dict]) -> str:
    return "\n".join(f"[{dt.datetime.fromtimestamp(m['ts']).astimezone():%a %d %b %Y %H:%M}] "
                     f"{'(private) ' if m.get('private') else ''}{'George' if m['role'] == 'user' else 'Sterling'}: {m['text'][:600]}{_did(m)}"
                     for m in msgs)


def _norm(t: str) -> str:
    return " ".join(t.lower().strip(" .").split())


class MemoryPass:
    def __init__(self, memory, brain, settings):
        self.mem, self.brain, self.s = memory, brain, settings
        self.busy = False

    def _since_cursor(self) -> list[dict]:
        return self.mem.messages_since(int(self.mem.get("facts_cursor", "0") or 0))

    def _overflow(self) -> tuple[list[dict], int | None]:
        """Messages to fold into the summary, and the new start of the recent history (or [], None).
        Only the default chat is summarised: the other chats each keep their own history (facts from every chat
        are still filed, from _since_cursor)."""
        after = int(self.mem.get("history_from", "0") or 0)
        msgs = self.mem.messages_since(after, limit=2000, chat=DEFAULT_CHAT)
        if sum(est_tokens(m["text"]) + 8 for m in msgs) <= HISTORY_TOKENS * COMPACT_AT:
            return [], None
        keep, total = len(msgs), 0
        for i in range(len(msgs) - 1, -1, -1):
            total += est_tokens(msgs[i]["text"]) + 8
            if total > HISTORY_TOKENS * KEEP_AFTER:
                break
            keep = i
        while keep < len(msgs) and msgs[keep]["role"] != "user":  # start the recent history on George's turn
            keep += 1
        if keep <= 0 or keep >= len(msgs):
            return [], None
        return msgs[:keep], msgs[keep - 1]["id"]

    def due(self, now: float | None = None) -> bool:
        if self.busy or not self.brain.available or self.mem.tokens_this_month() >= self.s.monthly_token_cap:
            return False
        last = self.mem.last_message()
        if not last or (now or time.time()) - last["ts"] < QUIET:
            return False
        return any(m["role"] == "user" for m in self._since_cursor()) or self._overflow()[1] is not None

    async def run(self) -> dict:
        """One pass. Returns what changed: {"facts": n, "rules": n, "summary": bool}."""
        self.busy = True
        try:
            new = self._since_cursor()
            leaving, cut = self._overflow()
            facts, rules, summary = self.mem.facts(), self.mem.rules(), self.mem.get("summary", "") or ""
            prompt = ["Known facts:"] + [f"- F{f['id']} [{f['topic']}]: {f['text']}" for f in facts] + (["- none"] if not facts else [])
            prompt += ["\nStanding rules:"] + [f"- R{r['id']}: {r['text']}" for r in rules] + (["- none"] if not rules else [])
            prompt += [f"\nCurrent summary:\n{summary or '(none yet)'}"]
            if leaving:
                prompt += ["\nLeaving the recent history (fold these into the summary):", _lines(leaving)]
            prompt += ["\nNew conversation since the last pass:", _lines(new) or "(none)"]
            resp = await self.brain.client.messages.create(
                model=self.s.background_model, max_tokens=4000, system=SYSTEM,
                messages=[{"role": "user", "content": "\n".join(prompt)}],
                output_config={"effort": "medium", "format": {"type": "json_schema", "schema": SCHEMA}})
            costs.charge(self.mem, self.s.background_model, resp.usage)
            raw = "".join(b.text for b in resp.content if b.type == "text")
            out = json.loads(raw) if raw else {}
            changed = self.apply(out, facts, rules)
            if leaving and cut is not None and isinstance(out.get("summary"), str) and out["summary"].strip():
                self.mem.set("summary", out["summary"].strip()[:2000])
                self.mem.set("history_from", cut)
                changed["summary"] = True
            if new:
                self.mem.set("facts_cursor", new[-1]["id"])
            log.info("memory pass: %s", changed)
            return changed
        except Exception as e:  # network, bad JSON: try again next quiet spell
            log.warning("memory pass failed: %s", e)
            return {"facts": 0, "rules": 0, "summary": False}
        finally:
            self.busy = False

    def apply(self, out: dict, facts: list[dict], rules: list[dict]) -> dict:
        known_f = {f["id"]: _norm(f["text"]) for f in facts}
        seen = set(known_f.values())   # old and new wording both count as already known
        known_r = {_norm(r["text"]) for r in rules}
        n_f = n_r = 0
        for u in out.get("update_facts") or []:
            text = " ".join(str(u.get("text", "")).split())[:400]
            if u.get("id") in known_f and text and not looks_secret(text) and _norm(text) != known_f[u["id"]]:
                self.mem.update_item("facts", int(u["id"]), text)
                seen.add(_norm(text))
                n_f += 1
        for a in out.get("add_facts") or []:
            text = " ".join(str(a.get("text", "")).split())[:400]
            if not text or looks_secret(text) or _norm(text) in seen:
                continue
            self.mem.add_fact(text, a.get("topic") if a.get("topic") in TOPICS else "other", source="background")
            seen.add(_norm(text))
            n_f += 1
        for a in out.get("add_rules") or []:
            text = " ".join(str(a.get("text", "")).split())[:400]
            if not text or looks_secret(text) or _norm(text) in known_r:
                continue
            self.mem.add_rule(text, source="background")
            known_r.add(_norm(text))
            n_r += 1
        n_l = 0
        for x in (out.get("letdowns") or [])[:5]:
            what = " ".join(str(x.get("what", "")).split())[:400]
            if what and not looks_secret(what) and self.mem.add_failure("letdown", what, str(x.get("request", ""))[:300]):
                n_l += 1
        return {"facts": n_f, "rules": n_r, "summary": False, **({"letdowns": n_l} if n_l else {})}
