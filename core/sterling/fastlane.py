"""Fast lane: fixed phrases handled instantly, with no AI call and no cost.

parse() only recognises a command; Actions carries it out. Anything not matched goes to Claude.
"""
from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

FILLER = re.compile(r"^(?:(?:um+|uh+|erm*|er|so|right|hey|ok|okay)[, ]+)*(?:sterling[, ]*)?|(?:,? please|,? sterling|,? thanks|,? thank you)$")


@dataclass
class Intent:
    name: str
    args: dict = field(default_factory=dict)


def clean(text: str) -> str:
    t = text.lower().strip().replace("\u2019", "'").replace("\u2018", "'")
    t = re.sub(r"\blight's\b", "lights", t)  # speech-to-text writes "lights off" as "light's off"
    t = re.sub(r"[!?.]+$", "", t).strip()
    for _ in range(2):
        t = FILLER.sub("", t).strip(" ,")
    return re.sub(r"\s+", " ", t)


_RULES: list[tuple[str, str, dict]] = [
    (r"(?:turn |switch )?(?:the )?lights? (?:off|out)|(?:turn|switch) (?:the )?lights? off|(?:turn|switch) off (?:the )?lights?|kill (?:the )?lights?|lights out|night", "lights", {"on": False}),
    (r"(?:turn |switch )?(?:the )?lights? on|(?:turn|switch) on (?:the )?lights?", "lights", {"on": True}),
    (r"dim (?:the )?lights?", "lights", {"on": True, "brightness": 30}),
    (r"(?:brighten (?:the )?lights?|lights? (?:to )?full(?: brightness)?|full brightness)", "lights", {"on": True, "brightness": 100}),
    (r"(?:pause|stop)(?: (?:the )?music)?", "music", {"action": "pause"}),
    (r"(?:play|resume)(?: (?:the |some )?music)?", "music", {"action": "play"}),
    (r"(?:next|skip)(?: (?:this |the )?(?:song|track))?", "music", {"action": "next"}),
    (r"(?:previous|go back)(?: (?:song|track))?|last (?:song|track)", "music", {"action": "previous"}),
    (r"(?:turn )?(?:the )?volume up", "music", {"action": "volume_up"}),
    (r"(?:turn )?(?:the )?volume down", "music", {"action": "volume_down"}),
    (r"(?:turn (?:the )?)?heating up|(?:make it )?warmer|i'?m cold", "heating", {"delta": 1}),
    (r"(?:turn (?:the )?)?heating down|(?:make it )?cooler|i'?m (?:too )?hot", "heating", {"delta": -1}),
    (r"what(?:'s| is) the time|what time is it", "time", {}),
    (r"what(?:'s| is) (?:the |today'?s )?date(?: today)?|what day is it(?: today)?|what(?:'s| is) today", "date", {}),
    (r"how(?:'s| is| are) (?:my |the )?upgrades? (?:going|doing|getting on)|upgrade status|(?:any )?news on (?:my |the )?upgrades?", "upgrades", {}),
    (r"what (?:else )?can you (?:do|control)(?: (?:in|for) (?:this|the|my) room| here| for me)?", "abilities", {}),
    (r"what(?:'s| is) (?:on |next)(?: (?:today|tomorrow))?|what(?:'s| is) on (?:today|tomorrow)|what(?:'s| is) my next (?:event|thing)", "calendar", {}),
]
# One example phrase per kind of fixed command (a test checks each one really parses to its kind).
# Used to tell the upgrade-idea generator what already works without AI.
EXAMPLES = {
    "lights": ["lights off", "lights to 30%", "dim the lights"],
    "heating": ["heating to 21", "I'm cold"],
    "music": ["pause", "play", "next track", "previous track", "volume up", "volume down"],
    "time": ["what's the time"],
    "date": ["what's the date", "what day is it"],
    "upgrades": ["how's my upgrade going"],
    "calendar": ["what's next", "what's on tomorrow"],
    "remind": ["remind me to stretch in 20 minutes"],
    "abilities": ["what can you do"],
}

_RULES_C = [(re.compile(p), n, a) for p, n, a in _RULES]

_BRIGHT = re.compile(r"(?:set |turn )?(?:the )?lights? (?:to |at )?(\d{1,3}) ?(?:%|percent)?|(?:set |dim )?(?:the )?lights? to (\d{1,3})")
_HEAT = re.compile(r"(?:set |turn )?(?:the )?heating (?:to |at |up to |down to )?(\d{1,2}(?:\.5)?)(?: ?degrees|°)?")
_SPEAKER = re.compile(r"(play|pause) (.+)")
_REMIND = re.compile(r"remind me (?:to |about )?(.+)")
_IN = re.compile(r"\bin (\d+|an?|half an) ?(minutes?|mins?|hours?|hrs?)\b")
_AT = re.compile(r"\b(?:(tomorrow|tonight) )?at (\d{1,2})(?::(\d{2}))? ?(am|pm)?\b(?: (tomorrow|tonight))?")
_TOMORROW = re.compile(r"\btomorrow\b")


def parse_when(body: str, now: dt.datetime) -> tuple[str, float | None]:
    """Pull a time phrase out of a reminder. Returns (what to remind, due timestamp or None)."""
    m = _IN.search(body)
    if m:
        n, unit = m.group(1), m.group(2)
        qty = 0.5 if n == "half an" else 1 if n in ("a", "an") else int(n)
        delta = dt.timedelta(hours=qty) if unit.startswith(("hour", "hr")) else dt.timedelta(minutes=qty)
        return _strip(body, m), (now + delta).timestamp()
    m = _AT.search(body)
    if m:
        day_word = m.group(1) or m.group(5)
        h, mins, ampm = int(m.group(2)), int(m.group(3) or 0), m.group(4)
        if h > 23 or mins > 59:
            return body, None
        if ampm == "pm" and h < 12:
            h += 12
        elif ampm == "am" and h == 12:
            h = 0
        base = now + dt.timedelta(days=1) if day_word == "tomorrow" else now
        due = base.replace(hour=h, minute=mins, second=0, microsecond=0)
        if day_word != "tomorrow" and due <= now:
            if not ampm and h < 12 and due.replace(hour=h + 12) > now:
                due = due.replace(hour=h + 12)
            else:
                due += dt.timedelta(days=1)
        if day_word == "tonight" and due.hour < 12:
            due = due.replace(hour=due.hour + 12)
        return _strip(body, m), due.timestamp()
    m = _TOMORROW.search(body)
    if m:
        due = (now + dt.timedelta(days=1)).replace(hour=9, minute=0, second=0, microsecond=0)
        return _strip(body, m), due.timestamp()
    return body, None


def _strip(body: str, m: re.Match) -> str:
    out = (body[: m.start()] + body[m.end():]).strip()
    out = re.sub(r"^(?:to |about )", "", out)
    out = re.sub(r"\s+(?:to)$", "", out)
    return re.sub(r"\s+", " ", out).strip(" ,")


def parse(text: str, now: dt.datetime | None = None, speakers: dict[str, str] | None = None) -> Intent | None:
    """speakers maps each connected speaker's name to its id, for "play <speaker>" and "pause <speaker>"."""
    now = now or dt.datetime.now().astimezone()
    t = clean(text)
    if not t:
        return None
    m = _REMIND.fullmatch(t)
    if m:
        what, due = parse_when(m.group(1), now)
        return Intent("remind", {"text": what, "due": due})
    m = _BRIGHT.fullmatch(t)
    if m:
        return Intent("lights", {"on": True, "brightness": int(m.group(1) or m.group(2))})
    m = _HEAT.fullmatch(t)
    if m:
        return Intent("heating", {"temp": float(m.group(1))})
    for rx, name, args in _RULES_C:
        if rx.fullmatch(t):
            return Intent(name, dict(args))
    m = _SPEAKER.fullmatch(t)
    if m and speakers:
        by_name = {re.sub(r"\s+", " ", n.lower().strip()): eid for n, eid in speakers.items()}
        if m.group(2) in by_name:
            return Intent("music", {"action": m.group(1), "target": by_name[m.group(2)]})
    return None
