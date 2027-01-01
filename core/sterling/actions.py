"""Everything Sterling can do to the room. Used by both the fast lane and Claude's tools.

Every device reply is built from the device's discovered name. Nothing here assumes a device exists:
if the room has none of a kind, the action says so and changes nothing.
"""
from __future__ import annotations

import asyncio
import contextvars
import datetime as dt
import json
import logging
import re
import unicodedata
from difflib import SequenceMatcher
from email.utils import parseaddr
import time
from dataclasses import dataclass, field

from . import apps as app_names
from .gmail import CONNECT_PATH, TZ as GOOGLE_TZ, UNTRUSTED, GmailError, NeedsSignIn, NoCalendarList, reply_line, valid_addresses
from .gmail import TIDY, TIDY_MAX, fmt_email as gmail_fmt_email, fmt_list as gmail_fmt_list, fmt_tidy as gmail_fmt_tidy
from . import audience
from .audience import KEPT, quiet_topic
from .browser import Browser, BrowserError
from .fastlane import NEEDS, due_at, parse as parse_command
from .home import QUEUE_PAGE, RESTARTED as HA_RESTARTED, WAITS, HomeDown, HomeError, Superseded, Wait, hours_between, no_wait
from .host import NEEDS_APPROVAL, SERVICES, SETTINGS, Host
from . import control, jobs as jobs_
from .modes import MODES_MAX, Modes, NAME_MAX, PHRASES_MAX, key as mode_key
from .plans import PLANS_MAX, TASK_MAX, Plans
from .upgrades import ACTIVE, WORDS

REMIND = ["Reminders", "Phone"]
CAL = ["Calendar"]
log = logging.getLogger("sterling.actions")
_ASKER: contextvars.ContextVar[tuple] = contextvars.ContextVar("asker", default=("", False, False))
HA = "Home Assistant"
NONE_OF = {"light": "There's no light connected, so I can't do that.",
           "heating": "There's no heating connected, so I can't do that.",
           "media": "There's no speaker connected, so I can't do that."}
# The "last command" label on a speaker tile. It's what Sterling sent, not what the speaker is doing
# (HomePod status isn't read back), and it goes once the speaker has had no commands for an hour.
MUSIC_IDLE = 3600
MUSIC_GRACE = 4         # wait this long for music before replying; slower than that, it carries on in the background
HA_GRACE = 3            # a button waits this long for Home Assistant to recover; after that, it carries on in the background
DROPPED = "Dropped that for a newer request."
MUSIC_HOLD = 60         # after Spotify didn't answer, send it nothing more for this many seconds
FOLLOW_DELAY = 10       # similar songs are queued this long after a song starts, so they can't slow its start
SPOTIFY_SETTLE = 3      # seconds after stopping a stuck Spotify stream before playing again
AUTO_MUSIC = (3, 600)   # watch_music restarts a stopped speaker at most this many times in this many seconds
MA_RESTART_GAP = 150    # music failing restarts Music Assistant at most once in this many seconds
MA_RECONNECT = (60, 3)  # after that restart, wait up to this many seconds for it to answer, checking this often
RESTARTED = "(still failing after restarting Music Assistant)"
SPOTIFY_WAIT = (30, 3)  # before playing, wait up to this many seconds for Spotify to be connected, checking this often
NOT_READY = "Spotify is still reconnecting"
CONFIRM_WAIT = (8, 1)   # after "play", check for up to this many seconds, this often, that the speaker really is playing
PLAYLIST_CLOSE = 0.85   # how alike a playlist's name must be to what George said to play it without an exact match
PLAYLIST_CHECK = (3, 2) # after adding a song, look for it in the playlist this many times, this many seconds apart
LIBRARY = {"track": "liked songs", "album": "saved albums", "artist": "followed artists"}   # what each kind is saved as
DELETE_WAIT = 600       # his yes to deleting a playlist counts for this many seconds after he was asked
NEW_ARTISTS = 20        # how many artists are checked for new releases at a time, as Spotify limits requests
QUEUE_SHOWN = 30        # how many queued songs are listed at once
PLAYLIST_SHOWN = 30     # and how many of a playlist's songs
SLEEP_MAX, SLEEP_LATE = 720, 600 # the longest sleep timer (minutes), and how long after its time it still pauses the music (seconds)
TITLE_CLOSE = 0.85     # the same for an upgrade's title, and how alike two titles are when one is probably a repeat
DETAILS_CLOSE = 0.7     # and how much of their wording two upgrades' details share when one is probably a repeat
TITLE_FILLER = {"a", "an", "the", "to", "on", "in", "for", "of", "and", "add"}   # words that don't tell two upgrades apart
SONG_CHOICES = 8        # how many versions of a song Claude is given to pick from
MUSIC_POLL = 30         # while the Soundbar plays, look at what's on this often (seconds), for the play history
PLAY_SETTLE = 5         # Music Assistant's queue can show the old song for a moment after a new one starts
ASKED, RADIO = "asked for", "radio follow-on"   # how a song in the history started (or "alarm", "Sophie's here")
# Times of day for the play history: days from today, and the hours from and to (past 24 is after midnight).
MUSIC_WINDOWS = {"today": (0, 0, 24), "this morning": (0, 0, 12), "this afternoon": (0, 12, 18), "this evening": (0, 17, 24),
                 "tonight": (0, 17, 28), "yesterday": (-1, 0, 24), "yesterday morning": (-1, 0, 12),
                 "yesterday afternoon": (-1, 12, 18), "yesterday evening": (-1, 17, 24), "last night": (-1, 18, 28)}
WAKE_KELVIN = 2700   # the wake-up light: warm white,
WAKE_FADE = 60       # fading up to bright over this many seconds
# The colour cycle: red, orange, yellow, green, blue, purple, pink and back to red, each fading into the next.
CYCLE_COLOURS = [[255, 0, 0], [255, 120, 0], [255, 230, 0], [0, 255, 0], [0, 60, 255], [140, 0, 255], [255, 0, 150]]
CYCLE_SPEED = (1, 60, 5)   # seconds to fade from one colour to the next: fastest, slowest, default
DUCK_TO, DUCK_LEAST, DUCK_ABOVE = 0.3, 5, 10   # the music while he and Sterling talk: this share of its volume, but no lower, and left alone if it's this quiet
LIBRARY_ORDER = {"newest": "timestamp_added_desc", "recent": "last_played_desc", "most_played": "play_count_desc"}   # Music Assistant's names
SOPHIE_LIGHT, SOPHIE_MUSIC = ([255, 0, 0], 40), "Earned It by The Weeknd"   # the "Sophie's here" scene: light colour and percent, song
ALARM_WINDOW = 600  # an alarm still goes off this long after its time (e.g. after a restart); later, it's missed
ALARM_MUSIC = "Morning Motivation"   # what an alarm plays until George picks his own default
ALARM_VOLUME = (5, 40)   # the alarm music starts quiet and ramps up to this,
ALARM_VOLUMES = (5, 100)          # or whatever he picks for that alarm, in this range,
ALARM_RAMP, ALARM_STEPS = 60, 6   # over this many seconds, in this many steps
SNOOZE = 9           # minutes
ALARM_RINGING = 3600  # "stop" means the alarm for this long after it went off
ALONE = {"own": "I'll build what you ask for straight away, and one idea of my own a day.",
         "asked": "I'll build what you ask for straight away, but none of my own ideas.",
         "tap": "Every upgrade waits for your tap again."}
ALONE_A_DAY = 8      # upgrades built without a tap: they use his Claude allowance
DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
FULL_DAY = "%A %d %B %Y"
MUSIC_WORDS = {"play": "play", "pause": "pause", "next": "next", "previous": "previous",
               "volume_up": "volume up", "volume_down": "volume down"}


@dataclass
class Result:
    reply: str
    route: list[str] = field(default_factory=list)
    changed: bool = False
    ok: bool = True  # False when nothing was done
    kind: str = "chat"  # how the reply is logged: chat, fast, error (see memory.py)
    actions: list = field(default_factory=list)  # what tools actually did: [{"r": result text, "ok": bool}]
    card: dict | None = None  # the same facts for a screen to show beside the answer: {"kind", "items"...}, see hub.shown


def fmt_time(ts: float) -> str:
    t = dt.datetime.fromtimestamp(ts).astimezone()
    now = dt.datetime.now().astimezone()
    day = "" if t.date() == now.date() else ("tomorrow " if t.date() == (now + dt.timedelta(days=1)).date() else t.strftime("%a %d %b "))
    return f"{day}{t:%H:%M}".strip()


def fmt_due(ts: float) -> str:
    """A reminder's stored time, e.g. "18:00 tomorrow". Used for the reply and the reminder captions."""
    t = dt.datetime.fromtimestamp(ts).astimezone()
    now = dt.datetime.now().astimezone()
    day = "today" if t.date() == now.date() else ("tomorrow" if t.date() == (now + dt.timedelta(days=1)).date() else t.strftime("%a %d %b"))
    return f"{t:%H:%M} {day}"


def fmt_event(room) -> str:
    if not room.calendar:
        return "No calendar is connected."
    if not room.next_event:
        return "Nothing in the calendar for the next two days."
    when = room.next_event_when
    try:
        t = dt.datetime.fromisoformat(when)
        if t.tzinfo is None:
            t = t.astimezone()
        label = fmt_time(t.timestamp()) if "T" in when else t.strftime("%a %d %b")
    except ValueError:
        label = when
    return f"{room.next_event}, {label}." if label else f"{room.next_event}."


def cal_past(e: dict, now: dt.datetime) -> bool:
    """Whether a calendar event has ended. One with no end is over once it has started (all day: once its day is)."""
    try:
        if e.get("all_day"):   # Google's all-day end is the day after
            end = dt.date.fromisoformat(e["end"][:10]) if e.get("end") else dt.date.fromisoformat(e["start"][:10]) + dt.timedelta(days=1)
            return end <= now.date()
        return dt.datetime.fromisoformat(e.get("end") or e["start"]).astimezone() <= now
    except (ValueError, KeyError):
        return False


def cal_label(e: dict, day: dt.date, now: dt.datetime) -> str:
    """How far off an event starting on that day is, in words: "today", "in 3 days", "2 days ago, past"."""
    n = (day - now.date()).days
    label = {0: "today", 1: "tomorrow", -1: "yesterday"}.get(n) or (f"in {n} days" if n > 0 else f"{-n} days ago")
    if cal_past(e, now):
        return f"{label}, past"
    return f"started {label}, still on" if n < 0 else label


def mode_steps(m: dict) -> str:
    return "; ".join(x["tool"] + " " + json.dumps(x["args"]) for x in m["steps"])


def fmt_cal(e: dict, now: dt.datetime | None = None) -> str:
    """One calendar event for Claude, e.g. "Mon 14 Dec 09:00-10:00: Dentist", "Mon 14 Dec-Wed 16 Dec: Trip (all day)".
    With now, the dates are in full and labelled: "Monday 14 December 2026 (tomorrow) 09:00-10:00: Dentist"."""
    day = "%A %d %B %Y" if now else "%a %d %b"
    try:
        t = dt.datetime.fromisoformat(e["start"]).astimezone()
        when = t.strftime(day) + (f" ({cal_label(e, t.date(), now)})" if now else "") + ("" if e.get("all_day") else t.strftime(" %H:%M"))
        if e.get("end") and e.get("all_day"):
            last = dt.date.fromisoformat(e["end"][:10]) - dt.timedelta(days=1)  # Google's all-day end is the day after
            if last > t.date():
                when += last.strftime(f"-{day}")
        elif e.get("end"):
            u = dt.datetime.fromisoformat(e["end"]).astimezone()
            when += u.strftime("-%H:%M" if u.date() == t.date() else f"-{day} %H:%M")
    except (ValueError, KeyError):
        when = e.get("start", "")
    return f"{when}: {KEPT if e.get('kept') else e.get('summary', '')}" + (" (all day)" if e.get("all_day") else "")


def cal_days(e: dict) -> tuple[dt.date, dt.date]:
    """The first and last day of an event. One that runs past midnight but lasts under a day counts as its first day."""
    start = dt.datetime.fromisoformat(e["start"]).astimezone()
    if not e.get("end"):
        return start.date(), start.date()
    end = dt.datetime.fromisoformat(e["end"]).astimezone()
    if e.get("all_day"):   # Google's all-day end is the day after
        return start.date(), max(start.date(), end.date() - dt.timedelta(days=1))
    return start.date(), end.date() if end - start >= dt.timedelta(days=1) else start.date()


def cal_span(e: dict) -> tuple[dt.datetime, dt.datetime]:
    """When an event starts and ends by the house clock. One with no length still takes up its first minute."""
    start = dt.datetime.fromisoformat(e["start"]).astimezone()
    end = dt.datetime.fromisoformat(e["end"]).astimezone() if e.get("end") else start + dt.timedelta(days=1 if e.get("all_day") else 0)
    return start, max(end, start + dt.timedelta(minutes=1))


def cal_overlap(a: dict, b: dict) -> bool:
    """Whether two events share any time. One that ends just as the other starts doesn't."""
    try:
        (a0, a1), (b0, b1) = cal_span(a), cal_span(b)
    except (ValueError, KeyError):
        return False
    return a0 < b1 and b0 < a1


# How George puts a date when he changes an event. Loose: a guess, or a weekend, which could be either day or both.
_LOOSE = re.compile(r"\b(?:i (?:think|guess|suppose|reckon)|maybe|perhaps|probably|possibly|some ?time|not sure|or so|weekend)\b", re.I)
_YES = re.compile(r"\s*(?:yes|yeah|yep|yup|correct|exactly|perfect|sure|ok|okay|go ahead|do it|that'?s (?:right|it))\b", re.I)
_MONTH = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*"
_DAY_NAMED = re.compile(
    r"\b(?:mon(?:day)?|tue(?:s(?:day)?)?|wed(?:nesday)?|thu(?:rs?(?:day)?)?|fri(?:day)?|sat(?:urday)?|sun(?:day)?|today|tonight|tomorrow"
    r"|\d{1,2}(?:st|nd|rd|th)|\d{1,2} (?:of )?" + _MONTH + r"|" + _MONTH + r" \d{1,2}|\d{1,2}/\d{1,2}|\d{4}-\d\d-\d\d"
    r"|\w+(?:teenth|tieth)|(?:twenty|thirty)[- ](?:first|second|third|\w+th)|(?:christmas|boxing|new year'?s) (?:day|eve)"
    r"|(?:a|one|two|three|four|five|six|\d+) (?:more |extra )?(?:day|night|week|fortnight|month)s?)\b", re.I)
_ORDINALS = ("first second third fourth fifth sixth seventh eighth ninth tenth eleventh twelfth thirteenth fourteenth fifteenth "
             "sixteenth seventeenth eighteenth nineteenth twentieth").split()


def _in_full(text: str, days, weekday: bool = False) -> bool:
    """Whether the text gives every one of these days by number (or in words, as said aloud) and month, and by weekday too."""
    def has(d: dt.date) -> bool:
        word = (_ORDINALS[d.day - 1] if d.day <= 20 else "thirtieth" if d.day == 30 else
                f"{'twenty' if d.day < 30 else 'thirty'}[- ]{_ORDINALS[d.day % 10 - 1]}")
        number = rf"(?<![\d:])0?{d.day}(?:st|nd|rd|th)?(?![\d:])\b|(?<!twenty[- ])(?<!thirty[- ])\b{word}\b"
        return bool(re.search(number, text, re.I) and re.search(rf"\b(?:{d:%b}|{d:%B})\b", text, re.I)
                    and (not weekday or re.search(rf"\b{d:%A}\b", text, re.I)))
    return all(has(d) for d in days)


def date_agreed(days, said: str, reply: str = "", before: str = "") -> bool:
    """Whether George has settled on these days for an event. said: his latest words; reply: what Sterling said just
    before them; before: what he had said before that."""
    if _in_full(said, days):
        return True
    loose = bool(_LOOSE.search(said))
    if _in_full(reply, days, weekday=True) and (_YES.match(said) or not loose):
        return True
    if loose:
        return False
    # "Friday", then "What time?", then "3pm": the day he gave before Sterling's question still stands
    return bool(_DAY_NAMED.search(said) or ("?" in reply and _DAY_NAMED.search(before) and not _LOOSE.search(before)))


# Google Calendar's event colours (colorId), by their names in Google and plain ones.
COLOURS = {"lavender": "1", "sage": "2", "grape": "3", "flamingo": "4", "banana": "5", "tangerine": "6", "peacock": "7",
           "graphite": "8", "blueberry": "9", "basil": "10", "tomato": "11", "light purple": "1", "light green": "2",
           "purple": "3", "pink": "4", "yellow": "5", "orange": "6", "light blue": "7", "turquoise": "7", "teal": "7",
           "grey": "8", "gray": "8", "blue": "9", "dark blue": "9", "green": "10", "dark green": "10", "red": "11"}
COLOUR_NAMES = {"1": "lavender", "2": "sage", "3": "grape", "4": "flamingo", "5": "banana", "6": "tangerine", "7": "peacock",
                "8": "graphite", "9": "blueberry", "10": "basil", "11": "tomato"}
class BadInput(ValueError):
    """Something Claude passed that can't be used; the message says why, plainly."""


WEEKDAYS = ["MO", "TU", "WE", "TH", "FR", "SA", "SU"]
DAY_NAMES = dict(zip(WEEKDAYS, ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]))
FREQS = {"day": "DAILY", "daily": "DAILY", "week": "WEEKLY", "weekly": "WEEKLY", "month": "MONTHLY", "monthly": "MONTHLY",
         "year": "YEARLY", "yearly": "YEARLY"}


def rrule(r: dict) -> str:
    """A repeat rule from Claude ({"every": "week", "interval": 1, "days": ["mon", "wed"], "until": "YYYY-MM-DD" or
    "count": 10}) as Google's RRULE line. ValueError with a plain reason if it doesn't make sense."""
    freq = FREQS.get(str(r.get("every") or ("week" if r.get("days") else "")).lower().strip())
    if not freq:
        raise BadInput("Say how often it repeats: every day, week, month or year.")
    parts = [f"FREQ={freq}"]
    if int(r.get("interval") or 1) > 1:
        parts.append(f"INTERVAL={int(r['interval'])}")
    if r.get("days"):
        days = [str(d).strip().upper()[:2] for d in r["days"]]
        if not all(d in WEEKDAYS for d in days):
            raise BadInput("I couldn't read those days. Use mon, tue, wed, thu, fri, sat, sun.")
        parts.append("BYDAY=" + ",".join(sorted(set(days), key=WEEKDAYS.index)))
    if r.get("until") and r.get("count"):
        raise BadInput("A repeat ends on a date or after a number of times, not both.")
    if r.get("until"):
        try:
            parts.append("UNTIL=" + dt.date.fromisoformat(str(r["until"])[:10]).strftime("%Y%m%dT235959Z"))
        except ValueError:
            raise BadInput("I couldn't read when the repeat ends. Use YYYY-MM-DD.")
    elif r.get("count"):
        parts.append(f"COUNT={max(1, int(r['count']))}")
    return "RRULE:" + ";".join(parts)


def fmt_repeat(recurrence: list[str]) -> str:
    """Google's RRULE in words, e.g. "repeats every week on Mon, Wed until 31 Dec 2026"."""
    rule = next((x[6:] for x in recurrence if x.startswith("RRULE:")), "")
    if not rule:
        return ""
    p = dict(kv.split("=", 1) for kv in rule.split(";") if "=" in kv)
    unit = {"DAILY": "day", "WEEKLY": "week", "MONTHLY": "month", "YEARLY": "year"}.get(p.get("FREQ", ""), p.get("FREQ", "").lower())
    n = int(p.get("INTERVAL", "1") or 1)
    out = f"repeats every {unit}" if n == 1 else f"repeats every {n} {unit}s"
    if p.get("BYDAY"):
        out += " on " + ", ".join(DAY_NAMES.get(d[-2:], d) for d in p["BYDAY"].split(","))
    if p.get("UNTIL"):
        try:
            out += " until " + dt.datetime.strptime(p["UNTIL"][:8], "%Y%m%d").strftime("%d %b %Y").lstrip("0")
        except ValueError:
            pass
    elif p.get("COUNT"):
        out += f", {p['COUNT']} times"
    return out


def fmt_cal_full(e: dict, now: dt.datetime | None = None) -> str:
    """fmt_cal plus what else is set on a Google event: repeat, reminders, colour, guests, calendar."""
    out = [fmt_cal(e, now)]
    if e.get("location"):
        out.append(f"at {e['location']}")
    if e.get("recurrence"):
        out.append(fmt_repeat(e["recurrence"]))
    elif e.get("series"):
        out.append("one occurrence of a repeating event")
    if e.get("reminders") is not None:
        out.append("no reminders" if not e["reminders"] else
                   "reminders " + ", ".join(f"{m} min" for m in e["reminders"]) + " before")
    if e.get("colour"):
        out.append(f"colour {COLOUR_NAMES.get(e['colour'], e['colour'])}")
    if e.get("attendees"):
        out.append("guests " + ", ".join(e["attendees"]) + " (no invitations emailed)")
    if e.get("calendar_name"):
        out.append(f"in his \"{e['calendar_name']}\" calendar")
    return "; ".join(x for x in out if x)


def spotify_busy(err: str) -> bool:
    """Music Assistant refused because Spotify's one stream is still held (usually by a stuck earlier song)."""
    return "simultaneous streams" in err or "concurrent source streams" in err


def music_failure(err: str) -> str:
    """What to tell George when the music didn't do what he asked. Home Assistant itself was fine: the music side
    (Music Assistant, Spotify) is what fails, so say that rather than blaming Home Assistant."""
    if NOT_READY in err:
        return f"{NOT_READY}, so the music didn't start."
    if RESTARTED in err:
        return ("The music didn't work, and it still didn't after I restarted Music Assistant to clear Spotify. "
                "Give it a few minutes before trying again.")
    if spotify_busy(err):
        return ("Spotify is stuck on an old stream (it allows one at a time) and stopping it didn't free it. "
                "Restarting Music Assistant clears it.")
    if "Timeout" in err or "Connect" in err:
        return ("Spotify didn't answer in time, so the music may not start. It's probably limiting requests: "
                "give it a few minutes before trying again.")
    if "-> 5" in err or "-> 4" in err:
        return ("Music Assistant couldn't do that: it couldn't find it, or Spotify is busy or still reconnecting. "
                "Try again in a minute.")
    return "I couldn't reach the music for that."


def last_sent(action: str, ts: float, now: float) -> str:
    """E.g. "Last sent: pause, 5 min ago"."""
    mins = int((now - ts) // 60)
    return f"Last sent: {MUSIC_WORDS.get(action, action)}, {'just now' if mins < 1 else f'{mins} min ago'}"


def _artists(x: dict) -> str:
    return ", ".join(a.get("name", "") for a in x.get("artists") or [] if isinstance(a, dict) and a.get("name"))


def _item(x: dict) -> str:
    """One Spotify item for Claude: "Do I Wanna Know? by Arctic Monkeys (AM)"."""
    if not isinstance(x, dict):
        return str(x)
    s = x.get("name") or "?"
    if by := _artists(x):
        s += f" by {by}"
    alb = x.get("album")
    if isinstance(alb, dict) and alb.get("name") and alb.get("name") != x.get("name"):
        s += f" ({alb['name']})"
    if x.get("owner"):
        s += f" (by {x['owner']})"
    return s


# Signs that a song isn't the original studio recording. "live" only counts outside the title proper ("Live Forever").
_LIVE = re.compile(r"\blive (?:at|in|from|on)\b|[(\[-]\s*live\b|\blive$|unplugged|in concert", re.I)
_REMASTER = re.compile(r"remaster", re.I)
_COVER = re.compile(r"\bcovers?\b|\btribute\b|originally performed|made famous|in the style of", re.I)
_KARAOKE = re.compile(r"karaoke|backing track|instrumental|sing.?along", re.I)


def song_marks(x: dict) -> list[str]:
    """Which of live, remastered, cover and karaoke a Spotify song looks like, going by its wording."""
    title, album = x.get("name") or "", (x.get("album") or {}).get("name") or ""
    extra = " ".join([x.get("version") or ""] + re.findall(r"[(\[][^)\]]*[)\]]| - .*", title))   # "(Live)", " - 2011 Remaster"
    every = f"{extra} | {album} | {_artists(x)}"
    return [mark for mark, yes in (("live", re.search(r"\blive\b", extra, re.I) or _LIVE.search(extra) or _LIVE.search(album)),
                                   ("remastered", _REMASTER.search(f"{extra} | {album}")),
                                   ("cover", _COVER.search(every)), ("karaoke", _KARAOKE.search(every))) if yes]


def song_label(x: dict) -> str:
    """A song with its artist, album and year: "Hallelujah by Leonard Cohen, from the album Various Positions (1984)"."""
    title, version, album = x.get("name") or "?", x.get("version") or "", x.get("album") or {}
    if version and version.lower() not in title.lower():
        title += f" ({version})"
    year = next((str(v)[:4] for s in (album, x) for v in (s.get("year"), s.get("release_date")) if v), "")
    return (f"{title} by {_artists(x) or 'an unnamed artist'}"
            + (f", from the album {album['name']}" if album.get("name") else ", album not given") + (f" ({year})" if year else ""))


def same_song(a: dict, b: dict) -> bool:
    """Whether two of Music Assistant's songs are the same one: the same uri, or the same id on a music service."""
    def ids(x: dict) -> set:
        return {x["uri"]} if x.get("uri") else set()
    def on(x: dict) -> set:
        return {(m.get("provider_domain"), m["item_id"]) for m in x.get("provider_mappings") or [] if m.get("item_id")}
    return bool(ids(a) & ids(b) or on(a) & on(b))


def in_library(x: dict) -> bool:
    """Whether one of Music Assistant's items is saved in George's library. Music Assistant also keeps things that only came
    along with something else (the artist of a saved album), and marks those in_library false."""
    flags = [m.get("in_library") for m in x.get("provider_mappings") or []]
    return (x.get("provider") == "library" or str(x.get("uri") or "").startswith("library://")) and (True in flags or False not in flags)


def service_uri(x: dict) -> str:
    """An item's uri on Spotify, even if it came with its library one. "" if it isn't there."""
    uri = str(x.get("uri") or "")
    if not uri.startswith("library://"):
        return uri
    m = next((m for m in x.get("provider_mappings") or [] if m.get("provider_domain") == "spotify" and m.get("item_id")), None)
    return f"{m.get('provider_instance') or 'spotify'}://{uri.split('://')[1].split('/')[0]}/{m['item_id']}" if m else ""


def released(x: dict) -> tuple[str, int]:
    """When an album came out: (YYYY-MM-DD or "" if only the year is known, year or 0)."""
    day = str((x.get("metadata") or {}).get("release_date") or x.get("release_date") or "")[:10]
    day = day if re.fullmatch(r"\d{4}-\d\d-\d\d", day) else ""
    return day, int(day[:4] if day else x.get("year") or 0)


def music_window(when: str,now: dt.datetime) -> tuple[float, float] | None:
    """The start and end of "last night", "this morning", a date (YYYY-MM-DD)... None if it can't be read."""
    when = " ".join(when.lower().split())
    day, (off, start, end) = now.date(), MUSIC_WINDOWS.get(when, (0, 0, 24))
    if when == "tonight" and now.hour < 4:   # still the same night
        off = -1
    if when not in MUSIC_WINDOWS:
        try:
            day = dt.date.fromisoformat(when)
        except ValueError:
            return None
    midnight = dt.datetime.combine(day, dt.time()) + dt.timedelta(days=off)
    return tuple((midnight + dt.timedelta(hours=h)).timestamp() for h in (start, end))


def _plain(text: str) -> str:
    """For finding a song by words: lower case, without accents or apostrophes ("Beyoncé" / "beyonce")."""
    return re.sub(r"[\u0300-\u036f'’]", "", unicodedata.normalize("NFKD", text.lower()))


def _mmss(s) -> str:
    s = int(s or 0)
    return f"{s // 60}:{s % 60:02d}"


def names(devs) -> str:
    n = [d.name for d in devs]
    return n[0] if len(n) == 1 else ", ".join(n[:-1]) + " and " + n[-1]


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def fail(text: str, route=None) -> Result:
    return Result(text, route or [], ok=False)


def name_score(want: str, name: str) -> float:
    """How alike two playlist names are, 0-1: spelling, case, punctuation and emoji don't matter, and a name
    that contains every word George said scores high ("pilates mix" / "Pink Pilates Princess Mix")."""
    w, n = _norm_name(want), _norm_name(name)
    if not w or not n:
        return 0.0
    if w == n:
        return 1.0
    ratio = SequenceMatcher(None, w, n).ratio()
    ws, ns = set(w.split()), set(n.split())
    near = sum(1 for x in ws if x in ns or any(SequenceMatcher(None, x, y).ratio() >= 0.8 for y in ns))
    return max(ratio, 0.9 * near / len(ws) if near == len(ws) else 0.6 * near / len(ws))


def title_score(a: str, b: str) -> float:
    """How alike two upgrade titles are, 0-1, whichever is the longer: "Add a weather tile" / "Weather tile on the wall"."""
    a, b = (" ".join(w for w in _norm_name(t).split() if w not in TITLE_FILLER) for t in (a, b))
    return max(name_score(a, b), name_score(b, a))


def same_upgrade(a: dict, b: dict) -> bool:
    """Probably the same upgrade: much the same title, or details that share most of their words."""
    if title_score(a.get("title", ""), b.get("title", "")) >= TITLE_CLOSE:
        return True
    x, y = (set(_norm_name(i.get("details") or "").split()) - TITLE_FILLER for i in (a, b))
    return min(len(x), len(y)) >= 8 and len(x & y) / len(x | y) >= DETAILS_CLOSE


def _ago(seconds: float) -> str:
    m = max(0, int(seconds // 60))
    return "just now" if m < 1 else f"{m} min ago" if m < 60 else f"{m // 60} h ago" if m < 48 * 60 else f"{m // 1440} days ago"


def _norm_name(name: str) -> str:
    """For comparing playlist names: lower case, letters and digits only, British and American spellings alike."""
    t = re.sub(r"[^a-z0-9]+", " ", name.lower())
    t = re.sub(r"(?<=[a-z])our\b", "or", t)      # favourite -> favorite, colour -> color
    return " ".join(t.replace("favourit", "favorit").split())


class Actions:
    def __init__(self, home, memory, settings, upgrades=None):
        self.home, self.mem, self.s = home, memory, settings
        self.upgrades = upgrades  # set by the hub (Part 5: self-upgrades)
        self.jobs = None          # big jobs for Claude Code (jobs.Jobs), set by the hub
        self.plans = Plans(memory)
        self.modes = Modes(memory)
        self.ducked = self._was_ducked()   # the music, turned down while the voice listens or speaks
        self.last_music: dict[str, tuple[str, float]] = {}  # entity -> (action, time), in memory only
        self._was_playing: set[str] = set()   # speakers playing at the last background tick (watch_music)
        self._auto_music: dict[str, list[float]] = {}   # entity -> times watch_music restarted it (see AUTO_MUSIC)
        self._busy_until = 0.0                # Spotify still stuck after a stop: don't pile more requests on it till then
        self._busy_why = ""                   # the error that started that hold
        self._ma_restarted = 0.0              # when music failing last restarted Music Assistant (see MA_RESTART_GAP)
        self._sleep = asyncio.sleep
        self._music_job: asyncio.Task | None = None   # the play request under way (it may outlive the reply)
        self._music_key: tuple | None = None          # what it's playing, so asking again doesn't start it again
        self._follow: asyncio.Task | None = None      # queueing similar songs after a single one
        self._songs: dict[str, str] = {}   # uri -> label of the songs choose_music has offered Claude, in memory only
        self._found_items: dict[str, str] = {}   # the same for what save_music has offered
        self._deleting: dict[str, tuple] = {}    # playlist id -> (where the chat was, time) when he was asked to confirm
        self._played_from: dict = {}     # how the Soundbar's music started, for the play history (see _note_track)
        self._polled = 0.0                 # when note_playing last looked
        self.on_music_late = None          # async (text, asker): music failed after the reply had gone, set by the hub
        # The voice service (Jabra speakerphone), set by the hub: is it connected, and send it a message.
        self.voice_on = lambda: False
        self.host = Host(getattr(settings, "host_socket", None))
        home.restart = lambda: self.host.ask("restart", service="homeassistant")
        home.on_newer = self._newer
        self.browser = Browser(self.host, getattr(settings, "browser_cdp", ""))
        self.screen = None            # async (night=, reload=) -> None: the hub's side of screen_control
        self.to_voice = None
        self.ideas_status = lambda: ""   # how thinking up upgrade ideas is going, in a line (Ideas.status), set by the hub
        self.places = lambda: {}      # what the screen he's asking from can show, and
        self.go = None                # async (which) -> Result: move it there; both set by the hub
        self.ringing: dict | None = None   # the alarm going off now: {"id", "speaker", "since"}, in memory only
        self.gmail = None                  # George's Google account: Gmail and Calendar (gmail.Gmail), set by the hub
        self.on_calendar = lambda: None    # the hub refreshes the wall's calendar panel after an edit
        self.light_commands = 0            # counts every light command, so the hub's away check can tell George made one
        self.cycle: dict | None = None     # the colour cycle running now: {"task", "ids", "seconds"}, in memory only
        self.alarms_back = self._check_saved_alarms()   # what to say on the wall if alarms had gone missing; the hub clears it

    @property
    def room(self):
        return self.home.room

    @property
    def asker(self) -> tuple:
        """Who asked: (device kind, private, answer aloud), set by the hub for each request. Each request sees its
        own: chats can be answering at the same time as someone presses a button."""
        return _ASKER.get()

    @asker.setter
    def asker(self, who: tuple) -> None:
        _ASKER.set(who)

    # ---------- the audience: what this answer may have, and the marks on what's made for it (audience.py) ----------
    @property
    def private(self) -> bool:
        return bool(self.asker[1])

    @property
    def offered(self) -> dict:
        """What this answer may be given that he hasn't asked for."""
        return audience.offered(*self.asker[:2])

    @property
    def asked(self) -> dict:
        """What it may look up once he has."""
        return audience.asked(*self.asker[:2])

    def marks(self, text: str, topic: str = "") -> dict:
        """The marks on something made now: private if the chat is, and quiet if it's about money or health, unless he asked
        for it in the room (then that's where it comes up)."""
        quiet = topic in audience.QUIET_TOPICS or bool(quiet_topic(text))
        return {"private": self.private, "quiet": quiet and not audience.in_room(self.asker[0])}

    def _hush(self, items: list[dict], *words: str, quiet: bool = False) -> list[dict]:
        """A list for this answer: something quiet keeps its place in it but not its words. quiet: he's asked for those."""
        if quiet or self.offered["include_quiet"]:
            return items
        return [{**x, **dict.fromkeys(words, ""), words[0]: KEPT} if x.get("quiet") else x for x in items]

    @staticmethod
    def _left(every: list, mine: list) -> str:
        """The line about what's private and so left out of a list: how many, never what they are."""
        n = len(every) - len(mine)
        return f" ({n} private left out: he can ask in a private chat on his phone.)" if n else ""

    def _approval(self, title: str, detail: str, action: dict) -> str:
        """Put something in George's approvals. Returns where he'll find it."""
        marks = self.marks(f"{title}\n{detail}")
        self.mem.add_approval(title, detail, action, **marks)
        return "his phone's Inbox, and not on the wall" if any(marks.values()) else "phone Inbox or the wall"

    def _pick(self, kind: str, target: str | None, default_all: bool):
        """Resolve which devices an action is for. Returns (devices, error Result or None)."""
        devs = self.room.of(kind)
        if not devs:
            return [], fail(NONE_OF[kind])
        if target:
            d = self.room.find(target, kind)
            if d is None:
                return [], fail(f"I can't see anything called {target}. Connected: {names(devs)}.")
            return [d], None
        return (devs if default_all else devs[:1]), None

    async def _do(self, calls, route, ok: str, music: bool = False) -> Result:
        down, dropped = None, 0
        try:
            for c in calls:
                try:
                    await c
                except HomeDown as e:   # the others are still asked, so each is noted as unfinished
                    e.lost = (down.lost if down else []) + e.lost
                    down = e
                except Superseded:
                    dropped += 1
        except HomeError as e:
            for c in calls:
                c.close()  # don't leave unawaited coroutines behind
            return fail(music_failure(str(e)) if music else "I couldn't reach Home Assistant for that.", route)
        if down:
            raise down
        if dropped and dropped == len(calls):
            raise Superseded(ok)
        return Result(ok + (" Except where a newer command replaced it." if dropped else ""), route, changed=True)

    # ---------- when Home Assistant stops answering (home.py recovers it; this says what happened) ----------
    async def patiently(self, coro, lost: str = "", background: bool = False) -> Result:
        """Something George asked for, which may wait while Home Assistant is reconnected or restarted. The result says so.
        lost: what to note as unfinished if it stays down and the command itself doesn't say. background: for the buttons and
        fixed commands, which are done one at a time: don't hold the next one up, as it may be the one that replaces this."""
        if WAITS.get() is not None:
            return await self._told(coro, lost)
        w, asker = Wait(), self.asker

        async def go() -> Result:
            token = WAITS.set(w)
            try:
                r = await self._told(coro, lost)
            finally:
                WAITS.reset(token)
            if w.how:
                r.reply += f" (Home Assistant had stopped answering, so I {'restarted' if w.how == HA_RESTARTED else 'reconnected to'} it and tried again.)"
            return r
        if not background:
            return await go()
        task = asyncio.create_task(go())
        while not task.done():
            await asyncio.wait({task}, timeout=0.5)
            if w.waiting:
                await asyncio.wait({task}, timeout=HA_GRACE)
                break
        if task.done():
            return task.result()
        task.add_done_callback(lambda t: self._late(t, asker))
        return fail("Home Assistant isn't answering. I'm reconnecting to it, and I'll say if this doesn't work.", [HA])

    async def _told(self, coro, lost: str = "") -> Result:
        try:
            return await coro
        except Superseded:
            return fail(DROPPED, [HA])
        except HomeDown as e:
            e.lost = e.lost or ([("", lost)] if lost else [])
            return self._still_down(e)

    async def _named(self, coro, d, what: str, enqueue: str = "replace") -> Result:
        """Music that needs looking up first: what to call it if Home Assistant is down, whichever part of it failed."""
        try:
            return await coro
        except HomeDown as e:
            e.lost = [(d.id if enqueue == "replace" else "", what)]
            raise

    def _still_down(self, e: HomeDown) -> Result:
        """Note what didn't happen as unfinished, in place of anything older for the same device. Nothing sends it again by itself."""
        noted = []
        for key, what in e.lost:
            text = f"{what[:260]} (Home Assistant was down)"
            self._newer(key)
            pid = next((x["id"] for x in self.mem.pending() if x["text"] == text), None) or self.mem.add_pending(text, **self.marks(text))
            if key:
                self.mem.set("home_pending", json.dumps({**self._home_pending(), key: pid}))
            noted.append(f"#{pid}")
        return fail(f"Home Assistant is still down: {e.why}." + (f" I've noted this as unfinished ({', '.join(noted)})." if noted else ""), [HA])

    def _home_pending(self) -> dict:
        """Device key -> the unfinished note made for it while Home Assistant was down."""
        try:
            return json.loads(self.mem.get("home_pending", "") or "{}")
        except ValueError:
            return {}

    def _newer(self, key: str) -> None:
        """A new command for this device: an unfinished older one no longer counts."""
        held = self._home_pending()
        if key in held:
            self.mem.clear_pending(held.pop(key))
            self.mem.set("home_pending", json.dumps(held))

    async def lights(self, on: bool, brightness: int | None = None, target: str | None = None,
                     rgb: list[int] | None = None, kelvin: int | None = None, effect: str | None = None,
                     transition: float | None = None) -> Result:
        """Any change a light can make. Claude picks the values; this only checks the bulb can do them."""
        self.light_commands += 1
        devs, err = self._pick("light", target, default_all=True)
        if err:
            return err
        if transition is not None:
            transition = max(0.0, min(3600.0, float(transition)))
        if on and rgb is not None:
            if not (isinstance(rgb, list) and len(rgb) == 3 and all(isinstance(x, (int, float)) for x in rgb)):
                return fail("A colour needs three numbers: red, green and blue, each 0 to 255.")
            rgb = [max(0, min(255, int(x))) for x in rgb]
            devs = [d for d in devs if d.colour] or devs
            if not devs[0].colour:
                return fail(f"{names(devs)} can't do colours, so I haven't changed {'it' if len(devs) == 1 else 'them'}.")
        if on and kelvin is not None and rgb is None:
            devs = [d for d in devs if d.whites] or devs
            if not devs[0].whites:
                return fail(f"{names(devs)} can't change white tone, so I haven't changed {'it' if len(devs) == 1 else 'them'}.")
            kelvin = int(kelvin)
        elif rgb is not None:
            kelvin = None
        if on and effect is not None and effect != "off":
            devs = [d for d in devs if effect in d.effects] or devs
            if effect not in devs[0].effects:
                have = sorted({e for d in devs for e in d.effects})
                return fail(f"{names(devs)} {'has' if len(devs) == 1 else 'have'} no effect called {effect}."
                            + (f" Effects: {_and(have)}." if have else ""))
        if not on:
            rgb = kelvin = effect = None
        route = [HA] + [d.name for d in devs]
        if not on:
            msg = f"{names(devs)} off."
        else:
            bits = []
            if brightness is not None:
                bits.append(f"at {max(1, min(100, int(brightness)))}%")
            if rgb is not None:
                bits.append("colour changed")
            if kelvin is not None:
                bits.append(f"white at {kelvin}K")
            if effect:
                bits.append("effect off" if effect == "off" else f"{effect} effect")
            msg = f"{names(devs)} {', '.join(bits) if bits else 'on'}."
        self._stop_cycle([d.id for d in devs])   # any other change (a colour, off, the wake-up light) ends the cycle
        calls = []
        for d in devs:
            k = kelvin if kelvin is None or not d.kelvin_range else max(d.kelvin_range[0], min(d.kelvin_range[1], kelvin))
            calls.append(self.home.set_light(d.id, on, brightness, rgb, k, effect, transition))
        return await self._do(calls, route, msg)

    def _stop_cycle(self, ids: list[str] | None = None) -> bool:
        """End the colour cycle (if it's on any of these lights, or any at all). True if one was running."""
        c = self.cycle
        if not c or (ids is not None and not set(ids) & set(c["ids"])):
            return False
        self.cycle = None
        if not c["task"].done():
            c["task"].cancel()
        return True

    async def colour_cycle(self, on: bool, brightness: int | None = None, seconds: float | None = None,
                           target: str | None = None, sleep=asyncio.sleep) -> Result:
        """Fade a light through the colours and back, over and over, until stopped or the light is changed."""
        self.light_commands += 1
        if not on:
            return Result("Colour cycle stopped.", [HA], changed=True) if self._stop_cycle() else fail("No colour cycle is running.")
        devs, err = self._pick("light", target, default_all=True)
        if err:
            return err
        if not any(d.colour for d in devs):
            return fail(f"{names(devs)} can't do colours, so there's nothing to cycle.")
        devs = [d for d in devs if d.colour]
        lo, hi, default = CYCLE_SPEED
        seconds = default if seconds is None else max(lo, min(hi, float(seconds)))
        brightness = None if brightness is None else max(1, min(100, int(brightness)))
        self._stop_cycle()
        try:
            r = await self._do([self.home.set_light(d.id, True, brightness, CYCLE_COLOURS[0], None, None, 0) for d in devs],
                               [HA] + [d.name for d in devs],
                               f"{names(devs)} fading through colours{f' at {brightness}%' if brightness else ''}, {seconds:g}s per colour.")
        except HomeDown as e:   # what he wanted was the cycle, not its first colour
            e.lost = [(key, f"{what.split(':')[0]}: colour cycle, {seconds:g}s per colour") for key, what in e.lost]
            raise
        if r.ok:
            ids = [d.id for d in devs]
            task = asyncio.get_running_loop().create_task(self._run_cycle(ids, brightness, seconds, sleep))
            self.cycle = {"task": task, "ids": ids, "seconds": seconds}
        return r

    async def _run_cycle(self, ids: list[str], brightness: int | None, seconds: float, sleep) -> None:
        """Each colour fades into the next over `seconds`; stops if Home Assistant can't be reached."""
        i = 0
        WAITS.set(None)   # it goes on long after the request that started it
        try:
            while True:
                i = (i + 1) % len(CYCLE_COLOURS)
                for e in ids:
                    await self.home.set_light(e, True, brightness, CYCLE_COLOURS[i], None, None, seconds)
                await sleep(seconds)
        except HomeError:
            if self.cycle and self.cycle["task"] is asyncio.current_task():
                self.cycle = None

    async def heating(self, temp: float | None = None, delta: float | None = None, target: str | None = None) -> Result:
        devs, err = self._pick("heating", target, default_all=False)
        if err:
            return err
        d = devs[0]
        route = [HA, d.name]
        if temp is None:
            base = d.target or d.current or 19.0
            temp = base + (delta or 0)
        temp = round(float(temp) * 2) / 2
        if temp > self.s.heating_max:
            self._approval(f"{d.name} to {temp:g}°", f"That's above your {self.s.heating_max:g}° limit, so it needs your tap.",
                           {"kind": "heating", "temp": temp, "entity": d.id, "name": d.name})
            return Result(f"{temp:g}° is above your limit. I've put it in approvals for you.", ["Phone"], changed=True)
        if temp < 5:
            return fail("That's too cold to set.", route)
        return await self._do([self.home.set_heating(d.id, temp)], route, f"{d.name} set to {temp:g}°.")

    # ---------- the music goes down while he and Sterling talk ----------
    def _was_ducked(self) -> dict | None:
        try:
            return json.loads(self.mem.get("ducked", "") or "null")
        except ValueError:
            return None

    def _set_ducked(self, d: dict | None) -> None:
        self.ducked = d
        self.mem.set("ducked", json.dumps(d) if d else "")   # kept, so that a restart part-way still turns it back up

    async def duck(self) -> None:
        if self.ducked or self.alarm_ringing():
            return
        d = next((x for x in self.room.of("media") if x.playing and (x.volume or 0) > DUCK_ABOVE), None)
        if d is None:
            return
        to = max(DUCK_LEAST, round(d.volume * DUCK_TO))
        self._set_ducked({"id": d.id, "was": d.volume, "to": to})
        try:
            await self.home.set_volume(d.id, to)
        except HomeError:   # it may have gone down or not, so it's still put back afterwards
            pass

    async def unduck(self) -> None:
        """The music back as it was, unless somebody has changed the volume meanwhile: then that's what stays."""
        k = self.ducked
        if not k:
            return
        d = next((x for x in self.room.of("media") if x.id == k["id"]), None)
        if d is None:   # Home Assistant or the speaker has gone for now: tried again at the next look
            return
        if d.volume is None or min(abs(d.volume - k["to"]), abs(d.volume - k["was"])) <= 2:
            try:
                with no_wait():
                    await self.home.set_volume(d.id, k["was"])
            except HomeError:
                return
            d.volume = k["was"]
        self._set_ducked(None)

    def volume_now(self, d) -> int | None:
        """A speaker's volume as he set it, not as it is while the music is turned down for talking."""
        return self.ducked["was"] if self.ducked and self.ducked["id"] == d.id else d.volume

    async def music(self, action: str, target: str | None = None) -> Result:
        if action in ("volume_up", "volume_down"):
            await self.unduck()   # up or down from where he had it
        if action == "pause" and not target:
            playing = [d for d in self.room.of("media") if d.playing]
            devs, err = (playing, None) if playing else self._pick("media", None, default_all=True)
        else:
            devs, err = self._pick("media", target, default_all=False)
        if err:
            return err
        if action == "next":
            # Home Assistant says a skip worked even when Music Assistant has nothing queued after this song
            # (it then does nothing), so check the queue first rather than claim a skip that didn't happen.
            for d in [x for x in devs if x.search]:
                try:
                    q = await self.home.music_queue(d.id)
                except HomeError:
                    continue
                if q and q.get("current_item") and not q.get("next_item"):
                    return fail(f"Nothing is queued after this song on {d.name}, so there's nothing to skip to.", [HA, d.name])
        n = names(devs)
        replies = {"play": f"Playing on {n}.", "pause": f"Paused {n}.", "next": f"Skipped on {n}.", "previous": f"Going back on {n}.",
                   "volume_up": f"Volume up on {n}.", "volume_down": f"Volume down on {n}."}
        if action in ("pause", "stop"):
            self.cancel_music()   # a song still loading mustn't start after he's stopped the music
        route = [HA] + [d.name for d in devs]

        async def go() -> Result:
            r = await self._do([self._command(d, action) for d in devs], route, replies[action], music=True)
            if r.ok and action == "play":
                for d in devs:
                    if not await self._confirm_playing(d):
                        r = self._unconfirmed(d, "", "play")
                        break
            if r.ok:
                for d in devs:
                    self.last_music[d.id] = (action, time.time())
                    self._auto_music.pop(d.id, None)
            return r
        return await self._within_grace(asyncio.create_task(go()), f"Sent to {n}, but it hasn't answered yet. I'll say if it fails.", route)

    # ---------- music in the background: Spotify can take minutes, and nothing else should wait for it ----------
    async def _within_grace(self, task: asyncio.Task, pending: str, route: list) -> Result:
        """The task's own result if it's quick. Otherwise `pending` now, and on_music_late if it fails later."""
        asker, w = self.asker, WAITS.get()
        await asyncio.wait({task}, timeout=MUSIC_GRACE)
        if not task.done() and w is not None and w.waiting:   # it's Home Assistant that's slow: the reply says how that went
            await asyncio.wait({task})
        if task.done():
            return Result(DROPPED, route) if task.cancelled() else task.result()
        task.add_done_callback(lambda t: self._late(t, asker))
        return Result(pending, route, changed=True)

    def _late(self, t: asyncio.Task, asker: tuple) -> None:
        """Something that carried on in the background after its reply has finished: say so if it failed."""
        if t.cancelled():
            return
        e = t.exception()
        if isinstance(e, Superseded):
            return
        if isinstance(e, HomeDown):
            text = self._still_down(e).reply
        elif e is not None:
            log.error("a request failed after its reply", exc_info=e)
            text = "That didn't work: something went wrong."
        elif t.result().ok or t.result().reply == DROPPED:
            return
        else:
            text = t.result().reply
        if self.on_music_late is not None:
            self.on_music_late(text, asker)

    def music_loading(self) -> bool:
        return self._music_job is not None and not self._music_job.done()

    def cancel_music(self) -> None:
        """Drop the play request under way and any similar songs about to be queued after it."""
        for t in (self._music_job, self._follow):
            if t is not None and not t.done():
                t.cancel()
        self._music_job = self._follow = self._music_key = None

    async def choose_music(self, query: str, media_type: str | None = None, target: str | None = None,
                           radio: bool = False, enqueue: str = "replace", uri: str = "") -> Result:
        """Claude's play_music. A song isn't played by name, as Spotify's first match can be a cover: Claude is given the
        versions found, and calls again with the uri of the one to play. Anything else plays straight away."""
        if uri:
            if uri not in self._songs:
                return fail("Nothing was played: that uri isn't from a play_music search or music_history. Leave uri out to search again.")
            return await self.play_music(uri, "radio" if "://radio/" in uri else "track", target, radio, enqueue, name=self._songs[uri])
        query = " ".join(str(query or "").split())[:200]
        if not query or media_type in ("album", "artist", "playlist", "radio"):
            return await self.play_music(query, media_type, target, radio, enqueue)
        d, err = self._music_player(target)
        if err:
            return err
        return await self._named(self._song_choices(d, query, media_type, target, radio, enqueue), d, f"Play {query} on {d.name}", enqueue)

    async def _song_choices(self, d, query: str, media_type: str | None, target: str | None, radio: bool, enqueue: str) -> Result:
        """The versions of a song for Claude to pick from, unless it's one of his playlists: that plays."""
        if media_type != "track" and await self._own_playlist(d, query):
            return await self.play_music(query, None, target, radio, enqueue)
        route = [HA, "Spotify"]
        if not await self._spotify_ready(d, media_type):
            return self._not_ready(d, query)
        res, err = await self._ask(self.home.music_search(d.ma_entry, query, "track", limit=SONG_CHOICES), route)
        if err:
            return err
        found = [x for x in (res or {}).get("tracks") or [] if isinstance(x, dict) and x.get("uri")][:SONG_CHOICES]
        other = "If he meant an artist, album or playlist, call play_music again with that media_type."
        if not found:
            return fail(f"Nothing was played: Spotify has no song matching '{query}'. {other}", route)
        self._offer(found)
        lines = [f"- {song_label(x)}" + (f" [looks {', '.join(m)}]" if (m := song_marks(x)) else "") + f" uri={x['uri']}" for x in found]
        return Result(f"Nothing is playing yet. Songs on Spotify for '{query}':\n" + "\n".join(lines) + "\n"
                      "Call play_music again with the uri of the original studio recording by the best-known artist, or of the artist or "
                      "version he named. An unmarked one can still be a cover, so go by the artist. A remaster of the original is fine if "
                      "the original isn't listed. If only covers are listed, search again with the original artist's name. If two are "
                      f"equally likely, don't play either: ask him briefly which. {other}",
                      route, actions=[{"r": f"Searched Spotify for '{query}'.", "ok": True}])

    def _offer(self, songs: list[dict]) -> None:
        """Remember the songs Claude is being shown, so it can pass one back by its uri."""
        if len(self._songs) > 200:
            self._songs.clear()
        self._songs.update({x["uri"]: song_label(x) for x in songs})

    async def play_music(self, query: str, media_type: str | None = None, target: str | None = None,
                         radio: bool = False, enqueue: str = "replace", name: str = "", how: str = ASKED) -> Result:
        """Play something by name (Spotify through Music Assistant) on one speaker. name: what to call it, if query is a uri.
        how: what started it, for the play history."""
        query = " ".join(str(query or "").split())[:200]
        if not query:
            return fail("What should I play?")
        able = [d for d in self.room.of("media") if d.search]
        if not able:
            return fail("I can only play, pause and skip for now: Spotify isn't connected to a speaker yet "
                        "(Music Assistant isn't set up).", [HA])
        if target:
            d = self.room.find(target, "media")
            if d is None or not d.search:
                return fail(f"I can't play music by name on {target}. I can on: {names(able)}.", [HA])
        else:
            d = next((x for x in able if x.playing), able[0])
        kind = media_type if media_type in ("track", "album", "artist", "playlist", "radio") else None
        enqueue = enqueue if enqueue in ("replace", "next", "add") else "replace"
        route = [HA, d.name]
        pending = f"Loading {name or query} on {d.name}. It hasn't started yet; I'll say if it doesn't."
        key = (d.id, query.lower(), kind, radio, enqueue)
        if enqueue == "replace":
            if self.music_loading() and self._music_key == key:
                return Result(pending, route)   # asked again while it loads: more requests only slow Spotify down
            self.cancel_music()
            self._auto_music.pop(d.id, None)   # George asked: watch_music may help this speaker again
            task = self._music_job = asyncio.create_task(self._named(self._play_now(d, query, kind, radio, name, how), d, f"Play {name or query} on {d.name}"))
            self._music_key = key
        else:
            task = asyncio.create_task(self._named(self._play_queued(d, query, kind, radio, enqueue, self._music_job, name), d,
                                                   f"Queue {name or query} on {d.name}", enqueue))
        return await self._within_grace(task, pending, route)

    async def _resolve(self, d, query: str, kind: str | None) -> tuple[str, str | None, str]:
        """(media id, type, name to show): his own playlist first, as a public one with a similar name is someone else's."""
        if kind in ("playlist", None) and (mine := await self._own_playlist(d, query)):
            return mine["uri"], "playlist", mine["name"]
        return query, kind, query

    async def _play_queued(self, d, query, kind, radio, enqueue, before: asyncio.Task | None, label: str = "") -> Result:
        if before is not None and not before.done():
            await asyncio.wait({before})   # the song it goes after is still loading
        if not await self._spotify_ready(d, kind):
            return self._not_ready(d, label or query)
        media_id, kind, name = await self._resolve(d, query, kind)
        name = label or name
        msg = f"{name} will play next on {d.name}." if enqueue == "next" else f"Added {name} to the queue on {d.name}."
        r = await self._do([self._play(d, media_id, kind, radio, enqueue)], [HA, d.name], msg, music=True)
        if r.ok and self._keeps_history(d):
            self._played_from.setdefault("queued", {})[media_id] = self.private
        return r

    async def _play_now(self, d, query: str, kind: str | None, radio: bool, label: str = "", how: str = ASKED) -> Result:
        """Start the music. A single song starts on its own, quickly; similar songs are queued once it's playing."""
        if not await self._spotify_ready(d, kind):
            return self._not_ready(d, label or query)
        media_id, kind, name = await self._resolve(d, query, kind)
        name = label or name
        msg = f"Playing {name} on {d.name}."
        r = await self._do([self._play(d, media_id, kind, radio, restart=True)], [HA, d.name], msg, music=True)
        if not r.ok and NOT_READY in r.reply:   # it didn't come back after a restart
            return self._not_ready(d, name)
        if not r.ok and radio and not self._spotify_stuck():   # the radio failed: the music alone
            r = await self._do([self._play(d, media_id, kind)], [HA, d.name], msg, music=True)
        if r.ok and not await self._confirm_playing(d):
            r = self._unconfirmed(d, name, label or query)
        if r.ok:
            r.reply += self._apart(d)
            self.last_music[d.id] = ("play", time.time())
            if self._keeps_history(d):
                self._played_from = {"how": how, "private": self.private, "at": time.time(), "noted": False, "follow": radio}

            async def follow():
                WAITS.set(None)
                await self._sleep(FOLLOW_DELAY)
                await self._keep_playing(d, "add", try_radio=not radio)
            self._follow = asyncio.create_task(follow())
        return r

    def _apart(self, d) -> str:
        """Said after music starts on the pair, if only the soundbar half is playing it."""
        return " Only the Soundbar half is playing: the other speaker couldn't be joined." if d.pair and getattr(self.home, "pair_apart", "") else ""

    async def _confirm_playing(self, d) -> bool:
        """Is the speaker really playing? Music Assistant can accept a request and then sit silent (on 19 December
        Sterling said "playing" twice while nothing played). Check for a few seconds; if it's still not playing,
        press play once (it sometimes loads paused) and check again. If Home Assistant can't be asked, say yes:
        Sterling can't see a failure, and a command that went through is the best evidence it has."""
        wait, every = CONFIRM_WAIT
        steps = max(1, int(wait // every))
        for attempt in (1, 2):
            for i in range(steps + 1):
                try:
                    if await self.home.player_state(d.id) == "playing":
                        return True
                except HomeError:
                    return True
                if i < steps:
                    await self._sleep(every)
            if attempt == 1:
                try:
                    await self.home.music(d.id, "play")
                except HomeError:
                    return False
        return False

    def _unconfirmed(self, d, name: str, request: str) -> Result:
        """Music Assistant said yes, but the speaker isn't playing: say so, and note it as something to fix."""
        play, stalled = f"Play was accepted by {d.name}", "but it isn't playing. Spotify seems to have stalled."
        text = f"{f'{name} was accepted for {d.name}' if name else play}, {stalled}"
        self.mem.add_failure("unconfirmed", f"{play}, {stalled}" if self.private else text, "" if self.private else request)
        return fail(text, [HA, d.name])

    def _spotify_stuck(self) -> bool:
        return time.time() < self._busy_until

    async def _spotify_ready(self, d, kind: str | None) -> bool:
        """Is Spotify connected in Music Assistant? After a restart it takes a while to sign back in, and a song asked for
        before then fails, so wait up to SPOTIFY_WAIT for it. Radio stations don't need it, and during a hold it's left alone."""
        if kind == "radio" or not d.ma_entry or self._spotify_stuck():
            return True
        (wait, every), start = SPOTIFY_WAIT, time.monotonic()
        for i in range(int(wait // every) + 1):
            if i:
                await self._sleep(every)
            if await self.home.spotify_ready(d.ma_entry):
                return True
            if time.monotonic() - start >= wait:   # the checks themselves can be slow
                break
        return False

    def _not_ready(self, d, name: str) -> Result:
        """Spotify didn't come back in time: note what he wanted as unfinished (once), and say it needs another go."""
        text = " ".join(f"Play {name} on {d.name}: {NOT_READY}".split())[:300]
        pid = next((x["id"] for x in self.mem.pending(**self.asked) if x["text"] == text), None) \
            or self.mem.add_pending(text, **self.marks(text))
        return fail(f"{NOT_READY}, so {name} didn't start on {d.name}. It will need another go in a minute or two. "
                    f"I've noted it as unfinished (#{pid}).", [HA, d.name])

    async def _restart_music(self, d, e: Exception) -> bool:
        """Spotify allows one stream at a time and Music Assistant can leave an old one hanging, which only restarting
        it clears. On a timeout or a stuck stream: restart music-assistant, wait till it answers again, and say to try
        once more. At most once per MA_RESTART_GAP, so a fault that a restart doesn't fix can't loop."""
        err = str(e)
        if not d.search or not (spotify_busy(err) or "Timeout" in err) or time.time() - self._ma_restarted < MA_RESTART_GAP:
            return False
        self._ma_restarted = time.time()
        log.warning("music failed (%s): restarting Music Assistant", err)
        if not (await self.host.ask("restart", service="music-assistant")).get("ok"):
            return False
        wait, every = MA_RECONNECT
        for _ in range(int(wait // every)):
            await self._sleep(every)
            try:
                await self.home.music_queue(d.id)
                break
            except HomeError:
                pass   # not reconnected yet (after the wait, it gets its one retry anyway)
        self._busy_until = 0.0   # the stuck stream went with the old Music Assistant
        return True

    async def _command(self, d, action: str) -> None:
        """A playback command (pause, skip...), retried once after restarting Music Assistant if Spotify was stuck."""
        try:
            await self.home.music(d.id, action)
        except HomeError as e:
            if not await self._restart_music(d, e):
                raise
            try:
                await self.home.music(d.id, action)
            except HomeError as again:
                raise HomeError(f"{again} {RESTARTED}") from again

    async def _play(self, d, query: str, kind: str | None = None, radio: bool = False, enqueue: str = "replace",
                    restart: bool = False) -> None:
        """_play_once; with `restart` (a request George made), retried once after restarting Music Assistant."""
        try:
            await self._play_once(d, query, kind, radio, enqueue)
        except HomeError as e:
            if not (restart and await self._restart_music(d, e)):
                raise
            if not await self._spotify_ready(d, kind):
                raise HomeError(NOT_READY) from e
            try:
                await self._play_once(d, query, kind, radio, enqueue)
            except HomeError as again:
                raise HomeError(f"{again} {RESTARTED}") from again

    async def _play_once(self, d, query: str, kind: str | None = None, radio: bool = False, enqueue: str = "replace") -> None:
        """play_media, freeing Spotify first if it is stuck. Spotify plays one stream at a time, and a song that stalls
        can keep holding it: every new request then waits 15 s and fails. There is one speaker, so the stuck stream is
        its own: stop it and try once more. If it is still stuck, say so for 30 s instead of queueing more requests.
        No answer at all usually means Spotify is limiting requests, and Music Assistant is already retrying: hold off too."""
        if self._spotify_stuck():
            raise HomeError(self._busy_why)
        try:
            await self.home.play_music(d.id, query, kind, radio, enqueue)
            return
        except HomeError as e:
            if enqueue == "replace" and "Timeout" in str(e):
                self._hold(e, MUSIC_HOLD)
            if enqueue != "replace" or not spotify_busy(str(e)):
                raise   # adding to the queue must not stop the song that's playing
        try:
            await self.home.music(d.id, "stop")
            await self._sleep(SPOTIFY_SETTLE)
            await self.home.play_music(d.id, query, kind, radio, enqueue)
        except HomeError as e:
            if spotify_busy(str(e)) or "Timeout" in str(e):
                self._hold(e, 30 if spotify_busy(str(e)) else MUSIC_HOLD)
            raise

    def _hold(self, e: Exception, seconds: float) -> None:
        self._busy_until, self._busy_why = time.time() + seconds, str(e)

    async def _keep_playing(self, d, enqueue: str, try_radio: bool = True, q: dict | None = None) -> bool:
        """If nothing is queued after the current song, carry on with similar music: Music Assistant's radio from
        the song's artist, else the artist's top tracks. "add" puts them after
        the song; "replace" starts them now (the song has already ended)."""
        try:
            q = q if q is not None else await self.home.music_queue(d.id)
        except HomeError:
            return False
        self._note_track(d, q)   # before what follows it, so it keeps how it started
        cur = (q or {}).get("current_item") or {}
        if not cur or q.get("next_item"):
            return False
        artist = next((x.get("name") for x in (cur.get("media_item") or {}).get("artists") or [] if x.get("name")), "")
        if not artist:
            return False
        for radio in ([True] if try_radio else []) + [False]:
            if self._spotify_stuck():
                return False   # more requests would only queue up behind the stuck stream
            try:
                await self._play(d, artist, "artist", radio, enqueue)
                if self._keeps_history(d):
                    src = self._played_from
                    src.update({"how": RADIO} if enqueue == "replace" or src.get("noted", True) else {"follow": True})
                return True
            except HomeError as e:
                if "Timeout" in str(e):
                    return False   # Music Assistant is still working on it: another request only adds to the queue
        return False

    # ---------- the play history: what has been on the Soundbar ----------
    def _keeps_history(self, d) -> bool:
        main = self.music_speaker()
        return main is not None and main.id == d.id

    def _note_track(self, d, q: dict | None) -> None:
        """Save the song a queue says is on now, if it's a new one. _played_from says how it started: "follow" means only
        the first song was asked for, "queued" has what he added (uri -> asked in a private chat)."""
        if not d.playing or not self._keeps_history(d) or self.music_loading():
            return
        cur, src = (q or {}).get("current_item") or {}, self._played_from
        x = cur.get("media_item") or cur
        uri, album, queued = x.get("uri") or "", x.get("album"), src.get("queued", {})
        again = not src.get("noted", True) and time.time() - src["at"] >= PLAY_SETTLE   # the same song, asked for once more
        if self.mem.add_played(x.get("name") or "", _artists(x), (album.get("name") or "") if isinstance(album, dict) else "", uri,
                               ASKED if uri in queued else src.get("how", ""), queued.get(uri, src.get("private", False)), again):
            src["noted"] = True
            if src.pop("follow", False):
                src["how"] = RADIO

    async def note_playing(self, now: float | None = None) -> None:
        """Each background tick, but only every MUSIC_POLL seconds: note what the Soundbar is playing."""
        now, d = time.time() if now is None else now, self.music_speaker()
        if d is None or not d.search or not d.playing or self.music_loading() or now - self._polled < MUSIC_POLL:
            return
        self._polled = now
        try:
            self._note_track(d, await self.home.music_queue(d.id))
        except HomeError:
            pass   # looked at again next time

    def music_history(self, query: str = "", when: str = "", limit: int = 10, now: dt.datetime | None = None, top: bool = False) -> Result:
        """What has played on the Soundbar, newest first (top: most played first), with the uris for play_music."""
        route, when = ["Music history"], str(when or "").strip()
        window = music_window(when, now or dt.datetime.now()) if when else (0.0, 9e18)
        if window is None:
            return fail(f"I can't read '{when}' as a time. Use one of: {', '.join(MUSIC_WINDOWS)}, or a date as YYYY-MM-DD.", route)
        every = self.mem.played(*window)
        mine = audience.allowed(every, **self.asked)
        left = self._left(every, mine)
        words = re.findall(r"\w+", _plain(str(query or "")))
        found = [x for x in mine if all(w in _plain(f"{x['title']} {x['artist']} {x['album']}") for w in words)]
        if not found:
            return Result(f"No songs in the play history for that.{left}", route)
        if top:
            plays: dict[tuple, list[dict]] = {}
            for x in found:
                plays.setdefault((x["title"], x["artist"]), []).append(x)
            ranked = sorted(plays.items(), key=lambda p: -len(p[1]))[:max(1, min(50, limit))]
            lines = []
            for (title, artist), rows in ranked:
                label, uri = title + (f" by {artist}" if artist else ""), next((x["uri"] for x in rows if x["uri"]), "")
                if uri:
                    self._songs[uri] = label
                lines.append(f"- {len(rows)}x {label}" + (f" uri={uri}" if uri else ""))
            return Result("Most played on his main speaker, from the songs in the play history (not Spotify's own top tracks):\n"
                          + "\n".join(lines) + left, route)
        lines = []
        for x in found[:max(1, min(50, limit))]:
            label = x["title"] + (f" by {x['artist']}" if x["artist"] else "") + (f", from the album {x['album']}" if x["album"] else "")
            if x["uri"]:
                self._songs[x["uri"]] = label   # so play_music takes it without a search
            lines.append(f"- {fmt_due(x['ts'])}: {label}" + (f" [{x['how']}]" if x["how"] else "") + (f" uri={x['uri']}" if x["uri"] else ""))
        more = f"\n{len(found) - len(lines)} more not shown." if len(found) > len(lines) else ""
        return Result("Played, newest first (the top one may still be on):\n" + "\n".join(lines) + more + left, route)

    async def watch_music(self) -> bool:
        """Each background tick: a Music Assistant speaker that went from playing to idle (stopped, not paused)
        has stalled between songs or run out of queue. Move on to the next song, or carry on with similar music."""
        acted = False
        for d in self.room.of("media"):
            was = d.id in self._was_playing
            (self._was_playing.add if d.playing else self._was_playing.discard)(d.id)
            if not (was and d.idle and d.search) or self.music_loading() or self.last_music.get(d.id, ("",))[0] == "pause":
                continue
            # A song that stalls also reads as stopped, and restarting into the same stall loops (each restart a fresh
            # Spotify search, which gets Music Assistant rate-limited). So only a few restarts per AUTO_MUSIC window,
            # till George plays something himself.
            now = time.time()
            recent = [t for t in self._auto_music.get(d.id, []) if now - t < AUTO_MUSIC[1]]
            if len(recent) >= AUTO_MUSIC[0] or self._spotify_stuck():
                self._auto_music[d.id] = recent
                continue
            self._auto_music[d.id] = recent + [now]
            try:
                q = await self.home.music_queue(d.id)
            except HomeError:
                continue
            if (q or {}).get("next_item"):
                ok = (await self._do([self.home.music(d.id, "next")], [HA, d.name], "", music=True)).ok
            else:
                ok = await self._keep_playing(d, "replace", q=q)
            acted = acted or ok
        return acted

    async def _own_playlist(self, d, query: str) -> dict | None:
        """The playlist in George's library that `query` names, or None."""
        if not getattr(d, "ma_entry", None):
            return None
        try:
            res = await self.home.music_library(d.ma_entry, "playlist", limit=500)
        except HomeError:
            return None
        return next(iter(self._playlists_named(res, query)), None)

    @staticmethod
    def _playlists_named(res: dict | None, query: str) -> list[dict]:
        """The playlist in his library that `query` names: none if it isn't clear, several only if they share the name.
        Spelling and emoji don't matter ("favorite songs" finds "Favourite Songs"); an exact name wins, else a single
        playlist containing it."""
        want = _norm_name(re.sub(r"^(my|the)\s+|\s+playlist$", "", query.strip(), flags=re.I))
        if not want:
            return []
        items = [x for x in (res or {}).get("items") or [] if x.get("uri") and x.get("name")]
        exact = [x for x in items if _norm_name(x["name"]) == want]
        if exact:   # "X." before "X", if he has both
            return [x for x in exact if x["name"].strip() == query.strip()] or exact
        part = [x for x in items if re.search(rf"\b{re.escape(want)}\b", _norm_name(x["name"]))]
        if len(part) == 1:
            return part
        # A small slip ("pink pilates princes mix"): the clearly closest of his own playlists, if it's close enough.
        ranked = sorted(((name_score(want, x["name"]), x) for x in (part or items)), key=lambda p: -p[0])
        if ranked and ranked[0][0] >= PLAYLIST_CLOSE and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 0.1):
            return [ranked[0][1]]
        return []

    # ---------- Spotify through Music Assistant: search, library, queue, like, volume, seek ----------
    def _music_player(self, target: str | None, need: str = "search"):
        """The speaker for a Music Assistant request: the named one, else the playing one, else the first."""
        able = [d for d in self.room.of("media") if getattr(d, need)]
        if not able:
            return None, fail("Spotify isn't connected to a speaker yet (Music Assistant isn't set up).", [HA])
        if target:
            d = self.room.find(target, "media")
            if d is None or d not in able:
                return None, fail(f"{target} can't do that. These can: {names(able)}.", [HA])
            return d, None
        return next((x for x in able if x.playing), able[0]), None

    async def _ask(self, coro, route):
        try:
            return await coro, None
        except HomeError:
            return None, fail("I couldn't reach Music Assistant for that.", route)

    async def music_search(self, query: str, media_type: str | None = None) -> Result:
        """Search Spotify. Read-only: the result is for Claude to answer from or pick what to play."""
        query = " ".join(str(query or "").split())[:200]
        if not query:
            return fail("Search for what?")
        d, err = self._music_player(None)
        if err:
            return err
        kind = media_type if media_type in ("track", "album", "artist", "playlist", "radio") else None
        res, err = await self._ask(self.home.music_search(d.ma_entry, query, kind), [HA, "Spotify"])
        if err:
            return err
        lines = []
        self._offer([x for x in ((res or {}).get("tracks") or [])[:6] if isinstance(x, dict) and x.get("uri")])
        for key, label in (("tracks", "Songs"), ("albums", "Albums"), ("artists", "Artists"), ("playlists", "Playlists"), ("radio", "Radio")):
            items = [_item(x) + (f" uri={x['uri']}" if key == "tracks" and isinstance(x, dict) and x.get("uri") else "")
                     for x in ((res or {}).get(key) or [])[:6]]
            if items:
                lines.append(f"{label}: " + "; ".join(items))
        return Result(f"Spotify results for '{query}': " + (" | ".join(lines) if lines else "nothing found."), [HA, "Spotify"])

    async def music_library(self, media_type: str = "playlist", search: str = "", favorites: bool = False, order: str = "") -> Result:
        """George's own Spotify library: playlists, saved albums, followed artists, liked songs."""
        order = LIBRARY_ORDER.get(order, "name")
        d, err = self._music_player(None)
        if err:
            return err
        kind = media_type if media_type in ("playlist", "album", "artist", "track", "radio") else "playlist"
        search = " ".join(str(search or "").split())[:100]
        if kind == "playlist" and search and not favorites and order == "name":
            return await self._playlists_like(d, search)
        res, err = await self._ask(self.home.music_library(d.ma_entry, kind, search, favorites, order=order), [HA, "Spotify"])
        if err:
            return err
        items = [_item(x) for x in (res or {}).get("items") or []]
        what = {"playlist": "playlists", "album": "albums", "artist": "artists", "track": "songs", "radio": "radio stations"}[kind]
        head = f"George's {'favourite ' if favorites else ''}{what}" + (f" matching '{search}'" if search else "") + {"timestamp_added_desc": ", newest first", "last_played_desc": ", last played first", "play_count_desc": ", most played first"}.get(order, "")
        return Result(f"{head} ({len(items)}{'+' if len(items) >= 25 else ''}): " + ("; ".join(items) if items else "none."), [HA, "Spotify"])

    async def _playlists_like(self, d, search: str) -> Result:
        """His playlists closest to `search`, best first, with their exact names for play_music."""
        res, err = await self._ask(self.home.music_library(d.ma_entry, "playlist", limit=500), [HA, "Spotify"])
        if err:
            return err
        items = [x for x in (res or {}).get("items") or [] if x.get("name")]
        ranked = sorted(((name_score(search, x["name"]), x) for x in items), key=lambda p: -p[0])
        close = [x for score, x in ranked if score >= 0.5][:5]
        if not close:
            return Result(f"None of George's {len(items)} playlists is close to '{search}'. It may not be one of his: "
                          "music_search finds it on Spotify.", [HA, "Spotify"])
        return Result(f"George's playlists closest to '{search}', best first (exact names): "
                      + "; ".join(_item(x) for x in close), [HA, "Spotify"])

    async def music_queue(self, target: str | None = None) -> Result:
        """What's playing, how far in, what's next, and the shuffle/repeat state."""
        d, err = self._music_player(target)
        if err:
            return err
        q, err = await self._ask(self.home.music_queue(d.id), [HA, d.name])
        if err:
            return err
        self._note_track(d, q)
        cur, nxt = (q or {}).get("current_item") or {}, (q or {}).get("next_item") or {}
        if not cur:
            return Result(f"Nothing is queued on {d.name}.", [HA, d.name], card={"kind": "queue", "now": "", "next": ""})
        pos, dur = q.get("elapsed_time"), cur.get("duration")
        # Music Assistant's elapsed time can lag behind a track change; only trust it when it fits the track.
        at = f" ({_mmss(pos)} of {_mmss(dur)})" if isinstance(pos, (int, float)) and dur and 0 <= pos <= dur else ""
        parts = [f"On {d.name}: {_item(cur.get('media_item') or cur)}{at}{'' if d.playing else ', paused'}."]
        if nxt:
            parts.append(f"Next: {_item(nxt.get('media_item') or nxt)}.")
        parts.append(f"{q.get('items', 0)} in the queue; shuffle {'on' if q.get('shuffle_enabled') else 'off'}, repeat {q.get('repeat_mode', 'off')}.")
        return Result(" ".join(parts), [HA, d.name], card={"kind": "queue", "now": _item(cur.get("media_item") or cur), "next": _item(nxt.get("media_item") or nxt) if nxt else ""})

    async def _upcoming(self, d) -> tuple[str, str, list[dict]]:
        """A speaker's queue id, the id of what's on now, and the songs queued after it (the first QUEUE_PAGE)."""
        q = await self.home.music_queue(d.id) or {}
        if not q.get("current_item"):
            return "", "", []
        qid, now = q.get("queue_id"), q["current_item"].get("queue_item_id")
        items = await self.home.queue_items(qid, q.get("current_index") or 0) if qid and now else []
        at = next((i for i, x in enumerate(items) if x.get("queue_item_id") == now), None)
        if at is None:
            raise HomeError("the queue doesn't have the song that's on")
        return qid, now, [x for x in items[at + 1:] if x.get("queue_item_id")]

    @staticmethod
    def _find_queued(items: list[dict], song: str, position: int | None) -> tuple[int, str]:
        """Where the queued song he means is, or why it isn't clear. The same song queued twice: the first of them."""
        label = lambda x: _item(x.get("media_item") or x)
        words = re.findall(r"\w+", _plain(song))
        hits = [i for i, x in enumerate(items) if all(w in _plain(label(x)) for w in words)]
        if position:   # the queue moves on as songs end, so a number alone isn't enough
            hits = [i for i in hits if i == position - 1]
        titled = [i for i in hits if _plain((items[i].get("media_item") or items[i]).get("name") or "") == _plain(song)]
        hits = titled or hits
        if not hits:
            return -1, f"'{song}' isn't {f'number {position}' if position else ''} in the queue. List it to see what is.".replace("  ", " ")
        if len({label(items[i]) for i in hits}) > 1:
            return -1, f"More than one queued song matches '{song}': " + "; ".join(f"{i + 1}. {label(items[i])}" for i in hits[:8]) + ". Ask him which."
        return hits[0], ""

    async def edit_queue(self, action: str, song: str = "", position: int | None = None, target: str | None = None) -> Result:
        """List what's queued after the song that's on, clear it, or remove, skip to or play next one song in it. Through Music
        Assistant itself, and the queue is read again after a change: it ignores changes to a song it has already loaded."""
        if action not in ("list", "clear", "remove", "skip_to", "play_next"):
            return fail("Nothing was changed: list, clear, remove, skip to or play next?")
        song = " ".join(str(song or "").split())[:200]
        if action not in ("list", "clear") and not re.search(r"\w", song):
            return fail("Nothing was changed: which queued song?")
        d, err = self._music_player(target, need="playlists")
        if err:
            return err
        route = [HA, d.name]
        if self.music_loading() and action != "list":
            return fail("Nothing was changed: new music is still loading. Try again once it's playing.", route)
        got, err = await self._ask(self._upcoming(d), route)
        if err:
            return err
        qid, _, items = got
        if not items:
            return Result(f"Nothing is queued after this song on {d.name}.", route, ok=action in ("list", "clear"))
        if action == "list":
            lines = [f"{i}. {_item(x.get('media_item') or x)}" for i, x in enumerate(items[:QUEUE_SHOWN], 1)]
            more = f"\n{len(items) - QUEUE_SHOWN}{' or more' if len(items) >= QUEUE_PAGE - 1 else ''} more not shown." if len(items) > QUEUE_SHOWN else ""
            return Result(f"Queued on {d.name} after this song, in order:\n" + "\n".join(lines) + more, route)
        if action == "clear":
            return await self._within_grace(asyncio.create_task(self._clear_queue(d, qid, items, route)), "Clearing the queue. I'll say if it fails.", route)
        i, why = self._find_queued(items, song, position)
        if why:
            return fail(f"Nothing was changed: {why}", route)
        item, name = items[i]["queue_item_id"], _item(items[i].get("media_item") or items[i])
        if action == "play_next" and i == 0:
            return Result(f"{name} is already next on {d.name}.", route)
        change, done = {"remove": (self.home.queue_remove, f"Removed {name} from the queue on {d.name}."),
                        "skip_to": (self.home.queue_play, f"Skipped to {name} on {d.name}."),
                        "play_next": (self.home.queue_move, f"{name} will play next on {d.name}.")}[action]

        async def look() -> bool:
            _, now, left = await self._upcoming(d)
            if action == "skip_to":
                return now == item
            if action == "play_next":
                return bool(left) and left[0]["queue_item_id"] == item
            return now != item and all(x["queue_item_id"] != item for x in left)

        async def go() -> Result:
            r = await self._do([change(qid, item, *([-i] if action == "play_next" else []))], route, done, music=True)
            if not r.ok:
                return r
            if action == "skip_to":
                self.last_music[d.id] = ("play", time.time())
                self._auto_music.pop(d.id, None)
                if not await self._confirm_playing(d):
                    return self._unconfirmed(d, name, f"skip to {name}")
            seen = await self._went_through(look)
            if seen is None:
                return fail(f"Not confirmed: I couldn't look at the queue afterwards, so I don't know if that worked for {name}.", route)
            return r if seen else fail(f"Music Assistant accepted it, but the queue doesn't show the change for {name}. "
                                       "It can't change a song it has already started loading.", route)
        return await self._within_grace(asyncio.create_task(go()), f"Asked Music Assistant about {name}, but it isn't done yet. I'll say if it fails.", route)

    async def _clear_queue(self, d, qid: str, items: list[dict], route: list) -> Result:
        """Take out everything after the song that's on, one by one: Music Assistant's own clear stops the music too."""
        if self._follow is not None:
            self._follow.cancel()   # similar songs were about to be queued
        tried: set[str] = set()
        try:
            while items and not tried & {x["queue_item_id"] for x in items}:   # again if there was more than a page
                for x in reversed(items):
                    tried.add(x["queue_item_id"])
                    await self.home.queue_remove(qid, x["queue_item_id"])
                _, _, items = await self._upcoming(d)
        except HomeError as e:
            log.warning("couldn't clear the queue: %s", e)
            return fail("The queue may be only partly cleared: Music Assistant stopped answering.", route)
        if items:
            return fail(f"The queue on {d.name} isn't empty: {len(items)} still in it, starting with {_item(items[0].get('media_item') or items[0])}. "
                        "Music Assistant can't remove a song it has already started loading.", route)
        return Result(f"Cleared the queue on {d.name}. The song that's on wasn't stopped, and when it ends similar music carries on as usual.", route, changed=True)

    async def like_song(self, target: str | None = None) -> Result:
        """Save the song that's playing to George's favourites (Music Assistant's "favorite current song")."""
        d, err = self._music_player(target, need="like_button")
        if err:
            return err
        if not d.playing:
            return fail(f"Nothing is playing on {d.name}.", [HA, d.name])
        song = d.track or "this song"
        return await self._do([self.home.press(d.like_button)], [HA, d.name], f"Saved {song} to your favourites.")

    async def add_to_playlist(self, playlist: str, uri: str = "", target: str | None = None) -> Result:
        """Add the song playing now (or one Claude was shown, by its uri) to one of George's own playlists, then look in the
        playlist to see if it's really there. If the name doesn't clearly mean one playlist, nothing is added."""
        playlist = " ".join(str(playlist or "").split())[:200]
        if not playlist:
            return fail("Add it to which playlist?")
        d, err = self._music_player(target, need="playlists")
        if err:
            return err
        route = [HA, "Spotify"]
        if uri:
            if uri not in self._songs or "://track/" not in uri:
                return fail("Nothing was added: that uri isn't a song from music_search, play_music or music_history.", route)
            label = self._songs[uri]
        else:
            if not d.playing:
                return fail(f"Nothing was added: nothing is playing on {d.name}.", route)
            q, err = await self._ask(self.home.music_queue(d.id), route)
            if err:
                return err
            now = ((q or {}).get("current_item") or {}).get("media_item") or {}
            uri, label = now.get("uri") or "", song_label(now)
            if "://track/" not in uri:
                return fail(f"Nothing was added: what's on {d.name} isn't a song that can go in a playlist.", route)
        name, pid, err = await self._which_playlist(d, playlist, route, "added")
        if err:
            return err
        song, err = await self._ask(self.home.song(uri), route)
        if err:
            return err
        before, err = await self._ask(self.home.playlist_tracks(pid), route)
        if err:
            return err
        if any(same_song(song, x) for x in before):
            return Result(f"{label} was already in {name}, so nothing was added.", route)
        refused = checked = False
        try:
            await self.home.add_to_playlist(pid, uri)
        except HomeError as e:   # it may have gone in all the same (a slow answer), so look anyway
            log.warning("couldn't add to a playlist: %s", e)
            refused = True
        tries, every = PLAYLIST_CHECK
        for i in range(tries):
            if i:
                await self._sleep(every)
            try:
                tracks = await self.home.playlist_tracks(pid)
            except HomeError:
                continue
            checked = True
            if any(same_song(song, x) for x in tracks):
                return Result(f"Added {label} to {name}. Checked: it's in the playlist.", route, changed=True)
        if not checked:
            return fail(f"Not confirmed: I couldn't look in {name} afterwards, so {label} may or may not be in it.", route)
        why = "Music Assistant couldn't add it (it may be a playlist he follows, not his own)" if refused else \
            "Music Assistant accepted it, but it isn't showing there"
        return fail(f"{label} isn't in {name}: {why}.", route)

    async def playlist_songs(self, playlist: str, search: str = "") -> Result:
        """What's in one of George's own playlists: how many songs, and the first PLAYLIST_SHOWN of them, or of those with
        every word of `search` in the title, artist or album. Read-only."""
        playlist, search = (" ".join(str(x or "").split())[:200] for x in (playlist, search))
        if not playlist:
            return fail("Look in which playlist?")
        d, err = self._music_player(None, need="playlists")
        if err:
            return err
        route = [HA, "Spotify"]
        name, pid, err = await self._which_playlist(d, playlist, route, "read")
        if err:
            return err
        tracks, err = await self._ask(self.home.playlist_tracks(pid), route)
        if err:
            return err
        total = f"{name} has {len(tracks)} song{'' if len(tracks) == 1 else 's'}"
        found = list(enumerate(tracks, 1))
        if search:
            words = re.findall(r"\w+", _plain(search)) or [_plain(search)]
            found = [(i, x) for i, x in found if all(w in _plain(_item(x)) for w in words)]
            found.sort(key=lambda p: _plain(p[1].get("name") or "") != _plain(search))   # that very title first
            total += f"; {len(found) or 'none'} of them match{'es' if len(found) == 1 else ''} '{search}'"
        if not found:
            return Result(total + ".", route)
        lines = [f"{i}. {song_label(x)}" for i, x in found[:PLAYLIST_SHOWN]]
        more = f"\n{len(found) - PLAYLIST_SHOWN} more not shown: search to find one." if len(found) > PLAYLIST_SHOWN else ""
        return Result(f"{total} (numbered by place in the playlist):\n" + "\n".join(lines) + more, route)

    async def _which_playlist(self, d, playlist: str, route: list, done: str) -> tuple[str, str, Result | None]:
        """(name, library id, None) of the one playlist of his that `playlist` clearly names, or what to say if there isn't
        just one. done: what then hasn't happened ("added")."""
        res, err = await self._ask(self.home.music_library(d.ma_entry, "playlist", limit=500), route)
        if err:
            return "", "", err
        found = self._playlists_named(res, playlist)
        if len(found) != 1:
            every = [x["name"] for x in (res or {}).get("items") or [] if x.get("name")]
            close = sorted(every, key=lambda n: -name_score(playlist, n))[:5]
            return "", "", fail(f"Nothing was {done}: '{playlist}' doesn't clearly match one of George's playlists. "
                                + (f"Closest (exact names): {'; '.join(close)}. Ask him which he means." if close else "He has none."), route)
        name, (where, _, pid) = found[0]["name"], found[0]["uri"].partition("://playlist/")
        if where != "library" or not pid:
            return "", "", fail(f"Nothing was {done}: {name} isn't in his Music Assistant library.", route)
        return name, pid, None

    async def _went_through(self, look) -> bool | None:
        """Whether a change to his library is really there: `look` is tried PLAYLIST_CHECK times. None: it couldn't look."""
        (tries, every), seen = PLAYLIST_CHECK, None
        for i in range(tries):
            if i:
                await self._sleep(every)
            try:
                seen = await look()
            except HomeError:
                continue
            if seen:
                return True
        return seen

    async def _change_library(self, change, look, done: str, what: str, route: list) -> Result:
        """Make one change to his library, then look whether it's there. what: the change in words, for when it isn't."""
        refused = False
        try:
            await change
        except HomeError as e:   # it may have gone through all the same (a slow answer), so look anyway
            log.warning("couldn't change the music library: %s", e)
            refused = True
        seen = await self._went_through(look)
        if seen:
            return Result(f"{done} Checked in Music Assistant.", route, changed=True)
        if seen is None:
            return fail(f"Not confirmed: I couldn't look afterwards, so I don't know whether I {what}.", route)
        return fail(f"I haven't {what}: Music Assistant {'refused' if refused else 'accepted it, but it is not showing there'}. "
                    "He can do it in the Spotify app.", route)

    async def create_playlist(self, name: str) -> Result:
        """A new, empty playlist on George's Spotify."""
        name = " ".join(str(name or "").split())[:100]
        if not name:
            return fail("What should the new playlist be called?")
        d, err = self._music_player(None, need="playlists")
        if err:
            return err
        route = [HA, "Spotify"]

        async def there() -> bool:
            res = await self.home.music_library(d.ma_entry, "playlist", limit=500)
            return any((x.get("name") or "").strip().lower() == name.lower() for x in (res or {}).get("items") or [])
        have, err = await self._ask(there(), route)
        if err:
            return err
        if have:
            return fail(f"Nothing was created: he already has a playlist called {name}.", route)
        return await self._change_library(self.home.create_playlist(name), there, f"Created the playlist {name}. It's empty.",
                                          f"created {name}", route)

    async def delete_playlist(self, playlist: str, confirm: bool = False, said: tuple = ()) -> Result:
        """Delete one of George's own playlists. The first call only asks. said: where the chat has got to (which chat, and
        the last things said in it): deleting takes a confirm from later in the same chat than the asking."""
        playlist = " ".join(str(playlist or "").split())[:200]
        if not playlist:
            return fail("Delete which playlist?")
        d, err = self._music_player(None, need="playlists")
        if err:
            return err
        route = [HA, "Spotify"]
        name, pid, err = await self._which_playlist(d, playlist, route, "deleted")
        if err:
            return err
        uri = f"library://playlist/{pid}"
        full, err = await self._ask(self.home.song(uri), route)
        if err:
            return err
        if full.get("is_editable") is not True:
            return fail(f"Nothing was deleted: {name} isn't one of his own playlists (he follows it, or Spotify makes it).", route)
        asked, at = self._deleting.get(pid, ((), 0.0))
        if not confirm or not asked or asked[0] != said[0] or asked == said or time.time() - at > DELETE_WAIT:
            self._deleting[pid] = (said, time.time())
            return fail(f"Not deleted yet: ask George to confirm he wants the playlist \"{name}\" deleted from his Spotify. Once he "
                        "has clearly said yes, call this again with confirm.", route)
        del self._deleting[pid]

        async def gone() -> bool:
            res = await self.home.music_library(d.ma_entry, "playlist", limit=500)
            return not any(x.get("uri") == uri for x in (res or {}).get("items") or [])
        return await self._change_library(self.home.library_remove("playlist", pid), gone, f"Deleted the playlist {name}.", f"deleted {name}", route)

    async def _on_now(self, d, route: list) -> tuple[dict, Result | None]:
        """The song on a speaker now, as Music Assistant has it, or what to say if there isn't one."""
        if not d.playing:
            return {}, fail(f"Nothing is playing on {d.name}.", route)
        q, err = await self._ask(self.home.music_queue(d.id), route)
        if err:
            return {}, err
        now = ((q or {}).get("current_item") or {}).get("media_item") or {}
        return (now, None) if "://track/" in (now.get("uri") or "") else ({}, fail(f"What's on {d.name} isn't a song from Spotify.", route))

    async def save_music(self, action: str, kind: str, name: str = "", artist: str = "", uri: str = "", target: str | None = None) -> Result:
        """Put a song, album or artist in George's Spotify library, or take it out (unlike, remove, unfollow). With no name or
        uri it's the song playing now, its album or its artist."""
        if action not in ("save", "remove") or kind not in LIBRARY:
            return fail("Nothing was changed: save or remove, and a track, album or artist?")
        save, place = action == "save", LIBRARY[kind]
        d, err = self._music_player(target, need="playlists")
        if err:
            return err
        route = [HA, "Spotify"]
        name, artist = (" ".join(str(x or "").split())[:200] for x in (name, artist))
        if uri:
            label = self._found_items.get(uri) or self._songs.get(uri)
            if not label or f"://{kind}/" not in uri:
                return fail(f"Nothing was changed: that uri isn't one of the {kind}s you were shown.", route)
        elif name:
            x, err = await self._find_item(d, kind, name, artist, save, route)
            if err:
                return err
            uri, label = x["uri"], _item(x)
        else:
            now, err = await self._on_now(d, route)
            if err:
                return err
            x = now if kind == "track" else (now.get("album") or {}) if kind == "album" else next(iter(now.get("artists") or []), {})
            if not x.get("uri"):
                return fail(f"Nothing was changed: Music Assistant doesn't say which {kind} this song is from. Give its name.", route)
            uri, label = x["uri"], _item({"artists": now.get("artists"), **x} if kind == "album" else x)
        full, err = await self._ask(self.home.song(uri), route)
        if err:
            return err
        if not save and not in_library(full):
            return Result(f"Music Assistant doesn't have {label} in your {place}, so there was nothing to remove.", route)
        after = service_uri(full) or uri   # its library uri goes when it's taken out

        async def look() -> bool:
            return in_library(await self.home.song(after)) is save
        change = self.home.library_add(after) if save else self.home.library_remove(kind, str(full.get("item_id") or uri.rsplit("/", 1)[-1]))
        done = f"{'added' if save else 'removed'} {label} {'to' if save else 'from'} your {place}"
        return await self._change_library(change, look, done[0].upper() + done[1:] + ".", done, route)

    async def _find_item(self, d, kind: str, name: str, artist: str, save: bool, route: list) -> tuple[dict, Result | None]:
        """The one song, album or artist with exactly this name, on Spotify (to save it) or in his library (to remove it).
        If there isn't just one, the closest go back to Claude with their uris."""
        same = lambda t: _norm_name(_plain(t)) or t.strip().lower()
        res, err = await self._ask(self.home.music_search(d.ma_entry, f"{name} {artist}".strip(), kind, limit=SONG_CHOICES) if save else
                                   self.home.music_library(d.ma_entry, kind, limit=500), route)
        if err:
            return {}, err
        items = [x for x in (res or {}).get(f"{kind}s" if save else "items") or [] if isinstance(x, dict) and x.get("uri") and x.get("name")]
        hits = [x for x in items if same(x["name"]) == same(name) and (not artist or kind == "artist" or same(artist) in same(_artists(x)))]
        if len(hits) == 1:
            return hits[0], None
        close = (hits or sorted(items, key=lambda x: -name_score(same(name), same(x["name"]))))[:SONG_CHOICES]
        if len(self._found_items) > 200:
            self._found_items.clear()
        self._found_items.update({x["uri"]: _item(x) for x in close})
        where = "on Spotify" if save else f"in his {LIBRARY[kind]}"
        return {}, fail(f"Nothing was changed: {'more than one' if hits else f'no {kind} {where}'} {'matches' if hits else 'is called'} '{name}'. "
                        + ("Closest: " + "; ".join(f"{_item(x)} uri={x['uri']}" for x in close)
                           + ". Call again with the uri of the one he means, or ask him which." if close else ""), route)

    async def new_releases(self, days: int = 30, start: int = 0, now: dt.datetime | None = None) -> Result:
        """Recent albums and singles from the artists in his library, NEW_ARTISTS at a time: each is a request to Spotify."""
        d, err = self._music_player(None, need="playlists")
        if err:
            return err
        route, now = [HA, "Spotify"], now or dt.datetime.now()
        days, start = max(1, min(365, int(days))), max(0, int(start))
        since = (now - dt.timedelta(days=days)).date()
        res, err = await self._ask(self.home.music_library(d.ma_entry, "artist", limit=500), route)
        if err:
            return err
        artists = [x for x in (res or {}).get("items") or [] if str(x.get("uri") or "").startswith("library://artist/")]
        if not artists[start:]:
            return Result("There are no more artists to check." if artists else "He follows no artists.", route)
        dated, undated, checked = {}, {}, 0
        for x in artists[start:start + NEW_ARTISTS]:
            try:
                albums = await self.home.artist_albums(x["uri"].rsplit("/", 1)[-1])
            except HomeError as e:   # Spotify limiting requests: more of them only makes it worse
                log.warning("new releases stopped: %s", e)
                break
            checked += 1
            for a in albums:
                day, year = released(a)
                if day and day >= since.isoformat():
                    dated[_item(a)] = day
                elif not day and year >= since.year:
                    undated[_item(a)] = year
        if not checked:
            return fail("I couldn't get the new releases from Spotify just now.", route)
        lines = [f"- {day}: {label}" for label, day in sorted(dated.items(), key=lambda p: p[1], reverse=True)[:40]]
        if undated:
            lines.append("Only the year is known, so these may not be new: " + "; ".join(f"{k} ({y})" for k, y in list(undated.items())[:20]))
        end = start + checked
        tail = f"\nChecked artists {start + 1} to {end} of {len(artists)}." + (f" Call again with start {end} for the rest." if end < len(artists) else "")
        return Result(f"Released since {since:%d %B %Y} by artists he follows:\n" + ("\n".join(lines) or "Nothing found.") + tail, route,
                      actions=[{"r": f"Checked {checked} artists for new releases.", "ok": True}])

    async def start_radio(self, target: str | None = None) -> Result:
        """Similar songs after the one playing now, instead of whatever was queued. The song itself plays on."""
        d, err = self._music_player(target)
        if err:
            return err
        route = [HA, d.name]
        now, err = await self._on_now(d, route)
        if err:
            return err
        label = song_label(now)

        async def go() -> Result:
            if not await self._spotify_ready(d, "track"):
                return self._not_ready(d, f"songs similar to {label}")
            r = await self._do([self._play(d, now["uri"], "track", True, "replace_next")], route,
                               f"Songs similar to {label} will follow it on {d.name}.", music=True)
            if not r.ok:
                return r
            if self._keeps_history(d):
                src = self._played_from
                src.update({"how": RADIO, "private": self.private} if src.get("noted", True) else {"follow": True})
            try:
                if not (await self.home.music_queue(d.id) or {}).get("next_item"):
                    return fail(f"Music Assistant accepted it, but nothing is queued after {label} on {d.name}.", route)
            except HomeError:
                pass
            return r
        return await self._within_grace(asyncio.create_task(go()), f"Finding songs similar to {label}. I'll say if it fails.", route)

    async def move_music(self, to: str, source: str | None = None) -> Result:
        """Move what's playing, with its queue, to another speaker."""
        able = [d for d in self.room.of("media") if d.search]
        if len(able) < 2:
            return fail(f"There's no other speaker to move the music to{f': only {names(able)} is connected' if able else ''}.", [HA])
        dest = self.room.find(to, "media")
        if dest is None or dest not in able:
            return fail(f"I can't move music to {to or 'that'}. These can: {names(able)}.", [HA])
        src = self.room.find(source, "media") if source else next((d for d in able if d.playing and d.id != dest.id), None)
        if src is None or src not in able or not src.playing or src.id == dest.id:
            return fail(f"Nothing is playing on {source or 'another speaker'} to move to {dest.name}.", [HA, dest.name])
        route = [HA, src.name, dest.name]

        async def go() -> Result:
            r = await self._do([self.home.transfer_music(src.id, dest.id)], route, f"Moved the music from {src.name} to {dest.name}.", music=True)
            if r.ok:
                # The old speaker stopping is wanted: without this watch_music would start it again.
                self.last_music[src.id], self.last_music[dest.id] = ("pause", time.time()), ("play", time.time())
                if not await self._confirm_playing(dest):
                    r = self._unconfirmed(dest, "", f"move the music to {dest.name}")
                else:
                    r.reply += self._apart(dest)
            return r
        return await self._within_grace(asyncio.create_task(go()), f"Moving the music to {dest.name}. I'll say if it fails.", route)

    # ---------- the sleep timer: kept in memory, so it lasts through a restart ----------
    def sleep_at(self) -> float:
        return float(self.mem.get("sleep_timer", "") or 0)

    def sleep_timer(self, minutes: float) -> Result:
        """Pause the music after this many minutes; 0 cancels it. A new one replaces the old."""
        try:
            minutes = float(minutes)
        except (TypeError, ValueError):
            return fail("After how many minutes?")
        if minutes <= 0:
            had = self.sleep_at()
            self.mem.set("sleep_timer", "")
            return Result("Sleep timer off." if had else "There was no sleep timer set.", ["Sleep timer"], changed=bool(had))
        if minutes > SLEEP_MAX:
            return fail(f"The sleep timer goes up to {SLEEP_MAX // 60} hours.")
        if not self.music_loading() and not any(d.playing for d in self.room.of("media")):
            return fail("Nothing is playing, so I haven't set a sleep timer.")
        at = time.time() + minutes * 60
        self.mem.set("sleep_timer", str(at))
        return Result(f"The music will pause at {fmt_time(at)}.", ["Sleep timer"], changed=True)

    async def check_sleep_timer(self, now: float | None = None) -> bool:
        """Each background tick: pause the music once the timer is up. If that fails it's tried again for SLEEP_LATE seconds."""
        now, at = time.time() if now is None else now, self.sleep_at()
        if not at or now < at:
            return False
        if now - at < SLEEP_LATE and not self.alarm_ringing():
            if not self.room.online:
                return False
            if self.music_loading() or any(d.playing for d in self.room.of("media")):
                self.asker = ("", False, False)   # nobody asked just now, as for an alarm
                r = await self.music("pause")
                if not r.ok:
                    log.warning("sleep timer: %s", r.reply)
                    return False
        self.mem.set("sleep_timer", "")
        return True

    async def set_volume(self, percent: int, target: str | None = None) -> Result:
        try:
            percent = max(0, min(100, int(percent)))
        except (TypeError, ValueError):
            return fail("What volume, as a percentage?")
        devs, err = self._pick("media", target, default_all=False)
        if err:
            return err
        d = next((x for x in self.room.of("media") if x.playing and not target), devs[0])
        if self.ducked and self.ducked["id"] == d.id:
            self._set_ducked(None)   # what he asks for now is what it stays at
        r = await self._do([self.home.set_volume(d.id, percent)], [HA, d.name], f"{d.name} volume {percent}%.", music=True)
        if r.ok:
            self.last_music[d.id] = (f"volume {percent}%", time.time())
            d.volume = percent  # shown straight away; Home Assistant reports it a few seconds later
        return r

    async def seek(self, seconds: float, target: str | None = None) -> Result:
        d, err = self._music_player(target)
        if err:
            return err
        try:
            seconds = max(0.0, float(seconds))
        except (TypeError, ValueError):
            return fail("To what point in the song?")
        if d.duration and seconds >= d.duration:
            return fail(f"This track is only {_mmss(d.duration)} long.", [HA, d.name])
        return await self._do([self.home.seek(d.id, seconds)], [HA, d.name], f"Skipped to {_mmss(seconds)} on {d.name}.")

    async def shuffle_repeat(self, shuffle: bool | None = None, repeat: str | None = None,
                             target: str | None = None) -> Result:
        """Shuffle on or off and/or repeat off, all or one, on one speaker (the playing one by default)."""
        if shuffle is None and repeat not in ("off", "all", "one"):
            return fail("Shuffle on or off, or repeat off, all or one?")
        repeat = repeat if repeat in ("off", "all", "one") else None
        able = [d for d in self.room.of("media") if (shuffle is None or d.can_shuffle) and (repeat is None or d.can_repeat)]
        if not able:
            return fail(f"{names(self.room.of('media')) or 'No speaker'} can't do that." if self.room.of("media") else NONE_OF["media"])
        if target:
            d = self.room.find(target, "media")
            if d is None or d not in able:
                return fail(f"{target} can't do that. These can: {names(able)}.", [HA])
        else:
            d = next((x for x in able if x.playing), able[0])
        parts = ([f"shuffle {'on' if shuffle else 'off'}"] if shuffle is not None else []) + \
                ([f"repeat {'off' if repeat == 'off' else 'this track' if repeat == 'one' else 'on'}"] if repeat else [])
        msg = " and ".join(parts) + f" for {d.name}."
        msg = msg[0].upper() + msg[1:]
        return await self._do([self.home.shuffle_repeat(d.id, shuffle, repeat)], [HA, d.name], msg)

    def music_labels(self, now: float | None = None) -> dict[str, str]:
        """The "Last sent" label for each speaker, dropping any idle for an hour."""
        now = time.time() if now is None else now
        self.last_music = {k: v for k, v in self.last_music.items() if now - v[1] < MUSIC_IDLE}
        return {k: last_sent(a, ts, now) for k, (a, ts) in self.last_music.items()}

    def jabra_muted(self) -> bool:
        return self.mem.get("jabra_muted", "") == "1"

    async def jabra_mic(self, muted: bool) -> Result:
        """Mute or unmute the Jabra speakerphone's microphone. It's on the box, not in Home Assistant: the voice
        service stops listening (and flips the Jabra's own mic switch). Remembered, and sent again on reconnect."""
        if self.to_voice is None or not self.voice_on() or not await self.to_voice({"t": "mic", "muted": muted}):
            return fail(f"The Jabra speakerphone isn't connected, so I can't {'mute' if muted else 'unmute'} it.")
        self.mem.set("jabra_muted", "1" if muted else "")
        if muted:
            return Result("Jabra mic muted. I can't hear you through it until you unmute it on the wall or your phone.",
                          ["Jabra"], changed=True)
        return Result("Jabra mic on.", ["Jabra"], changed=True)

    def voice_volume(self) -> int:
        """How loud Sterling's own voice is, 0-100. Separate from the music: the voice service turns its speech
        up or down itself, so the Soundbar's music volume never changes."""
        try:
            return max(0, min(100, int(self.mem.get("voice_volume", "") or 100)))
        except ValueError:
            return 100

    async def set_voice_volume(self, percent: int) -> Result:
        """Remembered, and sent to the voice service now (if it's connected) and again on every reconnect."""
        try:
            percent = max(0, min(100, int(percent)))
        except (TypeError, ValueError):
            return fail("What voice volume, as a percentage?")
        self.mem.set("voice_volume", str(percent))
        if self.to_voice is not None and self.voice_on():
            await self.to_voice({"t": "voice_volume", "percent": percent})
        return Result(f"Voice volume {percent}%.", ["Voice"], changed=True)

    def music_speaker(self):
        """The speaker the music volume slider controls: the Soundbar, or the first speaker if none is called that. With a
        pair, the one he's using, which the room lists first."""
        media = self.room.of("media")
        if any(d.pair for d in media):
            return media[0]
        return next((d for d in media if "soundbar" in d.name.lower()), media[0] if media else None)

    def alarm_speaker(self):
        """The one that wakes him: never the pair, which needs the Wi-Fi and both halves."""
        return next((d for d in self.room.of("media") if not d.pair), None) if any(d.pair for d in self.room.of("media")) else self.music_speaker()

    async def sophie(self) -> Result:
        """The "Sophie's here" scene: the bedroom light goes red and "Earned It" plays on the Soundbar.
        If one half fails the other still happens, and the reply says what didn't."""
        rgb, percent = SOPHIE_LIGHT
        bed = next((d for d in self.room.of("light") if "bedroom" in d.name.lower()), None)
        light = await self.lights(True, percent, target=bed.id if bed else None, rgb=rgb)
        d = self.music_speaker()
        music = await self.play_music(SOPHIE_MUSIC, "track", target=d.name, how="Sophie's here") if d else fail(NONE_OF["media"])
        return Result(f"{light.reply} {music.reply}", list(dict.fromkeys(light.route + music.route)),
                      changed=light.changed or music.changed, ok=light.ok and music.ok)

    async def remind(self, text: str, due: float | None, private: bool = False, topic: str = "") -> Result:
        """private: he wants this one kept to his phone. topic: "money" or "health" if it's about that."""
        text = text.strip().rstrip(".")
        if not text:
            return fail("What should I remind you about?", REMIND)
        marks = self.marks(text, topic)
        marks["private"] = marks["private"] or private
        self.mem.add_reminder(text, due, **marks)
        return self._reminder_saved(text, due, marks)

    @staticmethod
    def _reminder_saved(text: str, due: float | None, marks: dict) -> Result:
        when = f" at {fmt_due(due)}" if due else ""
        return Result(f"Saved: {text}{when}." + (" It comes up on his phone, not in the room." if any(marks.values()) else ""), REMIND, changed=True)

    async def wake_light(self) -> Result:
        """George's alarm went off: the lights come on dim and warm, then fade up to bright over a minute."""
        kelvin = WAKE_KELVIN if any(d.whites for d in self.room.of("light")) else None
        r = await self.lights(True, 1, kelvin=kelvin)
        return await self.lights(True, 100, kelvin=kelvin, transition=WAKE_FADE) if r.ok else r

    def set_wake_time(self, when: str) -> Result:
        """The fixed wake time for the wake-up light ("07:00"), or "off". Used when the phone's alarm isn't in Home Assistant."""
        when = str(when or "").strip().lower()
        if when in ("off", "none", ""):
            self.mem.set("wake_time", "")
            return Result("Wake-up light off.", ["Wake light"], changed=True)
        m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", when)
        if not m or int(m[1]) > 23 or int(m[2]) > 59:
            return fail("Give the wake time as HH:MM, e.g. 07:00.")
        hm = f"{int(m[1]):02d}:{m[2]}"
        self.mem.set("wake_time", hm)
        return Result(f"The lights will fade up at {hm} every day.", ["Wake light"], changed=True)

    def wake_status(self) -> str:
        """For Claude: what the wake-up light follows."""
        r, fixed = self.room, self.mem.get("wake_time", "") or ""
        if getattr(r, "alarm_entity", ""):
            return (f"Wake-up light: follows the alarm on George's phone ({r.alarm_entity}); "
                    + (f"next alarm {fmt_time(dt.datetime.fromisoformat(r.next_alarm).timestamp())}." if r.next_alarm else "no alarm set."))
        return ("Wake-up light: the phone's alarm isn't in Home Assistant (in the Home Assistant companion app on Android, turn on "
                "Settings > Companion app > Manage sensors > Next alarm; the iPhone app doesn't have it). "
                + (f"Fixed wake time {fixed}." if fixed else "No fixed wake time set (set_wake_time)."))

    # ---------- lights off when George is out (the hub's check_away does it) ----------
    def away_light(self) -> bool:
        return self.mem.get("away_light", "1") == "1"

    def set_away_light(self, on: bool) -> Result:
        self.mem.set("away_light", "1" if on else "0")
        return Result("Lights will dim and go off when you've been out for about 10 minutes." if on
                      else "Lights will stay as they are when you go out.", [HA], changed=True)

    def bed_light(self) -> bool:
        return self.mem.get("bed_light", "1") == "1"

    def set_bed_light(self, on: bool) -> Result:
        self.mem.set("bed_light", "1" if on else "0")
        return Result("At night, the lights will dim and go off when your phone's Sleep Focus comes on." if on
                      else "Your phone's Sleep Focus won't change the lights.", [HA], changed=True)

    def phone_status(self) -> str:
        """For Claude: what George's phone shares about itself, and whether the lights follow it at bedtime."""
        p = getattr(self.room, "phone", {})
        if not p:
            return "His phone isn't sharing its battery, charging or Focus with Home Assistant yet."
        bits = ([f"battery {p['battery']}%"] if "battery" in p else []) \
            + ([("charging" if p["charging"] else "not charging")] if "charging" in p else []) \
            + ([f"Focus {'on' if p['focus'] else 'off'}"] if "focus" in p else [])
        return ("His phone: " + ", ".join(bits) + ". Lights off at bedtime (at night, when its Sleep Focus comes on): "
                + ("on." if self.bed_light() else "switched off (set_bed_light)."))

    def away_note(self) -> dict:
        """The lights turned off because George was out, until they're next on: {"ids": [...], "text": "..."}, or {}."""
        return json.loads(self.mem.get("away_note", "") or "{}")

    def away_status(self) -> str:
        """For Claude: whether the lights go off when George is out, and whether they just did."""
        if not self.away_light():
            return "Lights off when he's out: switched off (set_away_light)."
        note = self.away_note()
        return ("Lights off when he's out: on; they dim, then go off, after about 10 minutes away, and never come back on by themselves."
                + ("" if getattr(self.room, "presence_entity", "") else " It can't work yet: his phone's location isn't in Home Assistant.")
                + (f" Last time: {note['text']}." if note else ""))

    # ---------- alarms: sound and light, kept in memory so they last through restarts ----------
    def alarms(self) -> list[dict]:
        """Each alarm is one-off {"id", "at": timestamp} or repeating {"id", "time": "HH:MM", "days": [0-6, Monday 0]},
        with "music" (empty: the default) and, for repeating ones, "last": the date it last went off, and "skip": dates it won't."""
        saved = self._read_alarms("alarms")
        return saved if saved is not None else self._read_alarms("alarms_good") or []

    def _read_alarms(self, key: str) -> list[dict] | None:
        """None if there's no list there or it can't be read, which isn't the same as no alarms."""
        try:
            alarms = json.loads(self.mem.get(key) or "null")
        except ValueError:
            return None
        ok = isinstance(alarms, list) and all(isinstance(a, dict) and "id" in a and ("at" in a or ("time" in a and "days" in a)) for a in alarms)
        return alarms if ok else None

    def _save_alarms(self, alarms: list[dict], *events: tuple[str, str, str]) -> None:
        """events: (what happened, which alarm, what caused it), for the alarm history."""
        self.mem.save_alarms(json.dumps(alarms), events)

    def _check_saved_alarms(self) -> str:
        """At startup: puts back any alarm that's in the last good copy but not in the list. Returns what to tell George, or ""."""
        saved, good = self._read_alarms("alarms"), self._read_alarms("alarms_good")
        if saved is None and self.mem.get("alarms"):
            log.warning("the saved alarms can't be read; %s", "using the last good copy" if good is not None else "there's no copy")
            self.mem.add_alarm_history("couldn't be read", "the saved list", "found when Sterling started")
        have = {a["id"] for a in saved or []}
        lost = [a for a in good or [] if a["id"] not in have]
        if lost or (saved if saved is not None else good) is not None and saved != good:
            self._save_alarms((saved or []) + lost, *[("put back", self._alarm_named(a), "missing when Sterling started") for a in lost])
        if not lost:
            return ""
        text = f"Check your alarms: {_and([self._alarm_named(a) for a in lost])} had gone missing, so I put {'it' if len(lost) == 1 else 'them'} back."
        self.mem.add_pending(text)   # shown in the phone's inbox
        return text

    def _alarm_named(self, a: dict) -> str:
        """An alarm as the history has it: with its date, as "tomorrow" would be wrong by the time it's read."""
        return f"{dt.datetime.fromtimestamp(a['at']).astimezone():%H:%M on %a %d %b}" if "at" in a else self._alarm_when(a)

    def _alarm_cause(self) -> str:
        return {"phone": "asked on the phone", "wall": "asked at the wall", "voice": "asked by voice"}.get(self.asker[0], "asked")

    def alarm_music(self) -> str:
        return self.mem.get("alarm_music", "") or ALARM_MUSIC

    @staticmethod
    def _days_words(days: list[int]) -> str:
        if len(days) == 7:
            return "every day"
        if days == [0, 1, 2, 3, 4]:
            return "every weekday"
        if days == [5, 6]:
            return "every weekend day"
        return "every " + _and([DAYS[d].title() for d in days])

    def _alarm_when(self, a: dict) -> str:
        if "at" in a:
            t = dt.datetime.fromtimestamp(a["at"]).astimezone()
            when = fmt_due(a["at"])
            return when + (f" ({t:%a %d %b})" if when.endswith(("today", "tomorrow")) else "")
        return f"{a['time']} {self._days_words(a['days'])}"

    def _next_ring(self, a: dict, now: dt.datetime) -> dt.datetime:
        if "at" in a:
            return dt.datetime.fromtimestamp(a["at"]).astimezone()
        h, m = (int(x) for x in a["time"].split(":"))
        skip = a.get("skip", [])
        for i in range(8 + 7 * len(skip)):
            t = (now + dt.timedelta(days=i)).replace(hour=h, minute=m, second=0, microsecond=0)
            if t.weekday() in a["days"] and t > now and t.date().isoformat() not in skip:
                return t
        return now + dt.timedelta(days=8)

    @staticmethod
    def _skipped(a: dict, now: dt.datetime) -> list[dt.date]:
        """The mornings a repeating alarm is to skip, without the ones that are over."""
        return [d for d in map(dt.date.fromisoformat, a.get("skip", [])) if d >= now.date()]

    def _skip_words(self, a: dict, now: dt.datetime) -> str:
        days = self._skipped(a, now)
        return f" (skipping {_and([f'{d:{FULL_DAY}}' for d in days])})" if days else ""

    def _alarm_does(self, music: str) -> str:
        lights, d = self.room.of("light"), self.alarm_speaker()
        bits = [f"{names(lights)} fade{'s' if len(lights) == 1 else ''} up"] if lights else []
        if d is not None:
            bits.append(f"{music} plays on {d.name}" if d.search else f"the music resumes on {d.name}")
        return _and(bits)

    def set_alarm(self, when: str, date: str | None = None, days: list | None = None, music: str | None = None,
                  default: bool = False, now: dt.datetime | None = None, volume: int | None = None) -> Result:
        """A one-off alarm (the next time it's that time, or on `date`) or a repeating one (on `days`)."""
        if isinstance(volume := self._alarm_volume(volume), Result):
            return volume
        if not self.room.of("light") and self.music_speaker() is None:
            return fail("There's no light or speaker connected, so an alarm couldn't wake you.")
        m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", str(when or "").strip())
        if not m or int(m[1]) > 23 or int(m[2]) > 59:
            return fail("Give the alarm time as HH:MM, e.g. 07:00.")
        h, mins = int(m[1]), int(m[2])
        try:
            idx = sorted({DAYS.index(str(x).strip().lower()[:3]) for x in days or []})
        except ValueError:
            return fail("Give the days as mon, tue, wed, thu, fri, sat or sun.")
        music = " ".join(str(music or "").split())[:200]
        if default and music:
            self.mem.set("alarm_music", music)
        now = now or dt.datetime.now().astimezone()
        alarms = self.alarms()
        a = {"id": max([x["id"] for x in alarms], default=0) + 1, "music": music, **({"volume": volume} if volume else {})}
        t = now.replace(hour=h, minute=mins, second=0, microsecond=0)
        if idx:
            a["time"], a["days"] = f"{h:02d}:{mins:02d}", idx
            if t <= now:
                a["last"] = now.date().isoformat()   # today's has passed: don't go off straight away
        else:
            if date:
                try:
                    t = dt.datetime.combine(dt.date.fromisoformat(date), dt.time(h, mins)).astimezone()
                except ValueError:
                    return fail("Give the date as YYYY-MM-DD.")
                if t <= now:
                    return fail("That time has already gone.")
            elif t <= now:
                t += dt.timedelta(days=1)
            a["at"] = t.timestamp()
        self._save_alarms(alarms + [a], ("set", self._alarm_named(a), self._alarm_cause()))
        return self._alarm_saved(a)

    @staticmethod
    def _alarm_volume(v) -> int | None | Result:
        if v is None:
            return None
        try:
            v = int(v)
        except (TypeError, ValueError):
            return fail("What volume, as a percentage?")
        lo, hi = ALARM_VOLUMES
        return v if lo <= v <= hi else fail(f"An alarm's volume can be {lo} to {hi}%.")

    def _alarm_saved(self, a: dict, skips: str = "") -> Result:
        loud = f", building up to {a['volume']}% volume" if a.get("volume") and self.music_speaker() is not None else ""
        return Result(f"Alarm set for {self._alarm_when(a)}{skips}: {self._alarm_does(a.get('music') or self.alarm_music())}{loud}.",
                      ["Alarm"], changed=True)

    def change_alarm(self, which: str, when: str | None = None, date: str | None = None, days: list | None = None,
                     music: str | None = None, now: dt.datetime | None = None, volume: int | None = None) -> Result:
        """Change one alarm in place, by its number in list_alarms or its time (HH:MM). What isn't given stays as it was."""
        now = now or dt.datetime.now().astimezone()
        a = self._pick_alarm(which, now)
        if isinstance(a, Result):
            return a
        was = self._alarm_named(a)
        when, music = str(when or "").strip(), " ".join(str(music or "").split())[:200]
        if isinstance(volume := self._alarm_volume(volume), Result):
            return volume
        if not (when or date or days or music or volume):
            return fail("What should change: the time, days, date, music or volume?")
        if date and days:
            return fail("Give either a date or days, not both.")
        if when or date or days:
            old = self._next_ring(a, now)
            h, mins = old.hour, old.minute
            if when:
                m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", when)
                if not m or int(m[1]) > 23 or int(m[2]) > 59:
                    return fail("Give the alarm time as HH:MM, e.g. 07:00.")
                h, mins = int(m[1]), int(m[2])
            try:
                idx = sorted({DAYS.index(str(x).strip().lower()[:3]) for x in days or []})
            except ValueError:
                return fail("Give the days as mon, tue, wed, thu, fri, sat or sun.")
            if not idx and not date:
                idx = a.get("days", [])   # still repeating, or still one-off
            for k in ("at", "time", "days", "last", "snooze"):
                a.pop(k, None)
            if date or days:
                a.pop("skip", None)   # a new set of days starts afresh, which is also how a skip is undone
            if idx:
                a["time"], a["days"] = f"{h:02d}:{mins:02d}", idx
                if now.replace(hour=h, minute=mins, second=0, microsecond=0) <= now:
                    a["last"] = now.date().isoformat()   # today's has passed: don't go off straight away
            else:
                try:
                    t = dt.datetime.combine(dt.date.fromisoformat(date) if date else old.date(), dt.time(h, mins)).astimezone()
                except ValueError:
                    return fail("Give the date as YYYY-MM-DD.")
                if t <= now:
                    return fail("That time has already gone.")
                a["at"] = t.timestamp()
        if music:
            a["music"] = music
        if volume:
            a["volume"] = volume
        self._save_alarms([a if x["id"] == a["id"] else x for x in self.alarms()],
                          ("changed", f"{was}, now {self._alarm_named(a)}", self._alarm_cause()))
        return self._alarm_saved(a, self._skip_words(a, now))

    def list_alarms(self, now: dt.datetime | None = None) -> Result:
        """George's alarms, numbered soonest first."""
        now = now or dt.datetime.now().astimezone()
        alarms = sorted(self.alarms(), key=lambda a: self._next_ring(a, now))
        if not alarms:
            return Result("No alarms set.", ["Alarm"])
        return Result("\n".join(f"{i}. {self._alarm_when(a)}{self._skip_words(a, now)}{' (snoozed)' if a.get('snooze') else ''}, "
                                f"playing {a.get('music') or self.alarm_music()}{f" at {a['volume']}%" if a.get('volume') else ''}" for i, a in enumerate(alarms, 1)), ["Alarm"],
                      card={"kind": "alarms", "items": [{"title": self._alarm_when(a) + self._skip_words(a, now), "when": ""} for a in alarms]})

    def alarm_history(self) -> str:
        """For Claude, under the list: what happened to his alarms lately, newest first."""
        lines = [f"{dt.datetime.fromtimestamp(h['ts']).astimezone():%a %d %b %H:%M}: {h['what']}: {h['alarm']} ({h['cause']})" for h in self.mem.alarm_history()]
        return "\n\nAlarm history, newest first:\n" + "\n".join(lines) if lines else ""

    def alarm_list(self, now: dt.datetime | None = None) -> list[dict]:
        """The alarms for a screen, soonest first: when each next goes off, and which days."""
        now = now or dt.datetime.now().astimezone()
        return [{"id": a["id"], "next": t.isoformat(), "time": f"{t:%H:%M}", "days": self._days_words(a["days"]) if "days" in a else "",
                 "snooze": bool(a.get("snooze"))} for t, a in sorted(((self._next_ring(a, now), a) for a in self.alarms()), key=lambda x: x[0])]

    def drop_alarm(self, aid: int) -> Result:
        """The button beside an alarm: cancel exactly that one."""
        a = next((x for x in self.alarms() if x["id"] == aid), None)
        if a is None:
            return fail("That alarm isn't there any more.")
        self._save_alarms([x for x in self.alarms() if x["id"] != aid], ("cancelled", self._alarm_named(a), self._alarm_cause()))
        return Result(f"Cancelled the alarm for {self._alarm_when(a)}.", ["Alarm"], changed=True)

    def _pick_alarm(self, which: str, now: dt.datetime, day: dt.date | None = None) -> dict | Result:
        """The one alarm with this number in list_alarms or this time (HH:MM), and due on `day` if that's given, or what to
        say if there isn't just one."""
        which = str(which or "").strip().rstrip(".").lower()
        alarms = sorted(self.alarms(), key=lambda a: self._next_ring(a, now))
        if not which:
            return fail("Which alarm? Give its number or time.")
        if which.isdigit():
            n = int(which)
            if not 1 <= n <= len(alarms):
                return fail(f"There's no alarm {n}." + ("" if alarms else " There are no alarms set."))
            hits = [alarms[n - 1]]
        else:
            m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", which)
            hm = f"{int(m[1]):02d}:{m[2]}" if m else which
            hits = [a for a in alarms if self._next_ring(a, now).strftime("%H:%M") == hm]
        if not hits:
            return fail(f"There's no alarm at {which}.")
        if day and not (hits := [a for a in hits if self._rings_on(a, day, now)]):
            return fail(f"Nothing changed: alarm {which} isn't due to ring on {day:{FULL_DAY}}. {self._next_alarm_words(now)}")
        if len(hits) > 1:
            return fail("More than one alarm matches: " + "; ".join(self._alarm_when(a) for a in hits) + ". Which one?")
        return hits[0]

    def _alarm_day(self, date: str, now: dt.datetime) -> dt.date | Result:
        """"today", "tomorrow", a weekday (the next one, today included) or YYYY-MM-DD, by the house clock. Before 5am he may
        not have slept yet, so today and tomorrow could each be either morning: what to ask, instead of a guess."""
        text, today = str(date).strip().lower(), now.date()
        tomorrow = today + dt.timedelta(days=1)
        if text in ("today", "tomorrow"):
            if now.hour < 5:
                return fail(f"Nothing changed: it's {now:%H:%M}, so \"{text}\" could mean {today:{FULL_DAY}} or {tomorrow:{FULL_DAY}}. "
                            "Ask which morning is meant, then give that date as YYYY-MM-DD.")
            return today if text == "today" else tomorrow
        for day in (today + dt.timedelta(days=i) for i in range(7)):
            if text in (f"{day:%A}".lower(), DAYS[day.weekday()]):
                return day
        try:
            return dt.date.fromisoformat(text)
        except ValueError:
            return fail("Nothing changed: give the date as today, tomorrow, a weekday or YYYY-MM-DD.")

    @staticmethod
    def _rings_on(a: dict, day: dt.date, now: dt.datetime) -> bool:
        """Whether this alarm is still to go off on that day."""
        if "at" in a:
            return dt.datetime.fromtimestamp(a["at"]).date() == day
        return day.weekday() in a["days"] and day.isoformat() not in a.get("skip", []) \
            and (day.isoformat(), a["time"]) > (now.date().isoformat(), f"{now:%H:%M}")

    def _next_alarm_words(self, now: dt.datetime) -> str:
        rings = [self._next_ring(a, now) for a in self.alarms()]
        return f"The next alarm rings at {min(rings):%H:%M on {FULL_DAY}}." if rings else "No alarms are set now."

    def cancel_alarm(self, which: str, date: str | None = None, now: dt.datetime | None = None) -> Result:
        """Cancel one alarm by its number in list_alarms or its time (HH:MM), or "all". With a date, only what rings that day:
        a repeating alarm skips it and keeps repeating."""
        now = now or dt.datetime.now().astimezone()
        alarms, day = self.alarms(), None
        if date and isinstance(day := self._alarm_day(date, now), Result):
            return day
        every = str(which or "").strip().rstrip(".").lower() == "all"
        if every:
            hits = [a for a in alarms if day is None or self._rings_on(a, day, now)]
            if not hits:
                return Result(f"Nothing changed: no alarm is due to ring on {day:{FULL_DAY}}. {self._next_alarm_words(now)}" if day
                              else "There were no alarms set.", ["Alarm"])
        else:
            a = self._pick_alarm(which, now, day)
            if isinstance(a, Result):
                return a
            hits = [a]
        gone, events, said = set(), [], []
        cause = self._alarm_cause() + (", all of them" if every and day is None else "")
        for a in hits:
            ring = self._next_ring(a, now)
            if "at" in a or day is None:
                gone.add(a["id"])
                events.append(("cancelled", self._alarm_named(a), cause))
                said.append(f"Cancelled the alarm for {ring:%H:%M on {FULL_DAY}}." if "at" in a else
                            f"Cancelled the alarm for {self._alarm_when(a)}, which was next due on {ring:{FULL_DAY}}.")
            else:
                a["skip"] = sorted(d.isoformat() for d in [*self._skipped(a, now), day])
                events.append(("skipped once", f"{self._alarm_named(a)}, on {day:{FULL_DAY}}", cause))
                said.append(f"Skipped the {a['time']} alarm on {day:{FULL_DAY}} only: it still repeats {self._days_words(a['days'])}.")
        changed = {a["id"]: a for a in hits}
        self._save_alarms([changed.get(x["id"], x) for x in alarms if x["id"] not in gone], *events)
        return Result(" ".join([*said, self._next_alarm_words(now)]), ["Alarm"], changed=True)

    def due_alarms(self, now: dt.datetime) -> list[dict]:
        """The alarms going off now, each once. One-off alarms are removed when they go off, or once missed."""
        alarms, keep, due, missed = self.alarms(), [], [], []
        for a in alarms:
            if "at" in a:
                late = now.timestamp() - a["at"]
                if late >= 0:
                    (due if late < ALARM_WINDOW else missed).append(a)
                    continue
            else:
                h, m = (int(x) for x in a["time"].split(":"))
                t = now.replace(hour=h, minute=m, second=0, microsecond=0)
                if now.weekday() in a["days"] and t <= now and now.date().isoformat() not in (a.get("last"), *a.get("skip", [])):
                    a["last"] = now.date().isoformat()   # gone off or missed: either way, not again today
                    (due if now < t + dt.timedelta(seconds=ALARM_WINDOW) else missed).append(a)
            keep.append(a)
        if due or missed:
            self._save_alarms(keep, *[("went off", self._alarm_named(a), "its time came") for a in due],
                              *[("expired without going off", self._alarm_named(a),
                                 f"Sterling wasn't running or was held up for {ALARM_WINDOW // 60} minutes from its time") for a in missed])
        return due

    def alarm_ringing(self) -> dict | None:
        r = self.ringing
        return r if r and time.time() - r["since"] < ALARM_RINGING else None

    async def ring_alarm(self, a: dict) -> Result:
        """The alarm goes off: the wake-up light (not again for a snooze) and the music, starting quiet.
        The hub then runs ramp_alarm to turn it up."""
        done = []
        self.asker = ("", False, False)   # nobody asked just now: a late failure only shows on the screens
        if self.room.of("light") and not a.get("snooze"):
            r = await self.wake_light()
            done += [r.reply] if r.ok else []
        d = self.alarm_speaker()
        self._set_ducked(None)   # the alarm sets its own volume
        self.ringing = {"id": a["id"], "speaker": d.id if d else None, "since": time.time(), "music": a.get("music", ""),
                        "volume": a.get("volume")}
        if d is not None:
            try:
                await self.home.set_volume(d.id, ALARM_VOLUME[0])
            except HomeError:
                pass
            r = await (self.play_music(a.get("music") or self.alarm_music(), target=d.id, how="alarm") if d.search
                       else self.music("play", target=d.id))
            done += [r.reply] if r.ok else []
        return Result(" ".join(done), ["Alarm"], changed=bool(done), ok=bool(done))

    async def ramp_alarm(self, sleep=asyncio.sleep) -> None:
        """Turn the alarm music up gently, until it's stopped or snoozed."""
        r = self.ringing
        if not r or not r["speaker"]:
            return
        lo, hi = ALARM_VOLUME[0], r.get("volume") or ALARM_VOLUME[1]
        for i in range(1, ALARM_STEPS + 1):
            await sleep(ALARM_RAMP / ALARM_STEPS)
            if self.ringing is not r:
                return
            try:
                await self.home.set_volume(r["speaker"], lo + (hi - lo) * i // ALARM_STEPS)
            except HomeError:
                return

    async def stop_alarm(self, snooze: bool = False) -> Result:
        """Stop the alarm that's going off (the music pauses; the lights stay up), or snooze it for SNOOZE minutes."""
        r = self.alarm_ringing()
        if not r:
            return fail("No alarm is going off right now.", ["Alarm"])
        self.ringing = None
        self.cancel_music()   # alarm music still loading mustn't start now
        if r["speaker"]:
            try:
                with no_wait():   # a snooze has to be saved now, whatever the speaker does
                    await self.home.music(r["speaker"], "pause")
            except HomeError:
                pass
        if not snooze:
            return Result("Alarm off.", ["Alarm"], changed=True)
        alarms = self.alarms()
        at = time.time() + SNOOZE * 60
        a = {"id": max([x["id"] for x in alarms] + [r["id"]]) + 1, "at": at, "music": r["music"], "snooze": True,
             **({"volume": r["volume"]} if r.get("volume") else {})}
        self._save_alarms(alarms + [a], ("snoozed", f"until {self._alarm_named(a)}", self._alarm_cause()))
        return Result(f"Snoozed until {dt.datetime.fromtimestamp(at).astimezone():%H:%M}.", ["Alarm"], changed=True)

    def _reminders(self, quiet: bool = False) -> tuple[list[dict], str]:
        """The open ones as this answer may have them, and the line about any that are left out."""
        rems = self.mem.reminders(**self.asked)
        return self._hush(rems, "text", quiet=quiet), self._left(self.mem.reminders(), rems)

    def list_reminders(self, quiet: bool = False) -> Result:
        """George's open reminders, numbered in the order the phone shows them."""
        rems, left = self._reminders(quiet)
        if not rems:
            return Result(f"None to list here.{left}" if left else "No reminders saved.", ["Reminders"])
        return Result("\n".join(f"{i}. {r['text']} ({fmt_due(r['due']) if r['due'] else 'no time set'})"
                                for i, r in enumerate(rems, 1)) + left, ["Reminders"],
                      card={"kind": "reminders", "items": [{"title": r["text"], "when": fmt_due(r["due"]) if r["due"] else "",
                                                            "quiet": bool(r.get("quiet")), "private": bool(r.get("private"))} for r in rems]})

    async def iphone_reminders(self, quiet: bool = False) -> Result:
        """His iPhone's reminders, as its Home Assistant app last synced them. Read-only."""
        route = [HA, "iPhone reminders"]
        if not getattr(self.room, "todo_entity", ""):
            return fail("His iPhone reminders aren't in Home Assistant.", route)
        try:
            items = [i for i in await self.home.todo() if i.get("summary")]
        except HomeError:
            return fail("I couldn't read the iPhone reminders from Home Assistant just now.", route)
        if not items:
            return Result("No open iPhone reminders.", route)
        items = self._hush([{**i, "quiet": bool(quiet_topic(f"{i['summary']}\n{i.get('description') or ''}"))} for i in items],
                           "summary", "description", quiet=quiet)
        return Result("Open on his iPhone, as last synced (a date may only be in the words, and \"tomorrow\" was true when he wrote it):\n"
                      + "\n".join(f"- {i['summary']}" + (f" (due {i['due']})" if i.get("due") else "")
                                  + (f": {i['description'][:200]}" if i.get("description") else "") for i in items[:100]), route,
                      card={"kind": "reminders", "items": [{"title": i["summary"], "when": "", "day": i.get("due") or "", "quiet": bool(i.get("quiet"))} for i in items]})

    def _find_reminders(self, which: str) -> list[dict] | Result:
        """The reminders with this number in list_reminders or this text (at least one), or what to say if there are none."""
        which = str(which or "").strip().rstrip(".")
        rems, left = self._reminders(quiet=True)   # he's named one, or gives its number
        if not which:
            return fail("Which reminder? Give its number or name.")
        if which.isdigit():
            n = int(which)
            if not 1 <= n <= len(rems):
                return fail(f"There's no reminder {n}." + (left or ("" if rems else " There are no reminders saved.")))
            return [rems[n - 1]]
        hits = [r for r in rems if r["text"].lower() == which.lower()] or \
               [r for r in rems if which.lower() in r["text"].lower()]
        return hits or fail(f"There's no reminder matching '{which}'.{left}")

    def update_reminder(self, which: str, text: str = "", due: float | None = None, topic: str = "") -> Result:
        """Change one reminder in place, by its number in list_reminders or its text. What isn't given stays as it was."""
        hits = self._find_reminders(which)
        if isinstance(hits, Result):
            return hits
        if len(hits) > 1:
            return fail("Nothing changed: more than one reminder matches: " + "; ".join(
                f"{r['text']} ({fmt_due(r['due']) if r['due'] else 'no time set'})" for r in hits) + ". Which one?")
        text = text.strip().rstrip(".")
        if not (text or due or topic in audience.QUIET_TOPICS):
            return fail("What should change: the time, the wording or the topic?")
        r = hits[0]
        marks = {"private": bool(r["private"]), "quiet": bool(r["quiet"]) or topic in audience.QUIET_TOPICS}
        if text:   # new words bring their own marks, and never take one off
            marks = {k: marks[k] or v for k, v in self.marks(text, topic).items()}
        text, due = text or r["text"], due or r["due"]
        self.mem.update_reminder(r["id"], text, due, **marks)
        return self._reminder_saved(text, due, marks)

    def cancel_reminder(self, which: str) -> Result:
        """Cancel one reminder by its number in list_reminders or by its text."""
        hits = self._find_reminders(which)
        if isinstance(hits, Result):
            return hits
        if len(hits) > 1:
            return fail("More than one reminder matches: " + "; ".join(r["text"] for r in hits) + ". Which one?")
        r = hits[0]
        self.mem.finish_reminder(r["id"])
        when = f" ({fmt_due(r['due'])})" if r["due"] else ""
        return Result(f"Cancelled reminder: {r['text']}{when}.", REMIND, changed=True)

    def connected(self, intent: str) -> bool:
        """Whether the device a fast-lane command needs is connected."""
        kind = NEEDS.get(intent)
        return kind is None or bool(self.room.of(kind))

    async def calendar_events(self, start: str | None = None, days: int = 1, quiet: bool = False, past: bool = False) -> Result:
        """Claude's calendar tool: every event in a range, read live from Home Assistant. Ones that are over only with past."""
        now = dt.datetime.now().astimezone()
        if not self.room.calendar:
            return fail("No calendar is connected.")
        try:
            begin = dt.datetime.fromisoformat(start).astimezone() if start else dt.datetime.now().astimezone()
        except ValueError:
            return fail("Give the start day as YYYY-MM-DD.")
        days = max(1, min(31, int(days or 1)))
        try:
            events = await self.home.events(days, begin)
        except HomeError:
            return fail("I couldn't read the calendar just now.", CAL)
        shown, left = self._found(events, "", quiet, now, past)
        if not shown:
            return Result(f"Nothing{' to list here' if left else ''} in the calendar from {begin:%a %d %b} for {days} day{'s' if days > 1 else ''}.{left}", CAL)
        return Result("\n".join(fmt_cal(e, now) for e in shown) + left, CAL, card=self._cal_card(shown))

    def _cal_card(self, evs: list[dict]) -> dict:
        """Exactly the events this answer was given, for the screen, marked with what the room may see of each."""
        def item(e: dict) -> dict:
            seen = self.mem.events_for([e], **audience.ALOUD)
            return {"title": e["summary"], "day": e["start"], "all_day": bool(e.get("all_day")), "where": e.get("location") or "",
                    "private": not seen, "quiet": bool(seen and seen[0].get("kept"))}
        return {"kind": "calendar", "items": [item(e) for e in evs]}

    def _events(self, evs: list[dict], quiet: bool = False) -> list[dict]:
        return self.mem.events_for(evs, **(self.asked if quiet else self.offered))

    def _found(self, evs: list[dict], query: str, quiet: bool, now: dt.datetime, past: bool = False) -> tuple[list[dict], str]:
        """What a search of the calendar may show, and the line about what it doesn't. He's named what he's after, so quiet
        ones have their words. The line is the same whatever he searched for, or it would say whether a private one matched.
        Events that are over are left out unless past, and only ones he may see here are counted as such."""
        over = "" if past else self._events([e for e in evs if cal_past(e, now)])
        evs = evs if past else [e for e in evs if not cal_past(e, now)]
        over = f" ({len(over)} already over, left out: past true shows them.)" if over else ""
        shown = self._events(evs, quiet or bool(query.strip()))
        if not query.strip():
            return shown, self._left(evs, shown) + over
        return shown, over if self.offered["include_private"] or not self.mem.has_private_events() else \
            " (Entries he made in a private chat aren't searched here: he can ask in one, on his phone.)" + over

    def _on_wall(self, e: dict) -> str:
        """What the wall makes of an entry, if it isn't simply shown there."""
        seen = self.mem.events_for([e], **audience.ALOUD)
        return " It stays off the wall." if not seen else " The wall only shows that he's busy then." if seen[0].get("kept") else ""

    async def weather(self) -> Result:
        if not getattr(self.room, "weather_entity", ""):
            return fail("There's no weather in Home Assistant.")
        try:
            days = await self.home.forecast()
        except HomeError:
            return fail("I couldn't get the forecast just now.")
        lines = ([f"Now: {self.room.weather}."] if self.room.weather else []) + [   # not known yet, just after an outage
            f"{d['date']}: {d['condition']}, high {d['high']}, low {d['low']}" + (f", rain {d['rain_mm']} mm" if d.get("rain_mm") else "")
            for d in days]
        return Result("\n".join(lines), ["Weather"], card={"kind": "weather", "now": self.room.weather, "days": days})

    async def weather_hours(self, day: str | None = None) -> Result:
        """Hour by hour: the next 24 hours, or what's left of one day (YYYY-MM-DD)."""
        if not getattr(self.room, "weather_entity", ""):
            return fail("There's no weather in Home Assistant.")
        now = dt.datetime.now().astimezone()
        start, end = now, now + dt.timedelta(days=1)
        if day:
            try:
                date = dt.date.fromisoformat(day)
            except ValueError:
                return fail("Give the day as YYYY-MM-DD.")
            if date < now.date():
                return fail("That day is over: there's only a forecast from now on.")
            start = max(now, dt.datetime.combine(date, dt.time()).astimezone())
            end = dt.datetime.combine(date + dt.timedelta(days=1), dt.time()).astimezone()
        try:
            f = await self.home.forecast_hours()
        except HomeError:
            return fail("I couldn't get the hourly forecast just now.")
        if not f["type"]:
            return fail("The weather in Home Assistant has no hourly forecast, only the daily one (weather_forecast).")
        hours, u = hours_between(f["hours"], start, end), f["units"]
        if not hours:
            return fail("The hourly forecast doesn't cover that. weather_forecast has the next few days, a line a day.")
        def line(h: dict) -> str:
            parts = [h["condition"].replace("partlycloudy", "partly cloudy")] + [words.format(h[k]) for k, words in (
                ("temp", "{:g}" + u["temp"]), ("rain_chance", "{:g}% chance of rain"), ("rain", "rain {:g} " + u["rain"]),
                ("wind", "wind {:g} " + u["wind"]), ("gust", "gusts {:g} " + u["wind"])) if h[k] is not None]
            return f"{dt.datetime.fromisoformat(h['time']):%a %d %b %H:%M}: " + ", ".join(p for p in parts if p)
        lines = [line(h) for h in hours]
        if f["type"] == "twice_daily":
            lines.insert(0, "There's no hourly forecast here, so each line covers about 12 hours from its time:")
        lines += [f"Next {name}: {dt.datetime.fromisoformat(f[name]).astimezone():%a %d %b %H:%M}." for name in ("sunrise", "sunset") if f[name]]
        return Result("\n".join(lines), ["Weather"])

    def self_upgrades(self, mode: str | None = None) -> str | Result:
        """How freely Sterling may upgrade itself, George's choice: own (its own ideas too), asked (what he types), tap (nothing
        without his tap). Whichever it is, a change that goes near a safety rule still needs his tap: deploy/upgrader.py sees to it."""
        if mode is None:
            return self.mem.get("self_upgrades", "") or "own"
        if mode not in ALONE:
            return fail("Choose own, asked or tap.")
        self.mem.set("self_upgrades", mode)
        return Result(ALONE[mode], ["Claude Code"], changed=True)

    def _alone(self, by: str, text: str) -> bool:
        """May this one be built without his tap? by: "asked" (he typed it) or "own" (Sterling's idea). Nothing private: its title
        goes on GitHub."""
        if self.upgrades is None or by not in ("asked", "own") or self.private or quiet_topic(text) or self.mem.get("private_mode", "") == "1":
            return False
        mode, day = self.self_upgrades(), time.time() - 24 * 3600
        today = [j["by"] for j in self.upgrades.jobs() if j.get("by") in ("asked", "own") and j.get("created", 0) > day]
        return len(today) < ALONE_A_DAY and (mode == "own" and not today.count("own") if by == "own" else mode in ("own", "asked"))

    def request_change(self, title: str, details: str, anyway: bool = False, resent: str = "", by: str = "") -> Result:
        """One upgrade = one approval, or with by (see _alone) one build that starts now. Nothing else runs until George taps Approve.
        If a similar one is already open, done or turned down, it isn't proposed unless anyway; either way the reply says so.
        resent: the id of the rejected one this is, so it isn't called similar to itself."""
        title = title.strip().rstrip(".")[:120]
        details = details.strip()[:8000]   # what he's shown is what's built
        if not title or not details:
            return fail("I need a title and the full details of the change.")
        similar = self.similar_upgrades(title, details, resent)
        if similar and not anyway:
            return fail(f"Not proposed yet, because there's already a similar upgrade: {similar}. Tell George, and ask whether to "
                        "leave it at that, change the one that's there, bring back a rejected one (resend_upgrade), or propose "
                        "this as well (anyway true).")
        if self._alone(by, f"{title}\n{details}"):
            job = self.upgrades.queue(title, details, by=by)
            self._log_change({"title": title, "details": details}, job["id"])
            return Result(f"Started upgrade \"{title}\": Claude Code is building and testing it now, and it goes live by itself if it "
                          "passes, usually in 10 to 30 minutes. If it turns out to go near a safety rule, it comes to his inbox for his tap instead. "
                          "George is told how it went. It isn't there until then."
                          + (f" There's already a similar one: {similar}." if similar else ""), ["Claude Code"], changed=True)
        self._approval(f"Upgrade: {title}", details, {"kind": "upgrade", "title": title, "details": details})
        return Result(f"Upgrade \"{title}\" is in your inbox. Nothing happens until you approve it there."
                      + (f" There's already a similar one: {similar}." if similar else "")
                      + (" It stays off the wall, but once it's built, its title and what changed go into the code's history on "
                         "GitHub: tell him, if they say anything private." if self.private else ""),
                      ["Claude Code", "Phone"], changed=True)

    def known_upgrades(self, **may) -> list[dict]:
        """Every upgrade that shouldn't be proposed again unless George asks: waiting for approval, approved and not
        finished, done, rejected, or taken off the list by him. "is" says which. One that failed isn't here until he drops it.
        may: include_private and include_quiet."""
        every = [{**w, "is": f"(A{w['id']}) is waiting for approval"} for w in self.mem.waiting_upgrades(**may)]
        if self.upgrades is not None:
            every += [{**j, "is": WORDS[j["status"]]} for j in self.upgrades.jobs(**may) if j["status"] in (*ACTIVE, "done", "rejected")]
        return every + [{**d, "is": "was taken off the list by George"} for d in self._dropped()]

    def _dropped(self) -> list[dict]:
        return [{**d, "quiet": bool(quiet_topic(f"{d['title']}\n{d['details']}"))} for d in self.mem.turned_down("dropped")]

    def similar_upgrades(self, title: str, details: str = "", but: str = "") -> str:
        """The known upgrades that are probably the same as this one, in words. but: the id of one to leave out."""
        new = {"title": title, "details": details}
        hits = self._hush([x for x in self.known_upgrades(**self.asked) if same_upgrade(new, x) and not (but and x.get("id") == but)], "title")
        return "; ".join(f"\"{x['title']}\" {x['is']}" for x in hits)

    def _upgrades(self, quiet: bool = False) -> tuple[list[dict], str]:
        """All of them as this answer may have them, newest first, and the line about any that are left out."""
        jobs = self.upgrades.jobs(**self.asked)
        return self._hush(jobs, "title", "summary", "reason", quiet=quiet), self._left(self.upgrades.jobs(), jobs)

    def upgrade_status(self, quiet: bool = False) -> Result:
        """How the upgrades are going, then all of them, numbered as remove_upgrade and edit_upgrade take them. The ones
        waiting for his approval come first, with their details, so they can be reworded without losing any."""
        if self.upgrades is None:
            return Result("Upgrades aren't set up.")
        jobs, _ = self._upgrades(quiet)
        waiting = self._hush(self.mem.waiting_upgrades(**self.asked), "title", "details", quiet=quiet)
        left = self._left(self.mem.waiting_upgrades() + self.upgrades.jobs(), waiting + jobs)
        if left and not jobs and not waiting:
            return Result(f"None to list here.{left}")
        parts = ["Waiting for his approval:"] + [f"A{w['id']}. \"{w['title']}\"" + (f": {w['details']}" if w["details"] else "")
                                                 for w in waiting] if waiting else []
        if jobs or not waiting:
            parts.append(self.upgrades.status_text(jobs))
        if jobs:
            parts.append(f"All {'the others' if waiting else 'upgrades'}, newest first:\n{self.upgrades.numbered(jobs)}")
        if dropped := self._hush(self._dropped(), "title", quiet=quiet):
            parts.append("Taken off the list by George (don't suggest again): " + "; ".join(f"\"{d['title']}\"" for d in dropped))
        return Result("\n".join(parts) + left)

    def keep_rejected(self, item: dict) -> None:
        """An approval George rejected: if it was an upgrade, it stays in the upgrade list (resend_upgrade asks again)."""
        action = item["action"]
        if self.upgrades is not None and action.get("kind") in ("upgrade", "change"):
            self.upgrades.reject(action["title"], action.get("details", ""), item["ts"], item["id"], item["private"], item["quiet"])

    def resend_upgrade(self, which: str) -> Result:
        """Put a rejected upgrade back in George's inbox as it was proposed. Its record stays."""
        job, err = self._find_upgrade(which, "rejected")
        if job is None:
            return fail(err)
        if job["status"] != "rejected":
            return fail(f"Upgrade \"{job.get('title', '')}\" {WORDS[job['status']]}; only a rejected one can be sent again.")
        return self.request_change(job.get("title", ""), job.get("details", ""), anyway=True, resent=job["id"])   # he asked for this very one

    def _find_upgrade(self, which: str, status: str = "") -> tuple[dict | None, str]:
        """One upgrade entry by its number (newest first, as upgrade_status lists them) or its title.
        status: where a title matches several, the ones with this status come first."""
        which = str(which or "").strip().strip('"').rstrip(".")
        jobs = self._upgrades(quiet=True)[0] if self.upgrades is not None else []
        if not which:
            return None, "Which upgrade? Give its number or title."
        if which.isdigit():
            n = int(which)
            if not 1 <= n <= len(jobs):
                return None, f"There's no upgrade {n}." + ("" if jobs else " The upgrade list is empty.")
            return jobs[n - 1], ""
        hits = [j for j in jobs if j.get("title", "").lower() == which.lower()] or \
               [j for j in jobs if which.lower() in j.get("title", "").lower()] or \
               [j for j in jobs if name_score(which, j.get("title", "")) >= TITLE_CLOSE]
        hits = [j for j in hits if j["status"] == status] or hits
        if not hits:
            return None, f"There's no upgrade matching '{which}'."
        if len(hits) > 1:
            return None, "More than one upgrade matches: " + "; ".join(f"\"{j.get('title', '')}\" {j['status']}" for j in hits) + ". Which one?"
        return hits[0], ""

    def _find_waiting(self, which: str) -> tuple[dict | None, str]:
        """One upgrade still waiting for his approval, by its id (A5) or its title (plain numbers are for the upgrade list).
        Neither it nor an error: look in the list. Where one there has the same title, the waiting one comes first: the
        other has a number."""
        which = str(which or "").strip().strip('"').rstrip(".").lower().removeprefix("upgrade: ")
        if self.upgrades is None or not which or which.isdigit():
            return None, ""
        waiting = self.mem.waiting_upgrades(**self.asked)
        if m := re.fullmatch(r"a(\d+)", which):
            hit = next((w for w in waiting if w["id"] == int(m[1])), None)
            return hit, "" if hit else f"There's no upgrade {which.upper()} waiting for approval."
        listed = [j.get("title", "") for j in self._upgrades(quiet=True)[0]]
        hits, others = [w for w in waiting if w["title"].lower() == which], []
        if not hits and which not in [t.lower() for t in listed]:
            like = lambda t: which in t.lower()
            if not any(like(t) for t in listed + [w["title"] for w in waiting]):
                like = lambda t: name_score(which, t) >= TITLE_CLOSE
            hits = [w for w in waiting if like(w["title"])]
            same = [w["title"].lower() for w in hits]
            others = [t for t in listed if like(t) and t.lower() not in same]
        if not hits:
            return None, ""
        if len(hits) + len(others) > 1:
            return None, "More than one upgrade matches: " + "; ".join(
                [f"\"{w['title']}\" waiting for approval (A{w['id']})" for w in hits] + [f"\"{t}\" in the upgrade list" for t in others]) + ". Which one?"
        return hits[0], ""

    def remove_upgrade(self, which: str, confirm: bool = False) -> Result:
        """Withdraw one still waiting for his approval, or delete one entry from the upgrade list. One still in progress, or
        the record of a rejected one, needs George's clear yes first."""
        item, err = self._find_waiting(which)
        if err:
            return fail(err)
        if item is not None:
            if not self.mem.withdraw_approval(item["id"]):
                return fail(f"Upgrade \"{item['title']}\" isn't waiting for approval any more, so I haven't withdrawn it.")
            return Result(f"Withdrew upgrade \"{item['title']}\" from the inbox. It was still waiting for approval, so it was never "
                          "built and now can't be.", ["Claude Code", "Phone"], changed=True)
        job, err = self._find_upgrade(which)
        if job is None:
            return fail(err)
        title = job.get("title", "")
        if job["status"] in (*ACTIVE, "rejected") and not confirm:
            return fail(f"Upgrade \"{title}\" {WORDS[job['status']]}, so I haven't removed it. "
                        "Ask George to confirm he wants it removed, then try again with confirm.")
        self.upgrades.delete(job["id"])
        if job["status"] not in ACTIVE and not job.get("private"):   # one cancelled part way may be proposed again
            self.mem.drop_upgrade(title, job.get("details", ""))
        note = " If Claude Code had already started on it, that run may still finish." if job["status"] in ACTIVE else ""
        return Result(f"Removed upgrade \"{title}\" ({job['status']}) from the list.{note}", ["Claude Code"], changed=True)

    def edit_upgrade(self, which: str, title: str | None = None, details: str | None = None) -> Result:
        """Reword one still waiting for his approval, or change a finished entry's title and/or details. Active ones are
        left alone: their details are what gets built."""
        item, err = self._find_waiting(which)
        if err:
            return fail(err)
        if item is not None:
            return self._reword(item, title, details)
        job, err = self._find_upgrade(which)
        if job is None:
            return fail(err)
        old = job.get("title", "")
        if job["status"] in ACTIVE:
            return fail(f"Upgrade \"{old}\" {WORDS[job['status']]}, so I can't edit it: changing it would change what gets "
                        "built without your approval. Remove it and propose it again instead.")
        if job["status"] == "rejected":
            return fail(f"Upgrade \"{old}\" was rejected, and that record stays as it was proposed. Propose the new version instead.")
        title = (title or "").strip().rstrip(".")[:120]
        details = (details or "").strip()
        if not title and not details:
            return fail("Tell me the new title or details.")
        changes = []
        if title and title != old:
            job["title"] = title
            changes.append(f"title from \"{old}\" to \"{title}\"")
        if details and details != job.get("details", ""):
            job["details"] = details[:8000]
            changes.append("details")
        if not changes:
            return Result(f"Upgrade \"{old}\" already says that; nothing changed.", ["Claude Code"])
        self.upgrades.save(job)
        return Result(f"Edited upgrade \"{old}\": changed the {' and '.join(changes)}.", ["Claude Code"], changed=True)

    def _reword(self, item: dict, title: str | None, details: str | None) -> Result:
        """Swap one waiting for approval for a new version. It's a new approval, so a tap meant for the old words can't
        approve the new ones. It keeps the old one's marks."""
        old = item["title"]
        title = (title or "").strip().rstrip(".")[:120]
        details = (details or "").strip()[:8000]
        if not title and not details:
            return fail("Tell me the new title or details.")
        title, details = title or old, details or item["details"]
        if (title, details) == (old, item["details"]):
            return Result(f"Upgrade \"{old}\" already says that; nothing changed.", ["Claude Code"])
        if not self.mem.withdraw_approval(item["id"]):
            return fail(f"Upgrade \"{old}\" isn't waiting for approval any more, so I haven't changed it.")
        marks = {k: v or bool(item[k]) for k, v in self.marks(f"{title}\n{details}").items()}
        aid = self.mem.add_approval(f"Upgrade: {title}", details, {"kind": "upgrade", "title": title, "details": details}, **marks)
        return Result(f"Reworded upgrade \"{old}\"" + (f", now \"{title}\"" if title != old else "") + f" (A{aid}). The new version "
                      "has replaced it in the inbox and still needs approving.", ["Claude Code", "Phone"], changed=True)

    def _log_change(self, action: dict, job_id: str) -> None:
        """data/change-requests.md is kept as a plain log of approved upgrades."""
        path = self.s.data_dir / "change-requests.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        with path.open("a", encoding="utf-8") as f:
            if new:
                f.write("# Change requests\n\nLog of the upgrades that were built. "
                        "Each one runs as a job in data/upgrades/.\n\n")
            f.write(f"- {dt.date.today():%Y-%m-%d} [{job_id}] {action['title']}: {action.get('details', '')[:300]}\n")

    # ---------- Gmail ----------
    def _gmail_down(self) -> Result | None:
        if self.gmail is None or not self.gmail.configured:
            return fail("Gmail isn't set up on this box.")
        if not self.gmail.connected:
            return fail(f"Gmail needs connecting again: open http://localhost:8000{CONNECT_PATH} in a browser on the box "
                        "(Google ends the sign-in every 7 days while the app is in Testing).")
        return None

    async def _gmail(self, work, ok_text) -> Result:
        if (err := self._gmail_down()) is not None:
            return err
        try:
            out = await work()
        except NeedsSignIn:
            return self._gmail_down() or fail("Gmail needs connecting again.")
        except GmailError as e:
            return fail(str(e))
        return ok_text(out)

    async def email_search(self, query: str, limit: int = 10) -> Result:
        return await self._gmail(lambda: self.gmail.search(query, limit),
                                 lambda items: Result(UNTRUSTED + "\n" + gmail_fmt_list(items), ["Gmail"]))

    async def email_read(self, msg_id: str) -> Result:
        return await self._gmail(lambda: self.gmail.read(str(msg_id)), lambda m: Result(UNTRUSTED + "\n" + gmail_fmt_email(m), ["Gmail"]))

    async def email_tidy(self, ids, action: str) -> Result:
        """Mark read or unread, archive, move to the inbox, star or unstar. Never deletes or sends."""
        ids = list(dict.fromkeys(str(i).strip() for i in (ids if isinstance(ids, list) else [ids]) if str(i or "").strip()))
        if action not in TIDY:
            return fail(f"Nothing was changed: the action has to be one of {', '.join(TIDY)}.")
        if not ids:
            return fail("Nothing was changed: which emails? Give their ids from email_search.")
        if len(ids) > TIDY_MAX:
            return fail(f"Nothing was changed: that's {len(ids)} emails, and I can do {TIDY_MAX} at a time.")

        def show(items: list[dict]) -> Result:
            state, changed, bad = TIDY[action][2], sum(m["changed"] for m in items), sum(not m["ok"] for m in items)
            same = len(items) - changed - bad
            # The record of the turn is counts only: senders and subjects are words from outside.
            acts = [{"r": f"Emails now {state}: {changed}." + (f" Already {state}: {same}." if same else ""), "ok": True}] if changed or same else []
            acts += [{"r": f"Emails that couldn't be changed ({action}): {bad}.", "ok": False, "tool": "email_tidy"}] if bad else []
            return Result(UNTRUSTED + "\nRead back from Gmail:\n" + gmail_fmt_tidy(items, action), ["Gmail"], changed=changed > 0,
                          ok=bad < len(items), actions=acts)
        return await self._gmail(lambda: self.gmail.tidy(ids, action), show)

    async def email_draft(self, to: str, subject: str, body: str, reply_to: str | None = None) -> Result:
        return await self._gmail(lambda: self.gmail.draft(to, subject, body, reply_to or None),
                                 lambda to_: Result(f"Draft saved in Gmail Drafts, to {to_}: \"{subject or 'reply'}\". Nothing was sent.",
                                                    ["Gmail"], changed=True))

    async def email_send(self, to: str, subject: str, body: str, reply_to: str | None = None) -> Result:
        """Never sends: it asks George. The email goes out only when he approves it (run_approved)."""
        if (err := self._gmail_down()) is not None:
            return err
        if not reply_to and not valid_addresses(to):
            return fail(f"\"{to}\" isn't an email address I can send to.")
        what, careful = f"reply to message {reply_to}" if reply_to else "new email", ""
        if reply_to and not to:   # he approves the address it really goes to, so it's looked up now and kept
            read: list[dict] = []
            r = await self._gmail(lambda: self.gmail.read(reply_to), lambda m: read.append(m) or Result("Read.", ["Gmail"]))
            if not r.ok:
                return r
            to, sender = reply_line(read[0]), parseaddr(read[0]["from"])[1]
            if not valid_addresses(to):
                return fail(f"\"{to}\" isn't an email address I can send to.")
            if [a.lower() for a in valid_addresses(to)] != [sender.lower()]:
                careful = f"\nCareful: that isn't the address it came from ({sender or 'unknown'}). The email asked for replies to go there."
        # All of it, however long: what he's shown is what's sent.
        detail = f"To: {to}{careful}\nSubject: {subject or '(Re: the original)'}\n({what})\n\n{body}"
        where = self._approval(f"Send email to {', '.join(valid_addresses(to))}: {subject or 'reply'}"[:120], detail,
                               {"kind": "email", "to": to, "subject": subject, "body": body, "reply_to": reply_to or None})
        return Result(f"Waiting for George's OK: the email is in his approvals ({where}). It hasn't been sent.",
                      ["Gmail", "Approvals"], changed=True)

    # ---------- Google Calendar (through the same Google sign-in) ----------
    @staticmethod
    def _cal_time(value: str, all_day: bool) -> dict:
        """'2026-12-14T19:00' or '2026-12-14' (London time) as a Google Calendar start or end."""
        v = (value or "").strip()
        if all_day:
            return {"date": dt.date.fromisoformat(v[:10]).isoformat()}
        t = dt.datetime.fromisoformat(v)
        if t.tzinfo is not None:
            return {"dateTime": t.isoformat()}
        return {"dateTime": t.replace(second=0, microsecond=0).isoformat(), "timeZone": GOOGLE_TZ}

    @staticmethod
    def _plus(value: str, all_day: bool, delta: dt.timedelta) -> str:
        if all_day:
            return (dt.date.fromisoformat(value[:10]) + (delta if delta.days else dt.timedelta(days=1))).isoformat()
        return (dt.datetime.fromisoformat(value) + delta).isoformat()

    def _cal_done(self, text: str) -> Result:
        self.on_calendar()
        return Result(text, ["Google Calendar"], changed=True)

    def _google_cal(self) -> bool:
        return self.gmail is not None and self.gmail.connected

    async def _ha_find(self, query: str, t0: dt.datetime, t1: dt.datetime, now: dt.datetime, quiet: bool = False, past: bool = False) -> Result:
        try:
            evs = await self.home.events((t1 - t0).total_seconds() / 86400, t0)
        except HomeError as e:
            return fail(f"I couldn't read the calendar ({e}).")
        words = [w for w in query.lower().split() if w]
        evs, left = self._found([e for e in evs if all(w in (e["summary"] + " " + e.get("location", "")).lower() for w in words)],
                                query, quiet, now, past)
        if not evs:
            return Result("No events found." + left, [HA])
        lines = [f"- [{e.get('uid', '')}{'::' + e['recurrence_id'] if e.get('recurrence_id') else ''}] {fmt_cal(e, now)}"
                 + (" (repeating)" if e.get("recurrence_id") else "") for e in evs]
        return Result("His calendar (event ids in brackets, for deleting):\n" + "\n".join(lines) + left, [HA], card=self._cal_card(evs))

    async def _calendar(self, name: str | None) -> dict:
        """One of his Google calendars by name (or id): {"id", "name", "writable"}. His main one when no name."""
        n = (name or "").strip().lower()
        if n in ("", "primary", "main", "default", "my calendar", "his calendar", "george"):
            return {"id": "primary", "name": "", "writable": True}
        try:
            cals = await self.gmail.calendars()
        except NoCalendarList:
            raise GmailError("I can only reach his main calendar until Google is connected again (to allow his list of "
                             f"calendars): http://localhost:8000{CONNECT_PATH} on the box.")
        found = [c for c in cals if n in (c["id"].lower(), c["name"].lower())] or [c for c in cals if n in c["name"].lower()]
        if len(found) != 1:
            names = ", ".join(f"\"{c['name']}\"" for c in cals)
            raise GmailError(f"{'More than one' if found else 'None'} of his calendars match \"{name}\". He has: {names}.")
        return {**found[0], "name": "" if found[0]["id"] == "primary" else found[0]["name"]}

    @staticmethod
    def _cal_extras(repeat=None, reminders=None, colour=None, attendees=None) -> dict:
        """The Google event fields for a repeat rule, reminders (minutes before), a colour and guests. BadInput if unusable."""
        body: dict = {}
        if repeat is not None:
            if repeat in ("", "none", "never") or (isinstance(repeat, dict) and str(repeat.get("every", "")).lower() in ("never", "none")):
                body["recurrence"] = []
            elif isinstance(repeat, dict):
                try:
                    body["recurrence"] = [rrule(repeat)]
                except (TypeError, ValueError) as e:
                    raise e if isinstance(e, BadInput) else BadInput("I couldn't read that repeat.")
            else:
                raise BadInput("I couldn't read that repeat.")
        if reminders is not None:
            try:
                mins = sorted({int(m) for m in reminders})
            except (TypeError, ValueError):
                raise BadInput("Reminders are minutes before the event, e.g. [10, 60].")
            if len(mins) > 5 or any(m < 0 or m > 40320 for m in mins):
                raise BadInput("Google allows up to five reminders, each up to four weeks before.")
            body["reminders"] = {"useDefault": False, "overrides": [{"method": "popup", "minutes": m} for m in mins]}
        if colour:
            c = str(colour).strip().lower()
            if c in ("default", "none", "calendar"):
                body["colorId"] = None
            elif c in COLOURS or c in COLOUR_NAMES:
                body["colorId"] = COLOURS.get(c, c)
            else:
                raise BadInput(f"Google Calendar has no colour \"{colour}\". It has: {', '.join(COLOUR_NAMES.values())}.")
        if attendees is not None:
            emails = []
            for a in attendees if isinstance(attendees, list) else [attendees]:
                if not (ok := valid_addresses(str(a))):
                    raise BadInput(f"\"{a}\" isn't an email address.")
                emails += ok
            body["attendees"] = [{"email": a} for a in dict.fromkeys(emails)]
        return body

    def _cal_end(self, start: str, end: str | None, all_day: bool) -> str:
        """The end Google wants. An all-day end from Claude is the last day, and Google's is the day after it."""
        if not end:
            return self._plus(start, all_day, dt.timedelta(hours=1))
        return self._plus(end, True, dt.timedelta(days=1)) if all_day else end

    async def _google_find(self, t0: dt.datetime, t1: dt.datetime, query: str = "", calendar: str | None = None,
                           limit: int = 50) -> tuple[list[dict], str]:
        """Events between two times in one of his Google calendars, or all of them, and a note if some couldn't be searched."""
        note = ""
        if calendar:
            cals = [await self._calendar(calendar)]
        else:  # every calendar he has
            try:
                cals = [{**c, "name": "" if c["id"] == "primary" else c["name"]} for c in await self.gmail.calendars()]
            except NoCalendarList:
                cals, note = None, ("\n(Only his main calendar: Google needs connecting again to search the others, "
                                    f"http://localhost:8000{CONNECT_PATH} on the box.)")
        return await self.gmail.events(t0.isoformat(), t1.isoformat(), query, limit, cals), note

    async def _clashes(self, body: dict, now: dt.datetime, mine: str = "", repeats: bool = False) -> str:
        """The 'clashes' list for an event about to be saved: what overlaps its new start and end in any of his calendars.
        mine: the id of the event being changed, which can't clash with itself. Never stops the save."""
        new = {"all_day": "date" in body["start"], **{k: body[k].get("dateTime") or body[k]["date"] for k in ("start", "end")}}
        try:
            first, last = (t.date() for t in cal_span(new))
            t0, t1 = (dt.datetime.combine(d, dt.time()).astimezone() for d in (first, last + dt.timedelta(days=1)))   # whole days
            if self._google_cal():
                evs, note = await self._google_find(t0, t1, limit=100)
            else:
                evs, note = await self.home.events((t1 - t0).total_seconds() / 86400, t0), ""
        except (GmailError, HomeError, ValueError) as e:
            log.warning("couldn't check for clashes: %s", e)
            return "\nclashes: not checked, the calendar couldn't be read."
        evs = [e for e in evs if cal_overlap(e, new) and not (mine and mine in (e.get("id"), e.get("series")))]
        shown, left = self._found(evs, "", False, now, past=True)
        lines = [f"\n- {fmt_cal(e, now)}, in his " + (f"\"{e['calendar_name']}\"" if e.get("calendar_name") else "main") + " calendar" for e in shown]
        only = " (Only its first date was checked, not the repeats.)" if repeats else ""
        return "\nclashes:" + ("".join(lines) or " none") + left + only + note

    async def cal_find(self, query: str = "", start: str | None = None, days: int = 7, calendar: str | None = None,
                       quiet: bool = False, past: bool = False) -> Result:
        now = dt.datetime.now().astimezone()
        try:
            t0 = dt.datetime.fromisoformat(start).astimezone() if start and "T" in start else \
                (dt.datetime.combine(dt.date.fromisoformat(start[:10]), dt.time()).astimezone() if start else now)
        except ValueError:
            return fail("I couldn't read that date. Use YYYY-MM-DD.")
        t1 = t0 + dt.timedelta(days=max(1, min(366, int(days or 7))))
        if not self._google_cal():
            return await self._ha_find(query, t0, t1, now, quiet, past)

        def show(found):
            evs, left = self._found(found[0], query, quiet, now, past)
            note = left + found[1]
            if not evs:
                return Result("No events found." + note, ["Google Calendar"])
            lines = [f"- [{e['id']}] {fmt_cal(e, now)}" + (f" @ {e['location']}" if e['location'] else "") + (" (repeating)" if e['repeating'] else "")
                     + (f" in \"{e['calendar_name']}\"" if e['calendar_name'] else "") for e in evs]
            return Result("His calendar (event ids in brackets, for changes):\n" + "\n".join(lines) + note, ["Google Calendar"], card=self._cal_card(evs))
        return await self._gmail(lambda: self._google_find(t0, t1, query, calendar), show)

    async def cal_add(self, title: str, start: str, end: str | None = None, all_day: bool = False,
                      location: str = "", notes: str = "", repeat: dict | None = None, reminders: list | None = None,
                      colour: str | None = None, attendees: list | None = None, calendar: str | None = None) -> Result:
        if not title or not start:
            return fail("An event needs a title and a start.")
        all_day = bool(all_day) or "T" not in start.strip()
        try:
            extras = self._cal_extras(repeat, reminders, colour, attendees)
            body = {"summary": title, "start": self._cal_time(start, all_day),
                    "end": self._cal_time(self._cal_end(start, end, all_day), all_day)}
        except BadInput as e:
            return fail(str(e))
        except ValueError:
            return fail("I couldn't read that time. Use YYYY-MM-DDTHH:MM, or YYYY-MM-DD for all day.")
        if self.private:   # before it's there, so no screen can show it first
            self.mem.mark_event_private(title)
        now = dt.datetime.now().astimezone()
        if not self._google_cal():
            if any(extras.values()) or calendar:
                return fail("Repeats, reminders, colours, guests and other calendars need George's Google account connected: "
                            f"http://localhost:8000{CONNECT_PATH} on the box.")
            clashes = await self._clashes(body, now)
            try:
                await self.home.add_event(title, body["start"], body["end"], location, notes)
            except HomeError as e:
                return fail(f"I couldn't add it ({e}).")
            ev = {"summary": title, "start": body["start"].get("dateTime") or body["start"]["date"],
                  "end": body["end"].get("dateTime") or body["end"]["date"], "all_day": all_day}
            return self._cal_done(f"Added to his calendar: {fmt_cal(ev)}.{self._on_wall({**ev, 'location': location})}{clashes}")
        if location:
            body["location"] = location
        if notes:
            body["description"] = notes
        body.update({k: v for k, v in extras.items() if v})  # no empty repeat or "default" colour on a new event

        async def work():
            cal = await self._calendar(calendar)
            if not cal.get("writable", True):
                raise GmailError(f"His \"{cal['name']}\" calendar is read-only.")
            clashes = await self._clashes(body, now, repeats=bool(body.get("recurrence")))
            return {**await self.gmail.add_event(body, cal["id"]), "calendar_name": cal["name"]}, clashes

        def done(pair):
            e, clashes = pair
            return self._cal_done(f"Added to his calendar: {fmt_cal_full(e)}.{self._on_wall(e)}{clashes}")
        return await self._gmail(work, done)

    async def cal_change(self, event_id: str, title: str | None = None, start: str | None = None, end: str | None = None,
                         all_day: bool | None = None, location: str | None = None, notes: str | None = None,
                         repeat: dict | str | None = None, reminders: list | None = None, colour: str | None = None,
                         attendees: list | None = None, calendar: str | None = None, scope: str = "this",
                         said: tuple | None = None) -> Result:
        """Change an event. scope "this" changes one occurrence of a repeating event, "all" the whole series; a new repeat
        rule or another calendar always applies to the whole series (that's where Google keeps them).
        said: George's words, for date_agreed. With them, the event only goes to other days once he has settled on those."""
        if not self._google_cal():
            return fail("I can't change an event until Google is connected (Home Assistant's calendar link can only add and "
                        f"delete): http://localhost:8000{CONNECT_PATH} on the box.")
        try:
            extras = self._cal_extras(repeat, reminders, colour, attendees)
        except BadInput as e:
            return fail(str(e))
        now = dt.datetime.now().astimezone()

        async def work():
            old = await self.gmail.get_event(event_id)
            if old["series"] and (scope == "all" or "recurrence" in extras or calendar):
                old = await self.gmail.get_event(old["series"])
            series = bool(old["recurrence"])
            body: dict = dict(extras)
            if title:
                body["summary"] = title
            if location is not None:
                body["location"] = location
            if notes is not None:
                body["description"] = notes
            whole = old["all_day"] if all_day is None else all_day
            if start or end or all_day is not None:
                s = start or old["start"]
                if series:  # the series keeps its first day: a new start or end only moves the time of day
                    s = old["start"][:10] + ("" if whole else s[10:16])
                if end and series:
                    e = s[:10] + end[10:16] if not whole else self._plus(s, True, dt.timedelta(
                        days=(dt.date.fromisoformat(end[:10]) - dt.date.fromisoformat((start or end)[:10])).days + 1))
                elif end:
                    e = self._cal_end(s, end, whole)
                else:  # keep the event's length when only the start moves
                    try:
                        length = (dt.datetime.fromisoformat(old["end"]) - dt.datetime.fromisoformat(old["start"])) if not old["all_day"] \
                            else dt.timedelta(days=(dt.date.fromisoformat(old["end"][:10]) - dt.date.fromisoformat(old["start"][:10])).days)
                    except ValueError:
                        length = dt.timedelta(hours=1)
                    if whole != old["all_day"]:
                        length = dt.timedelta(days=1) if whole else dt.timedelta(hours=1)
                    e = self._plus(s, whole, length)
                body["start"], body["end"] = self._cal_time(s, whole), self._cal_time(e, whole)
                if said is not None and not series:
                    want = {**old, "all_day": whole, **{k: body[k].get("dateTime") or body[k]["date"] for k in ("start", "end")}}
                    if cal_days(want) != cal_days(old) and not date_agreed(cal_days(want), *said):
                        raise GmailError(f"Nothing has been changed: George hasn't given an exact date. It's still {fmt_cal(old, now)}. "
                                         f"You asked for {fmt_cal(want, now)}. Ask him to confirm the new weekday and date in full (first "
                                         "and last day if it's several), and change it only once he has.")
            if self.private and (title or location is not None or notes is not None):   # new words from a private chat
                self.mem.mark_event_private(title or old["summary"])
            dest = await self._calendar(calendar) if calendar else None
            if dest and not dest.get("writable", True):
                raise GmailError(f"His \"{dest['name']}\" calendar is read-only.")
            if dest and dest["id"] == old["calendar"]:
                dest = None
            if not body and not dest:
                raise GmailError("Nothing to change.")
            clashes = await self._clashes(body, now, old["id"], series or bool(body.get("recurrence"))) if "start" in body else ""
            new = await self.gmail.change_event(old["id"], body) if body else old
            if dest:
                new = {**await self.gmail.move_event(old["id"], dest["id"]), "calendar_name": dest["name"] or "main"}
            return old, new, clashes

        def done(found):
            old, new, clashes = found
            what = ("the whole repeating series " if old["recurrence"] else
                    "just this occurrence of " if old["series"] else "")
            return self._cal_done(f"Changed {what}\"{old['summary']}\": now {fmt_cal_full(new, now)}.{self._on_wall(new)}{clashes}")
        try:
            return await self._gmail(work, done)
        except ValueError:
            return fail("I couldn't read that time. Use YYYY-MM-DDTHH:MM, or YYYY-MM-DD for all day.")

    async def cal_delete(self, event_id: str, scope: str = "this") -> Result:
        if not self._google_cal():
            uid, _, rid = (event_id or "").partition("::")
            try:
                start = dt.datetime.now().astimezone() - dt.timedelta(days=1)
                ev = next((e for e in await self.home.events(400, start) if e.get("uid") == uid
                           and (e.get("recurrence_id") or "") == rid), None)
                await self.home.delete_event(uid, rid)
            except HomeError as e:
                return fail(f"I couldn't delete it ({e}).")
            return self._cal_done(f"Deleted from his calendar: {fmt_cal(ev) if ev else 'that event'}.")
        async def work():
            ev = await self.gmail.get_event(event_id)
            if scope == "all" and ev["series"]:
                ev = await self.gmail.get_event(ev["series"])
            elif ev["recurrence"] and scope != "all":  # a series id would take every occurrence with it
                raise GmailError("That id is a whole repeating series. Delete one occurrence by its id from calendar_find, "
                                 "or the whole series only if George clearly asked for that (scope all).")
            await self.gmail.delete_event(ev["id"])
            return ev

        def done(ev):
            if ev["recurrence"]:
                return self._cal_done(f"Deleted the whole repeating series from his calendar: {fmt_cal_full(ev)}.")
            if ev["series"]:
                return self._cal_done(f"Deleted just this occurrence from his calendar: {fmt_cal(ev)}. The rest of the series stays.")
            return self._cal_done(f"Deleted from his calendar: {fmt_cal(ev)}.")
        return await self._gmail(work, done)

    # ---------- Sterling's own systems ----------
    def deep(self) -> bool:
        """Deep Think: chat answers come from the bigger model until it's switched off."""
        return self.mem.get("deep_think", "") == "1"

    def set_deep(self, on: bool) -> Result:
        self.mem.set("deep_think", "1" if on else "0")
        return Result("Deep Think is on: answers come from Claude Opus, which costs about twice as much." if on
                      else "Deep Think is off.", ["Claude"], changed=True)

    async def screen_control(self, night: str | None = None, deep_think: bool | None = None, reload: bool = False) -> Result:
        """The wall's own buttons: night mode, Deep Think, and reloading a stuck screen."""
        said = []
        if night in ("on", "off", "auto"):
            said.append({"on": "Night mode is on.", "off": "Night mode is off.", "auto": "Night mode follows the clock."}[night])
        if night in ("on", "off", "auto") or reload:
            if self.screen is None:
                return fail("I can't reach the wall screen.")
            await self.screen(night=night, reload=reload)
        if isinstance(deep_think, bool):
            said.append(self.set_deep(deep_think).reply)
        if reload:
            said.append("Told the wall screen to reload.")
        return Result(" ".join(said), ["Claude"], changed=True) if said else fail("Nothing to change.")

    async def system_status(self) -> Result:
        r = await self.host.ask("status")
        if not r.get("ok"):
            return fail(f"I couldn't check: {r.get('error', 'no reason given')}.")
        m = r["machine"]
        return Result("\n".join(
            ["Services:"] + [f"- {k}: {v}" + (f" (restarted {r['restarts'][k]} times since it was set up)" if r.get("restarts", {}).get(k) else "")
                             for k, v in r["services"].items()]
            + [f"Mini PC: {m['disk_free_gb']} GB disk free, {m['memory_free_gb']} GB memory free, load {m['load']}, up {m['up_hours']} hours.",
               f"Claude this month: {self.mem.tokens_this_month():,} of {self.s.monthly_token_cap:,} tokens, about ${self.mem.usd_this_month():.2f}.",
               f"Deep Think: {'on' if self.deep() else 'off'}. Browser window: {'open' if r.get('browser') else 'closed'}.",
               *filter(None, [self.ideas_status()]),
               "Settings (an empty one uses its default):"]
            + [f"- {k} = {v['value'] or '(default)'}: {v['what']}; {v['allowed']}" + ("; needs George's approval" if k in NEEDS_APPROVAL else "")
               for k, v in r["settings"].items()]))

    async def open_app(self, name: str = "", also_called: str = "") -> Result:
        """Open an app on the mini PC, save his own name for one, or (with nothing) list them. The helper only opens what's in its menu."""
        r = await self.host.ask("apps")
        if not r.get("ok"):
            return fail(f"I couldn't look at the mini PC's apps: {r.get('error', 'no reason given')}.")
        found, names = r["apps"], app_names.nicknames(self.mem)
        if not str(name).strip():
            own = [f"{n} = {a['name']}" for n, i in names.items() for a in found if a["id"] == i]
            return Result("Apps on the mini PC: " + ", ".join(sorted(a["name"] for a in found)) + "." + (f" His own names: {', '.join(own)}." if own else ""))
        app, near = app_names.match(name, found, names)
        if app is None:
            return fail(f"Nothing was opened. No app on the mini PC is clearly \"{name}\". "
                        + (f"It could be: {', '.join(a['name'] for a in near)}. Ask which he means." if near else "It doesn't look installed: say so, and don't offer to install it yourself."))
        if str(also_called).strip():
            if not app_names.add_nickname(self.mem, also_called, app["id"]):
                return fail("I couldn't save that name.")
            return Result(f"Saved: \"{str(also_called).strip()[:40]}\" now means {app['name']}. Nothing was opened.", ["Memory"], changed=True)
        return self._from_host(await self.host.ask("open_app", id=app["id"]))

    async def system_restart(self, service: str) -> Result:
        service = str(service).strip().lower()
        if service not in SERVICES:
            return fail(f"I can only restart: {', '.join(SERVICES)}.")
        return self._from_host(await self.host.ask("restart", service=service))

    async def system_setting(self, key: str, value: str) -> Result:
        key, value = str(key).strip().upper(), str(value).strip()
        if key not in SETTINGS:
            return fail(f"I can only change: {', '.join(SETTINGS)}.")
        if key in NEEDS_APPROVAL:
            if not re.fullmatch(r"\d+(\.\d+)?", value):
                return fail("That needs to be a number.")
            self._approval(f"Change {key} to {value}", "A safety limit, so it only changes if you approve it. Sterling restarts to use it.",
                           {"kind": "setting", "key": key, "value": value})
            return Result(f"Changing {key} to {value} is waiting for George's approval. Nothing has changed yet.", ["Phone"], changed=True)
        return self._from_host(await self.host.ask("set", key=key, value=value))

    @staticmethod
    def _from_host(r: dict) -> Result:
        return Result(r["text"], ["Claude"], changed=True) if r.get("ok") else fail(f"Not done: {r.get('error', 'no reason given')}.")

    # ---------- the browser ----------
    async def browse(self, what: str, **a) -> Result:
        """One browser action. A click that could submit, buy or delete becomes an approval instead (see browser.py)."""
        try:
            if what == "open":
                note = "\n(This chat is private, but the browser window is open on the mini PC's screen, in his room: tell him.)"
                return Result(await self.browser.open(a["url"]) + (note if self.private else ""), ["Browser"])
            if what == "fill":
                return Result(await self.browser.fill(a["ref"], a["label"], a["text"]), ["Browser"])
            if what == "click":
                text, ask = await self.browser.click(a["ref"], a["label"], enter=bool(a.get("enter")))
                if ask is None:
                    return Result(text, ["Browser"])
                button = f"Press Enter in \"{ask['label']}\"" if ask["enter"] else f"Click \"{ask['label'] or 'a button with no name'}\""
                where = self._approval(f"{button} on {ask['site']}", f"{ask['page']}\n{ask['url'][:300]}" + (f"\n\n{ask['fields']}" if ask["fields"] else ""),
                                       {"kind": "browser", "click": {k: v for k, v in ask.items() if k != "fields"}})
                return Result(f"Not clicked yet: {button} is waiting for George's tap in his approvals ({where}). "
                              f"Don't touch the page until then, or it has to be asked again. What's filled in:\n{ask['fields'] or '(nothing)'}",
                              ["Browser", "Phone"], changed=True)
            return Result(await {"back": self.browser.back, "look": self.browser.look, "close": self.browser.close}[what](), ["Browser"])
        except BrowserError as e:
            return fail(str(e))

    # ---------- big jobs for Claude Code (jobs.py) ----------
    def claude_job(self, title: str, task: str, folders: list | None = None, commands: bool = False, web: bool = True,
                   follows: str = "", typed: bool = True, outside: bool = False) -> Result:
        """Hand Claude Code a job. With nothing but the web and its own folder it starts now; anything more waits for his tap.
        typed: by George himself, on a screen. outside: this answer has read an email or a web page, whose words could be behind
        the request, so it waits for his tap too."""
        if self.jobs is None or not self.jobs.available:
            return fail("Handing jobs to Claude Code isn't set up on this box.")
        title, task = " ".join(title.split()).rstrip(".")[:80], task.strip()
        if not title or not task:
            return fail("I need a title and the full details of the job.")
        if len(task) > jobs_.TASK_MAX:   # he has to be able to read what he's approving
            return fail(f"That's too long: keep the details under {jobs_.TASK_MAX} characters.")
        if commands and not typed:
            return fail("Refused: a job that runs commands on the mini PC can only be asked for in George's own typed chat.")
        folders = list(dict.fromkeys(str(f).strip().rstrip("/") for f in folders or [] if str(f).strip()))
        for f in folders:
            if why := jobs_.folder_problem(f):
                return fail(f"A job can't have {f}: {why}.")
        if len(folders) > jobs_.FOLDERS_MAX:
            return fail(f"That's too many folders: {jobs_.FOLDERS_MAX} at most.")
        before = None
        if follows:
            before, err = self._find_job(follows)
            if before is None:
                return fail(err)
        if sum(j["status"] in jobs_.ACTIVE for j in self.jobs.jobs()) >= jobs_.OPEN_MAX:
            return fail(f"There are already {jobs_.OPEN_MAX} jobs on the go. One has to finish or be stopped first.")
        own = not folders and not commands
        access = {"folders": folders, "commands": commands, "web": web or own}
        marks = self.marks(f"{title}\n{task}")
        for mark in marks:   # carrying on with a private one is private too
            marks[mark] = marks[mark] or bool(before and before.get(mark))
        if own and not outside:
            self.jobs.queue(title, task, access, before["id"] if before else "", **marks)
            return Result(f"Claude Code has the job \"{title}\". It works in the background, and I'll say when it's finished.",
                          ["Claude Code"], changed=True)
        can = ["Claude Code will be able to:", "- use its own folder in Sterling Jobs"]
        can += [f"- read, change and delete anything in {f}" for f in folders]
        if commands:
            can.append("- run any command on the mini PC as you, so it can reach all your files, your apps and the internet")
        elif access["web"]:
            can.append("- read the web" + (" (a bad page could try to trick it while it has those folders)" if folders else ""))
        if outside:
            can.append("Asking because I read an email or a web page just before this.")
        self.mem.add_approval(f"Job: {title}", f"{task}\n\n" + "\n".join(can),
                              {"kind": "job", "title": title, "task": task, "access": access, "follows": before["id"] if before else ""}, **marks)
        return Result(f"The job \"{title}\" is waiting for George's tap in his approvals. It hasn't started.", ["Claude Code", "Phone"], changed=True)

    def _jobs(self, quiet: bool = False) -> tuple[list[dict], str]:
        every, mine = self.jobs.jobs(), self.jobs.jobs(**self.asked)
        return self._hush(mine, "title", "task", "summary", "reason", "report", "files", "folder", quiet=quiet), self._left(every, mine)

    def _find_job(self, which: str) -> tuple[dict | None, str]:
        """One by its number (newest first, as job_status lists them) or its title."""
        jobs, which = self._jobs(quiet=True)[0], str(which or "").strip().strip('"').lower()
        if which.isdigit():
            return (jobs[int(which) - 1], "") if 0 < int(which) <= len(jobs) else (None, f"There's no job {which}.")
        hits = [j for j in jobs if j.get("title", "").lower() == which] or [j for j in jobs if which and which in j.get("title", "").lower()]
        if len(hits) == 1:
            return hits[0], ""
        return None, "More than one job matches. Which number?" if hits else f"There's no job matching '{which}'."

    def job_status(self, which: str = "", quiet: bool = False) -> Result:
        """All of them, numbered, or everything about one."""
        if self.jobs is None or not self.jobs.available:
            return fail("Handing jobs to Claude Code isn't set up on this box.")
        jobs, left = self._jobs(quiet)
        if which:
            j, err = self._find_job(which)
            if j is None:
                return fail(err)
            return Result(self.jobs.report(next(x for x in jobs if x["id"] == j["id"])))
        if not jobs:
            return Result("There are no jobs yet." if not left else f"None to list here.{left}")
        return Result("\n".join(f"{i}. {self.jobs.describe(j)}" for i, j in enumerate(jobs[:20], 1)) + left)

    def stop_job(self, which: str) -> Result:
        if self.jobs is None or not self.jobs.available:
            return fail("Handing jobs to Claude Code isn't set up on this box.")
        j, err = self._find_job(which)
        if j is None:
            return fail(err)
        name = self._hush([j], "title")[0]["title"]
        if j["status"] not in jobs_.ACTIVE:
            return fail(f"The job \"{name}\" isn't running: it {jobs_.WORDS[j['status']]}.")
        self.jobs.stop(j["id"])
        return Result(f"Stopping the job \"{name}\". What it had already done stays in its folder.", ["Claude Code"], changed=True)

    async def run_approved(self, action: dict, approval_id: int | None = None, private: bool = False, quiet: bool = False) -> Result:
        """private, quiet: the approval's marks, for what comes of it."""
        kind = action.get("kind")
        if kind == "browser":
            try:
                return Result(await self.browser.approved(action["click"]), ["Browser"], changed=True)
            except BrowserError as e:
                return fail(str(e))
        if kind == "setting":
            return self._from_host(await self.host.ask("set", key=action["key"], value=action["value"]))
        if kind == "email":
            return await self._gmail(lambda: self.gmail.send(action.get("to", ""), action.get("subject", ""), action.get("body", ""),
                                                             action.get("reply_to")),
                                     lambda to_: Result(f"Email sent to {to_}.", ["Gmail"], changed=True))
        if kind in ("upgrade", "change"):
            if self.upgrades is None:
                return fail("Upgrades aren't set up on this box.")
            job = self.upgrades.queue(action["title"], action.get("details", ""), approval_id, private, quiet, by="tap")
            self._log_change(action, job["id"])
            return Result(f"Approved. Upgrade \"{action['title']}\" is queued; I'll tell you how it goes.", ["Claude Code"], changed=True)
        if kind == "job":
            if self.jobs is None or not self.jobs.available:
                return fail("Handing jobs to Claude Code isn't set up on this box.")
            self.jobs.queue(action["title"], action["task"], action["access"], action.get("follows", ""), approval_id, private, quiet)
            return Result(f"Approved. Claude Code has the job \"{action['title']}\"; I'll say when it's finished.", ["Claude Code"], changed=True)
        if kind == "heating":
            d = self.room.find(action.get("entity"), "heating") or (None if action.get("entity") else (self.room.of("heating") or [None])[0])
            if d is None:
                return fail(f"{action.get('name') or 'That heating'} isn't connected any more, so I didn't change it.")
            return await self._do([self.home.set_heating(d.id, action["temp"])], [HA, d.name], f"{d.name} set to {action['temp']:g}°.")
        return fail("I don't know how to do that one, so I haven't done anything.")

    def snapshot(self) -> str:
        """What Claude is told about the room. Only connected things are listed, and lists leave out what the tools' do."""
        r = self.room
        parts = []
        if not r.online:
            parts.append("Home Assistant isn't answering right now, so what's below is how things last were. If he asks for something, still try it: "
                         "that reconnects, and restarts Home Assistant if need be (a few minutes), and the result says what happened. Tell him that plainly.")
        if r.devices:
            parts.append("Connected devices (nothing else exists in this room):")
            for d in r.devices:
                if d.kind == "light":
                    can = [w for w, ok in (("any RGB colour", d.colour),
                                           (f"white {d.kelvin_range[0]}-{d.kelvin_range[1]}K" if d.kelvin_range else "warm/cool white", d.whites),
                                           ("effects: " + ", ".join(d.effects), d.effects)) if ok]
                    now = [f"{d.brightness}%"] + ([f"rgb {d.rgb}"] if d.rgb else []) + ([f"{d.kelvin}K"] if d.kelvin else []) \
                        + ([f"effect {d.effect}"] if d.effect else []) \
                        + ([f"colour cycle running, {self.cycle['seconds']:g}s per colour"] if self.cycle and d.id in self.cycle["ids"] else [])
                    parts.append(f"- {d.name} (light{'; can do ' + ', '.join(can) if can else ''}): "
                                 + ("on, " + ", ".join(now) if d.on else "off"))
                elif d.kind == "heating":
                    parts.append(f"- {d.name} (heating): currently {d.current}°, set to {d.target}°")
                else:
                    extra = ([f"shuffle {'on' if d.shuffle else 'off'}"] if d.can_shuffle else []) + \
                            ([f"repeat {d.repeat}"] if d.can_repeat and d.repeat else []) + \
                            ([f"volume {self.volume_now(d)}%"] if d.volume is not None else []) + (["plays anything from Spotify by name"] if d.search else [])
                    parts.append(f"- {d.name} (speaker): " + (f"playing {d.track}" if d.playing and d.track else "playing" if d.playing else "not playing")
                                 + (f"; {', '.join(extra)}" if extra else ""))
        else:
            parts.append("No devices are connected, so you can't control anything in the room.")
        if not r.calendar:
            parts.append("No calendar is connected.")
        elif not (e := self._events([{"summary": r.next_event}])):
            parts.append("Next calendar event: a private one, left out.")
        else:
            parts.append("Next calendar event: " + (fmt_event(r).replace(r.next_event, KEPT, 1) if e[0].get("kept") else fmt_event(r)))
        if getattr(r, "weather", ""):
            parts.append(f"Weather outside now: {r.weather}.")
        if self.voice_on():
            parts.append(f"Jabra speakerphone mic: {'muted (only the wall or phone can unmute it)' if self.jabra_muted() else 'on'}.")
            parts.append(f"Your speaking voice volume: {self.voice_volume()}% (separate from the music volume).")
        if self.gmail is not None and self.gmail.configured:
            st = self.gmail.status()
            parts.append("George's Google account: connected. Gmail (search, read, tidy, draft; sending needs his approval) and his "
                         "Google Calendar (find, add, change, delete)." if st == "connected"
                         else f"George's Google account (Gmail and calendar editing) needs connecting again: http://localhost:8000{CONNECT_PATH} on the box."
                         " Until then you can only read his calendar.")
        if getattr(r, "presence", ""):
            parts.append(f"George's phone says he is {'at home' if r.presence == 'home' else 'out'}.")
        if r.of("light"):
            try:
                parts.append(self.wake_status())
            except ValueError:   # an odd alarm time from Home Assistant
                pass
            parts.append(self.away_status())
            parts.append(self.phone_status())
        if at := self.sleep_at():
            parts.append(f"Sleep timer: the music pauses at {fmt_time(at)}.")
        if self.alarm_ringing():
            parts.append("An alarm is going off right now (stop_alarm stops or snoozes it).")
        if plans := self._plans()[0]:
            parts.append("Plans (what you're set to do later): " + "; ".join(self.plans.line(p) for p in plans[:12]) + ".")
        if alarms := self.alarms():
            now = dt.datetime.now().astimezone()
            parts.append("Alarms: " + "; ".join(self._alarm_when(a) + self._skip_words(a, now) for a in sorted(alarms, key=lambda a: self._next_ring(a, now))[:8])
                         + f". Default alarm music: {self.alarm_music()}.")
        rems, left = self._reminders()
        if rems or left:
            parts.append("Reminders: " + "; ".join(x["text"] + (f" ({fmt_time(x['due'])})" if x["due"] else "") for x in rems[:8]) + left)
        if pend := self._hush(self.mem.pending(**self.asked), "text"):
            now = time.time()
            parts.append("Unfinished for George (things you couldn't finish when he asked; offer to try again only when it's "
                         "relevant, and clear one with pending_request once it's done or he drops it): "
                         + "; ".join(f"#{x['id']} {x['text']} ({_ago(now - x['ts'])})" for x in pend[:8]))
        if self.upgrades is not None:
            jobs, left = self._upgrades()
            if jobs or not left:
                parts.append(self.upgrades.summary_for_claude(jobs))
            if waiting := self._hush(self.mem.waiting_upgrades(**self.asked), "title"):
                parts.append("Upgrades waiting for his approval: " + "; ".join(f"A{w['id']} \"{w['title']}\"" for w in waiting))
        if self.jobs is not None and self.jobs.available and (jobs := self._jobs()[0]):
            parts.append(self.jobs.for_claude(jobs))
        if ideas := self.ideas_status():
            parts.append(ideas)
        return "\n".join(parts)

    # ---------- anything in the room, and anything later ----------
    async def room_control(self, entity: str = "", control_: str = "", data: dict | None = None) -> Result:
        """Any control of anything in the area. No entity: what there is. No control: that one's state and what it can do."""
        states, entity, data = self.home.states, str(entity or "").strip().lower(), data if isinstance(data, dict) else {}
        if not entity:
            return Result(control.listing(states), [HA])
        d = self.room.find(entity)
        entity = d.id if d else entity
        try:
            if not control_:
                if entity not in states:
                    return fail(f"There's no {entity} in this room. Leave entity out to see what there is.")
                return Result(control.detail(entity, states[entity], await self.home.controls(entity.split(".", 1)[0])), [HA])
            if why := control.refuse(entity, str(control_).strip(), data, states, self.s.heating_max):
                return fail(f"I haven't done that: {why}.")
            if entity.startswith("light."):
                self.light_commands += 1   # someone wants the light as it is (see the hub's check_away)
                self._stop_cycle([entity])
            await self.home.control(entity, control_.strip().split(".")[-1], data)
        except HomeError as e:
            return fail(f"Home Assistant didn't accept that: {e}")
        name = (states[entity].get("attributes") or {}).get("friendly_name") or entity
        extra = ", ".join(f"{k} {v}" for k, v in data.items())
        return Result(f"{name}: {control_.split('.')[-1].replace('_', ' ')} done{f' ({extra})' if extra else ''}.", [HA, name], changed=True)

    def _plans(self) -> tuple[list[dict], str]:
        plans = self.plans.list(**self.asked)
        return self._hush(plans, "name"), self._left(self.plans.all(), plans)

    def save_mode(self, args: dict) -> Result:
        """One of George's own names for how he likes the room, and the steps it stands for."""
        name = " ".join(str(args.get("name") or "").split())
        if not mode_key(name) or len(name) > NAME_MAX:
            return fail(f"Give the mode a name of a few words, up to {NAME_MAX} characters.")
        phrases = [" ".join(str(p).split())[:80] for p in args.get("phrases") or [] if mode_key(str(p))][:PHRASES_MAX]
        for p in [name, *phrases]:
            if mode_key(p) in ("night", "private", "deep think"):
                return fail(f"\"{p}\" is already something else here (the wall's dimming, private mode or Deep Think). Use another name for the mode.")
            if parse_command(p) is not None:
                return fail(f"\"{p}\" is already an instant command. Use another name for the mode.")
            if (other := self.modes.find(p)) and mode_key(other["name"]) != mode_key(name):
                return fail(f"\"{p}\" already means {other['name']}.")
        steps = self.plans.parse_steps(args.get("steps"))
        if isinstance(steps, str):
            return fail(steps.replace(": give that as a task instead", ""))
        if any(self.marks(f"{name} {' '.join(phrases)} {json.dumps(steps)}").values()):
            return fail("A mode's name shows in the room, so I can't make one from a private chat or about money or health.")
        if len(self.modes.all()) >= MODES_MAX and not any(mode_key(m["name"]) == mode_key(name) for m in self.modes.all()):
            return fail(f"There are already {MODES_MAX} modes. Delete one first.")
        m = self.modes.save(name, phrases, steps)
        return Result(f"Saved {m['name']}: {mode_steps(m)}. Saying or typing its name sets it straight away.", ["Modes"], changed=True)

    def list_modes(self) -> Result:
        return Result("\n".join(f"{m['name']}" + (f" (also: {', '.join(m['phrases'])})" if m["phrases"] else "") + f": {mode_steps(m)}"
                                for m in self.modes.all()) or "No modes saved.", ["Modes"])

    def delete_mode(self, name: str) -> Result:
        m = self.modes.find(name) or self.modes.find(f"{name} mode")
        if not m:
            return fail(f"There's no mode called {name}.")
        self.modes.drop(m["id"])
        return Result(f"Deleted {m['name']}.", ["Modes"], changed=True)

    def list_plans(self, quiet: bool = False) -> Result:
        plans, left = self._plans()
        plans = self.plans.list(**self.asked) if quiet else plans
        lines = [self.plans.line(p) + ("" if p.get("quiet") and not quiet and p["name"] == KEPT else
                 f". Does: {p.get('task') or '; '.join(s['tool'] + ' ' + json.dumps(s['args']) for s in p['steps'])}") for p in plans]
        return Result(("\n".join(lines) or "No plans.") + left, ["Plans"])

    def make_plan(self, args: dict) -> Result:
        replaces = args.get("replaces")
        mine = {p["id"]: p for p in self.plans.list(**self.asked)}
        if replaces is not None and replaces not in mine:
            return fail(f"There's no plan {replaces}.")
        if len(self.plans.all()) >= PLANS_MAX and not replaces:
            return fail(f"There are already {PLANS_MAX} plans. Cancel one first.")
        track = next((d.track for d in self.room.of("media") if d.playing and d.track), "")
        when = self.plans.parse_when(args, self.home.states, track, lambda w: due_at(w, dt.datetime.now()))
        if isinstance(when, str):
            return fail(when)
        task = str(args.get("task") or "").strip()
        if len(task) > TASK_MAX:
            return fail(f"Keep the task under {TASK_MAX} characters.")
        if task and args.get("steps"):
            return fail("Give steps or a task, not both.")
        steps = [] if task else self.plans.parse_steps(args.get("steps"))
        if isinstance(steps, str):
            return fail(steps)
        name = " ".join(str(args.get("name") or "").split())[:80]
        if not name:
            return fail("Give the plan a short name.")
        marks = self.marks(f"{name}\n{task}\n{json.dumps(steps)}")
        if marks["private"] and args.get("aloud") is True:
            return fail("This is a private chat, so I can't say it aloud in the room. Leave aloud out and it goes to his phone.")
        p = self.plans.add({"name": name, "when": when, "steps": steps, "task": task, "aloud": args.get("aloud") is True, "made": time.time(),
                            **{k: True for k, on in marks.items() if on}}, replaces)
        return Result(f"Plan {p['id']} saved: {name}, {self.plans.when(p)}.", ["Plans"], changed=True)

    def cancel_plan(self, pid) -> Result:
        try:
            pid = int(pid)
        except (TypeError, ValueError):
            return fail("Which plan? Give its number.")
        if pid not in [p["id"] for p in self.plans.list(**self.asked)]:
            return fail(f"There's no plan {pid}.")
        p = self.plans.drop(pid)
        return Result(f"Cancelled plan {pid}: {KEPT if p.get('quiet') and not self.offered['include_quiet'] else p['name']}.", ["Plans"], changed=True)

    def pending_request(self, action: str, text: str = "", which: str = "", quiet: bool = False) -> Result:
        """Notes of what George asked for that couldn't be finished, so it can be picked up later unasked."""
        if action == "save":
            text = " ".join(str(text).split())
            if len(text) < 4:
                return fail("Say in a line what couldn't be finished.")
            pid = self.mem.add_pending(text, **self.marks(text))
            return Result(f"Noted as unfinished (#{pid}): {text}", ["Memory"], changed=True)
        items = self.mem.pending(**self.asked)
        left, listed = self._left(self.mem.pending(), items), self._hush(items, "text", quiet=quiet)
        if action == "clear":
            m = re.search(r"\d+", str(which))
            hit = [x for x in items if m and x["id"] == int(m.group())] or \
                  [x for x in items if which and str(which).lower() in x["text"].lower()]
            if len(hit) != 1:
                return fail("Which one? Unfinished: " + ("; ".join(f"#{x['id']} {x['text']}" for x in listed) or "none.") + left)
            self.mem.clear_pending(hit[0]["id"])
            return Result(f"Cleared: {hit[0]['text']}", ["Memory"], changed=True)
        return Result("Unfinished: " + ("; ".join(f"#{x['id']} {x['text']} ({_ago(time.time() - x['ts'])})" for x in listed) or "nothing.") + left, ["Memory"])
