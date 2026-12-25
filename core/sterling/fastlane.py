"""Fast lane: instant device commands, with no AI call and no cost.

Only short, unambiguous commands for a device that is actually connected ("lights off", "pause",
"volume up"), or for the screen in front of him ("show me the dashboard"). Everything else, including questions
("what's today?"), small talk ("night"), reminders and anything that needs judgement, goes to Claude, which can do all
of these properly. parse() only recognises a command; Actions carries it out.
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


# Each kind of command needs this kind of device connected; without one the words go to Claude.
NEEDS = {"lights": "light", "heating": "heating", "music": "media", "set_volume": "media"}

_RULES: list[tuple[str, str, dict]] = [
    (r"(?:turn |switch )?(?:the )?lights? (?:off|out)|(?:turn|switch) (?:the )?lights? off|(?:turn|switch) off (?:the )?lights?|kill (?:the )?lights?|lights out", "lights", {"on": False}),
    (r"(?:turn |switch )?(?:the )?lights? on|(?:turn|switch) on (?:the )?lights?", "lights", {"on": True}),
    (r"dim (?:the )?lights?", "lights", {"on": True, "brightness": 30}),
    (r"(?:brighten (?:the )?lights?|lights? (?:to )?full(?: brightness)?)", "lights", {"on": True, "brightness": 100}),
    # Only while an alarm is going off (the hub checks); a bare "stop" then means the alarm too.
    (r"(?:stop|turn off|switch off) (?:the )?alarm|alarm off", "alarm", {"action": "stop"}),
    (r"snooze(?: (?:the )?alarm)?", "alarm", {"action": "snooze"}),
    (r"pause(?: (?:the )?music)?|stop (?:the )?music", "music", {"action": "pause"}),
    (r"stop", "music", {"action": "pause", "bare": True}),  # only when something is playing
    (r"(?:play|resume)(?: (?:the |some )?music)?", "music", {"action": "play"}),
    (r"(?:next|skip)(?: (?:this |the )?(?:song|track))?", "music", {"action": "next"}),
    (r"previous(?: (?:song|track))?|(?:last|previous) (?:song|track)", "music", {"action": "previous"}),
    (r"(?:turn )?(?:the )?volume up", "music", {"action": "volume_up"}),
    (r"(?:turn )?(?:the )?volume down", "music", {"action": "volume_down"}),
    (r"(?:turn (?:the )?)?heating up", "heating", {"delta": 1}),
    (r"(?:turn (?:the )?)?heating down", "heating", {"delta": -1}),
    # The Jabra speakerphone's mic (the voice service, not Home Assistant). Speech-to-text may write "jabber".
    (r"mute (?:the )?jabb?(?:ra|er)(?: mic| microphone)?", "jabra", {"muted": True}),
    (r"un-?mute (?:the )?jabb?(?:ra|er)(?: mic| microphone)?", "jabra", {"muted": False}),
    (r"so(?:ph|f)(?:ie|y|i)(?:'?s| is) here", "sophie", {}),   # the scene; speech-to-text spells her name several ways
    # The work journal (journal.py): while an entry is open, everything else he says is only written down.
    (r"(?:start|begin|open|new)(?: a| my| the)?(?: work)? journal(?: entry)?|(?:start|begin) journalling", "journal", {"action": "start"}),
    (r"(?:end|stop|finish|close|save)(?: the| my)?(?: work)? journal(?: entry)?|(?:end|stop) journalling", "journal", {"action": "end"}),
]
# Moving the screen he's asking from; the hub checks this screen really has it. Things that are also there in the room take
# only words for looking: "go to bed", "open the window" and "bring up the lights" aren't about the screen.
_LOOK = r"(?:show(?: me)?|zoom in on|look at)(?: the| my| your)? "
_OPEN = r"(?:show(?: me)?|zoom in on|look at|open|bring up|pull up|go to|take me to)(?: the| my| your)? "
_RULES += [
    (rf"(?:{_OPEN})?dashboard|{_OPEN}(?:everything|whole lot)", "show", {"what": "dash"}),
    (rf"{_LOOK}(?:room|clock|bedroom)|(?:close|hide)(?: the| that| this)?(?: dashboard| screen)?|(?:go )?back to (?:the )?(?:room|clock|normal)", "show", {"what": "calm"}),
    (rf"(?:{_LOOK}|(?:open|go to)(?: the| my)? )(?:music|sound ?bar|speaker|song)(?: controls)?", "show", {"what": "music"}),
    (rf"{_LOOK}(?:lights?|lamp)(?: controls)?", "show", {"what": "light"}),
    (rf"{_LOOK}bed|{_OPEN}alarms?", "show", {"what": "bed"}),
    (rf"{_LOOK}window|{_OPEN}(?:weather|forecast)", "show", {"what": "window"}),
    (rf"{_LOOK}(?:radiator|heating)", "show", {"what": "heating"}),
    (rf"{_OPEN}(?:own )?(?:controls|settings)", "show", {"what": "sterling"}),
]
# One example phrase per kind of fixed command (a test checks each one really parses to its kind).
EXAMPLES = {
    "lights": ["lights off", "lights to 30%", "dim the lights"],
    "heating": ["heating to 21", "heating up"],
    "music": ["pause", "play", "next track", "previous track", "volume up", "volume down"],
    "jabra": ["mute Jabra", "unmute Jabra"],
    "voice_volume": ["voice volume 40"],
    "sophie": ["Sophie's here"],
    "journal": ["start my work journal", "end journal"],
    "show": ["show me the dashboard", "show me the music"],
}

_RULES_C = [(re.compile(p), n, a) for p, n, a in _RULES]

_BRIGHT = re.compile(r"(?:set |turn )?(?:the )?lights? (?:to |at )?(\d{1,3}) ?(?:%|percent)?|(?:set |dim )?(?:the )?lights? to (\d{1,3})")
_HEAT = re.compile(r"(?:set |turn )?(?:the )?heating (?:to |at |up to |down to )?(\d{1,2}(?:\.5)?)(?: ?degrees|°)?")
_SPEAKER = re.compile(r"(play|pause) (.+)")
# Sterling's own speaking volume, not the music's: "voice volume 40", "set your voice volume to 40%".
# ("Sterling's voice..." arrives as "'s voice...": clean() has already taken off "sterling".)
_VOICE = re.compile(r"(?:set |turn )?(?:'s |your |the )?(?:speaking )?voice volume (?:to |at )?(\d{1,3}) ?(?:%|percent)?")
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


_DAYS = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
_DAY = re.compile(r"\b(?:on )?(mon|tues?|wed(?:nes)?|thu(?:rs)?|fri|sat(?:ur)?|sun)(?:day)?\b")
_CLOCK = re.compile(r"(?<![\w:.])(?:at )?(\d{1,2})(?:[:.](\d{2}) ?(am|pm)?| ?(am|pm))(?![\w:])")


def due_at(when: str, now: dt.datetime) -> float | None:
    """The timestamp Claude's 'when' means, or None if any of it isn't understood or it has passed: a guess here is a
    reminder at the wrong time. An exact date and time, or the everyday ways of saying one. now: local, no timezone."""
    t = re.sub(r"\s+", " ", when.strip().lower()).strip(" .,")
    if re.match(r"\d{4}-\d\d-\d\d", t):
        try:
            due = dt.datetime.fromisoformat(t.upper())
        except ValueError:
            return None
        if len(t) == 10:
            due = due.replace(hour=9)   # a day with no time: in the morning, as for "tomorrow"
        due = due.astimezone().timestamp()   # no timezone given: the clock on the wall that day
        return due if due > now.timestamp() else None
    if _IN.fullmatch(t):
        return parse_when(t, now.astimezone())[1]
    this_day = re.search(r"\b(?:today|tonight)\b", t)
    t = re.sub(r"\btoday\b", "", t).strip(" ,")
    # "8pm" and "20:00" need no "at" when Claude writes them
    t = re.sub(r"\s+", " ", _CLOCK.sub(lambda m: f" at {m[1]}:{m[2] or '00'}{m[3] or m[4] or ''} ", t)).strip(" ,")
    if (d := _DAY.search(t)) and not re.search(r"\b(?:next|last|tomorrow|tonight)\b", t):
        at = _AT.fullmatch((t[:d.start()] + " " + t[d.end():]).strip(" ,"))
        if not at:
            return None
        h, mins, ampm = int(at[2]), int(at[3] or 0), at[4]
        if h > 23 or mins > 59 or (ampm and not 1 <= h <= 12) or (not ampm and not at[3] and h <= 12):
            return None   # "Friday at 6": morning or evening?
        h = h % 12 + 12 if ampm == "pm" else h % 12 if ampm == "am" else h
        ahead = (next(i for i, x in enumerate(_DAYS) if x.startswith(d[1][:3])) - now.weekday()) % 7
        due = (now + dt.timedelta(days=ahead)).replace(hour=h, minute=mins, second=0, microsecond=0)
        return (due if due > now else due + dt.timedelta(days=7)).timestamp()
    left, due = parse_when(t, now)
    if left or due is None or (this_day and dt.datetime.fromtimestamp(due).date() != now.date()):
        return None
    return due


def _strip(body: str, m: re.Match) -> str:
    out = (body[: m.start()] + body[m.end():]).strip()
    out = re.sub(r"^(?:to |about )", "", out)
    out = re.sub(r"\s+(?:to)$", "", out)
    return re.sub(r"\s+", " ", out).strip(" ,")


def parse(text: str, speakers: dict[str, str] | None = None) -> Intent | None:
    """speakers maps each connected speaker's name to its id, for "play <speaker>" and "pause <speaker>".
    The hub still checks the device is connected (and, for a bare "stop", that something is playing)."""
    t = clean(text)
    if not t:
        return None
    m = _BRIGHT.fullmatch(t)
    if m:
        return Intent("lights", {"on": True, "brightness": int(m.group(1) or m.group(2))})
    m = _HEAT.fullmatch(t)
    if m:
        return Intent("heating", {"temp": float(m.group(1))})
    m = _VOICE.fullmatch(t)
    if m:
        return Intent("voice_volume", {"percent": min(100, int(m.group(1)))})
    for rx, name, args in _RULES_C:
        if rx.fullmatch(t):
            return Intent(name, dict(args))
    m = _SPEAKER.fullmatch(t)
    if m and speakers:
        by_name = {re.sub(r"\s+", " ", n.lower().strip()): eid for n, eid in speakers.items()}
        if m.group(2) in by_name:
            return Intent("music", {"action": m.group(1), "target": by_name[m.group(2)]})
    return None
