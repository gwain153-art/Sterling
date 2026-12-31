"""The hub: keeps track of the wall and phones, routes every message, and runs the background loop.

Routing rules:
- A reply always goes back to the device that asked.
- The room only speaks when the wall asked or George spoke to it. Phone chats show on the wall silently.
- Voice: the voice service (Jabra speakerphone) connects as device "voice". What George says to it shows on
  the wall as the wall's own question and answer, and the voice service speaks the reply. When it is
  connected it also speaks the wall's typed answers and reminders (the wall's browser voice is then unused).
- Private mode on the phone keeps its chats off the wall, and everything that comes of them: reminders, approvals,
  upgrades, calendar entries. What's about money or health is kept to the phone too, unless he asked for it in the room.
  audience.py decides what each screen and the voice service may have.
"""
from __future__ import annotations

from email.utils import parseaddr, parsedate_to_datetime
import asyncio
import contextvars
import datetime as dt
import itertools
import json
import logging
import time
from dataclasses import dataclass, field

from fastapi import WebSocket

from . import fastlane
from .actions import HA, Actions, Result, fail, fmt_due, fmt_time, names
from .audience import ROOM_ONLY, card_for, in_room, private_wall, screen
from .brain import Brain, Turn, strip_records, tools_for
from .ideas import Ideas
from .journal import Journal
from .memory import DEFAULT_CHAT
from .memorypass import MemoryPass
from .recall import Embedder, Recall
from .privacy import looks_secret
from .proactive import Proactive
from .gmail import Gmail
from .home import WAITS, hours_between
from .jobs import FINISHED as JOB_FINISHED, Jobs
from .upgrades import ACTIVE as UPGRADE_ACTIVE, FINISHED, Upgrades

log = logging.getLogger("sterling.hub")
FEEDS_EVERY = 120           # seconds between refreshes of the calendar, mail and weather panels
AGENDA_ITEMS, MAIL_ITEMS = 4, 4
WEATHER_HOURS = 6           # how many hours the weather panels' strip shows
HEALTH_EVERY = 600      # seconds between looks at the services (check_health)
HEALTH_RESTARTS = 3     # restarts between two looks that count as a crash loop
RECALL_EVERY = 300          # seconds between refreshes of the recall index (new chat, changed vault notes)
WAKE_WINDOW = 600           # the wake-up light still comes on this long after the alarm time (e.g. after a restart)
OWN_EVERY, OWN_QUIET = 600, 45 * 60   # seconds: how often to look for a quiet moment to build its own idea, and how long since he last said anything
AWAY_AFTER = 600            # George has to be out this long without a break before the lights dim (GPS drifts),
AWAY_DIM, AWAY_FADE = 10, 30   # to this percent, over this many seconds,
AWAY_OFF = 60               # and they go off this long after that
DIM_TRIES, OFF_TRIES = 3, 30   # goes at a light that doesn't answer, 10 s apart. Dimming holds the others up, so it's short; off
                             # is long enough for Home Assistant to restart
BED_OFF = 300                # at bedtime the lights go off this long after dimming: time to say otherwise
BED_UNTIL = dt.time(4)      # after this, the Sleep Focus coming on isn't George going to bed
SKIP_LOCK = 1.2            # seconds after a skip finishes that further skip presses are ignored (one press, one song)
_ids = itertools.count(1)


@dataclass
class Client:
    ws: WebSocket
    kind: str  # "wall", "phone" or "voice"
    id: int = field(default_factory=lambda: next(_ids))
    chat: int = DEFAULT_CHAT   # the chat open on this screen
    places: dict[str, str] = field(default_factory=dict)   # what this screen can show up close: id -> name, as it told us


def _hm(s: str) -> dt.time:
    h, m = s.split(":")
    return dt.time(int(h), int(m))


def _whole(v, lo: int, hi: int, other: int = 0) -> int:
    """A number from a screen or the voice service, kept between lo and hi."""
    return max(lo, min(hi, round(v))) if isinstance(v, (int, float)) and v == v else max(lo, other)


def room_rev(folder) -> str:
    """A short name for how the files of his room are now: "" if there aren't any."""
    try:
        return "-".join(f"{f.stat().st_mtime_ns // 1000000 % 10**9:x}{f.stat().st_size % 4096:x}" for f in sorted(folder.iterdir()) if f.suffix in (".json", ".glb", ".png"))
    except OSError:
        return ""


def is_night(now: dt.datetime, start: str, end: str) -> bool:
    a, b, t = _hm(start), _hm(end), now.time()
    return (t >= a or t < b) if a > b else (a <= t < b)


def music_caption(action: str, devices: list[str]) -> str:
    """The short wall caption after a music command worked, e.g. "Skipped track on Bedroom HomePod"."""
    n = devices[0] if len(devices) == 1 else ", ".join(devices[:-1]) + " and " + devices[-1]
    return {"play": f"Playing {n}", "pause": f"Paused {n}", "next": f"Skipped track on {n}",
            "previous": f"Previous track on {n}", "volume_up": f"Volume up on {n}",
            "volume_down": f"Volume down on {n}"}[action]


DEMO_MAIL = [{"from": "Smile Dental", "subject": "Your appointment on Friday", "when": "", "unread": True},
             {"from": "Dan", "subject": "Pub at 8?", "when": "", "unread": False}]


def mail_item(m: dict) -> dict:
    """What a screen shows of an email: who it's from, when, read or not, and on his phone the subject. Never the body."""
    try:
        when = parsedate_to_datetime(m["date"]).isoformat()
    except (TypeError, ValueError):
        when = ""
    return {"from": parseaddr(m["from"])[0] or parseaddr(m["from"])[1] or m["from"], "subject": m["subject"],
            "when": when, "unread": m["unread"]}


class Hub:
    def __init__(self, settings, home, memory, brain: Brain | None = None, version: str = "dev",
                 upgrades: Upgrades | None = None):
        self.s, self.home, self.mem = settings, home, memory
        self.upgrades = upgrades if upgrades is not None else Upgrades(settings.data_dir / "upgrades")
        self.actions = Actions(home, memory, settings, self.upgrades)
        self.jobs = self.actions.jobs = Jobs(settings.data_dir / "jobs")
        self.plans = self.actions.plans
        self._jobs_seen: list | None = None
        self.actions.voice_on, self.actions.to_voice = self.voice_on, self._to_voice
        self.actions.gmail = Gmail(settings.data_dir)
        self.actions.screen = self._screen
        self.actions.places, self.actions.go = self.places, self.go
        self.actions.on_music_late = lambda text, asker: self._background(self._music_late(text, asker))
        home.on_link = lambda: self._background(self.push_state())   # the tiles say when Home Assistant isn't answering
        self._watching: asyncio.Task | None = None  # watch_music running in the background
        self.actions.on_calendar = lambda: self._background(self.refresh_feeds())
        self.brain = brain or Brain(self.actions, memory, settings)
        self.clients: list[Client] = []
        self.night_override: bool | None = None
        self._night_last: bool | None = None
        self._alerted: set[str] = set()
        self.lock = asyncio.Lock()      # the default chat's: one reply at a time in each chat, but chats don't wait for each other
        self.locks: dict[int, asyncio.Lock] = {DEFAULT_CHAT: self.lock}
        self.act_lock = asyncio.Lock()  # buttons and fixed commands, in order; they never wait for a reply being written
        self.turns: dict[int, Turn] = {}   # the reply being worked on in each chat
        self.version = version
        self._upgrades_seen: list | None = None
        self._labels_seen: dict = {}
        self._alarm_seen: dt.datetime | None = None   # the phone's next alarm at the last tick
        self._phone_seen: dict = {}      # whether his phone was in the Sleep Focus at the last tick (see check_bed)
        self._bed: dict | None = None    # the lights are dimmed for bed and about to go off
        self._away: dict | None = None   # George is out and the lights aren't dealt with yet (see check_away)
        self._out_since: float | None = None   # when his phone first said he was out, for dimming the wall screen
        self.screen_away = False        # the wall screen is dimmed because he's out (see check_screen)
        self._health_at = 0.0           # when check_health last asked the host helper
        self._restarts_seen: dict[str, int] = {}   # each service's restart count at that look
        self._unhealthy: set[str] = set()          # services already reported, until they're healthy again
        self.ideas = Ideas(memory, self.brain, self.actions, self.upgrades, settings)
        self.brain.ideas = self.ideas
        self.actions.ideas_status = self.ideas.status
        self._ideas_seen = self.ideas.job()   # at the last tick
        self._own_next = time.time() + OWN_EVERY   # when to next think about building one by itself
        self.memory_pass = MemoryPass(memory, self.brain, settings)
        self.journal = Journal(memory, self.brain, settings)
        self.brain.journal = self.journal
        self.journal.on_edit = lambda jid: self._background(self.journal_saved(jid))
        self.recall = None
        if settings.recall and getattr(self.brain, "recall", None) is None:
            self.recall = Recall(memory, Embedder(settings.embed_models), settings.vault_dir, settings.vault_quiet)
            self.brain.recall = self.recall
        self._recall_next = 0.0      # monotonic time of the next index refresh
        self.agenda: list[dict] = []  # the wall's calendar panel: the next few events
        self.mail: list[dict] = []    # the mail panel: the newest inbox emails (snapshot leaves the subject off the wall)
        self.forecast: list[dict] = []  # the Weather panels: the next few days from Home Assistant's weather entity
        self.hours: list[dict] = []     # and hour by hour, if it has that
        self._feeds_next = 0.0
        self._mail_status = ""
        self.proactive = Proactive(self)
        self._tasks: set = set()
        self.duck_lock = asyncio.Lock()
        self.voice_mode = "idle"      # what the voice service says it's doing: listening, speaking or idle
        self.private_on = memory.get("private_mode", "") == "1"   # the switch on his phone: nothing about him on the wall
        self.room_rev = room_rev(settings.data_dir / "room")      # changes when the files of his room do
        self._skip_busy = False       # a skip button press is being sent
        self._skip_until = 0.0        # monotonic time until which skip presses are ignored

    # ---------- sending ----------
    async def _send(self, c: Client, msg: dict) -> None:
        if self.private_on and c.kind == "wall" and (msg := private_wall(msg)) is None:
            return
        try:
            await c.ws.send_json(msg)
        except Exception:
            self.drop(c)

    async def to(self, kind: str, msg: dict) -> None:
        for c in [c for c in self.clients if c.kind == kind]:
            await self._send(c, msg)

    async def _to_voice(self, msg: dict) -> bool:
        """Send to the voice service. False if it isn't connected (or dropped while sending)."""
        voices = [c for c in self.clients if c.kind == "voice"]
        for v in voices:
            await self._send(v, msg)
        return any(v in self.clients for v in voices)

    async def everyone(self, msg: dict) -> None:
        for c in list(self.clients):
            await self._send(c, msg)

    async def tell(self, msg: dict, kept: bool) -> None:
        """Everyone, or if it's kept to his phone (or private mode is on), only George's own devices: nothing in the room."""
        for c in [c for c in self.clients if not ((kept or self.private_on) and in_room(c.kind))]:
            await self._send(c, msg)

    def night(self) -> bool:
        if self.night_override is not None:
            return self.night_override
        return is_night(dt.datetime.now(), self.s.night_start, self.s.night_end)

    def room_state(self) -> dict:
        """The room, with each speaker's "Last sent" label (the last command sent, not its live state), and a
        note on each light that went off because George was out."""
        room, labels, away = self.home.room.to_dict(), self.actions.music_labels(), self.actions.away_note()
        if (main := self.actions.music_speaker()) and any(d["kind"] == "media" and d.get("pair") for d in room["devices"]):
            room["devices"] = [d for d in room["devices"] if d["kind"] != "media" or d["id"] == main.id]   # one tile: the speaker he's using
        for d in room["devices"]:
            if d["kind"] == "media":
                d["last_sent"] = labels.get(d["id"], "")
            elif d["kind"] == "light":
                d["cycling"] = bool(self.actions.cycle and d["id"] in self.actions.cycle["ids"])
                d["note"] = away["text"] if away and d["id"] in away["ids"] and not d["on"] else ""
        return room

    def snapshot(self, kind: str = "") -> dict:
        """What this kind of client may know. The room (and anyone unnamed) gets no more of an email than who sent it, and
        in private mode nothing about George at all: the clock, the weather, the devices and Sterling itself."""
        may, his, room = screen(kind), not in_room(kind), self.room_state()
        agenda = self.mem.events_for(self.agenda, **may)
        mail = self.mail if self.actions.gmail and self.actions.gmail.connected else DEMO_MAIL if self.s.demo else []
        coming = {"summary": room.get("next_event", "")}
        if self.mem.events_for([coming], **may) != [coming]:
            room["next_event"] = room["next_event_when"] = ""
        a, now = self.actions, dt.datetime.now().astimezone()
        state = {
            "t": "state",
            "room": room,
            "reminders": [{"id": r["id"], "text": r["text"], "due": r["due"], "when": fmt_due(r["due"]) if r["due"] else ""}
                          for r in self.mem.reminders(**may)],
            "approvals": self.mem.approvals(**may),
            "missed": [{"id": m["id"], "text": m["text"], "when": fmt_time(m["ts"])} for m in self.mem.missed()],
            "pending": [{"id": m["id"], "text": m["text"], "when": fmt_time(m["ts"])} for m in self.mem.pending(**may)],
            "night": self.night(),
            "deep": self.actions.deep(),
            "away_light": self.actions.away_light(),
            "bed_light": self.actions.bed_light(),
            "screen_away": self.screen_away and self.actions.away_light(),
            "night_override": self.night_override,
            "demo": self.s.demo,
            "claude": self.brain.available,
            "nodes": self.nodes(),
            "upgrades": self.upgrades.list(**may),
            "jobs": self.jobs.list(**may) if his else [],
            "plans": [{"id": p["id"], "name": p["name"], "when": self.plans.when(p)} for p in self.plans.list(**may)] if his else [],
            "modes": [{"id": m["id"], "name": m["name"]} for m in self.actions.modes.all()] if his else [],
            "ideas": self.ideas.list() if his else [],   # shown on his phone only
            "ideas_on": self.ideas.available,
            "ideas_job": self.ideas.job(),
            "ideas_busy": self.ideas.busy,   # the same record, for the classic screens
            "journal": self.journal.state(),
            "version": self.version,
            "area": self.s.area.replace("_", " "),
            "jabra": {"on": self.voice_on(), "muted": self.actions.jabra_muted()},
            "agenda": agenda,
            # With only private entries left out of it, the panel goes: "nothing on" would be wrong.
            "calendar_on": (self.home.room.calendar or bool(self.actions.gmail and self.actions.gmail.connected)) and bool(agenda or not self.agenda),
            "mail": {"status": self.actions.gmail.status() if self.actions.gmail else "not set up",
                     "items": mail if his else [{**m, "subject": ""} for m in mail]},
            "forecast": self.forecast if self.home.room.weather_entity else [],
            "hours": hours_between(self.hours, now, now + dt.timedelta(hours=WEATHER_HOURS))[:WEATHER_HOURS] if self.home.room.weather_entity else [],
            # The two sliders: the music (the Soundbar's own volume, in room) and Sterling's speaking voice.
            "volume": {"music": music.id if (music := self.actions.music_speaker()) else None,
                       "voice": self.actions.voice_volume()},
            # None: there's nothing here that could wake him, so there are no alarms to set.
            "alarms": a.alarm_list() if room["devices"] and (self.home.room.of("light") or a.music_speaker()) else None,
            "ringing": a.alarm_ringing() is not None,
            "alerts": [{"device": d.id, "text": f"{d.name} is down to {d.current:g}°"} for d in self.home.room.of("heating")
                       if d.id in self._alerted and d.current is not None],   # for as long as it's true
            "private": self.private_on,
            "room_rev": self.room_rev,
        }
        if self.private_on and not his:
            room["next_event"] = room["next_event_when"] = room["next_alarm"] = room["presence"] = ""
            room["phone"] = {}
            for d in room["devices"]:
                d["note"] = ""             # why a light is off: he went out, or to bed
            state |= {"reminders": [], "approvals": [], "missed": [], "pending": [], "upgrades": [], "ideas_job": {"state": "idle"}, "agenda": [], "calendar_on": False,
                      "mail": {"status": "not set up", "items": []}, "alarms": None, "journal": {"on": False, "lines": []}}
        return state

    def nodes(self) -> dict:
        """What the orb draws: only things that are really there."""
        room = self.home.room
        tools = ["Claude", "Reminders", "Memory", "Claude Code"]
        if self.s.web_search and self.brain.available:
            tools.append("Web search")
        if room.online and room.devices:
            tools.append("Home Assistant")
        if room.calendar:
            tools.append("Calendar")
        devices = [{"name": d.name, "kind": d.kind} for d in room.devices]
        devices += [{"name": "Phone", "kind": "client"}, {"name": "Wall screen", "kind": "client"}]
        if self.voice_on():
            devices.append({"name": "Voice", "kind": "client"})
        return {"tools": tools, "devices": devices}

    async def set_night(self, on: bool | None) -> None:
        """Night mode on, off, or by the clock (None). Asking for it dims the wall there and then: the keys or the tap
        he asked with would otherwise keep it bright for another minute, and it would look as if nothing had happened."""
        self.night_override = on
        if on is not False and self.night():
            await self.to("wall", {"t": "dim"})

    async def _screen(self, night: str | None = None, reload: bool = False) -> None:
        if night in ("on", "off", "auto"):
            await self.set_night({"on": True, "off": False, "auto": None}[night])
        if reload:
            await self.to("wall", {"t": "reload"})

    def voice_on(self) -> bool:
        return any(c.kind == "voice" for c in self.clients)

    async def push_state(self) -> None:
        states: dict[bool, dict] = {}   # one for the room, one for his phone
        for c in list(self.clients):
            if (room := in_room(c.kind)) not in states:
                states[room] = self.snapshot(c.kind)
            await self._send(c, states[room])

    # ---------- connections ----------
    async def join(self, c: Client) -> None:
        self.clients.append(c)
        if c.kind == "voice":
            self.voice_mode = "idle"
        if c.kind == "phone" and self.s.ideas_auto and self.ideas.stale():
            self.think_up_ideas()
        if c.kind == "voice":
            await self._send(c, {"t": "mic", "muted": self.actions.jabra_muted()})  # a mute lasts through restarts
            await self._send(c, {"t": "voice_volume", "percent": self.actions.voice_volume()})  # so does the voice volume
            await self._send(c, {"t": "journal", "on": self.journal.jabra})  # and a journal entry being dictated
            await self.push_state()  # the orb gains its Voice node
        else:
            await self._send(c, self.snapshot(c.kind))
        if c.kind == "phone":
            await self._send(c, self.history(c, DEFAULT_CHAT))
            await self._send(c, self.memory_state())
            self.proactive.seen("opened the phone app")
        if c.kind in ("wall", "phone"):
            await self._send(c, self.chats_state(c))

    # ---------- chats (the Chats tab on the phone and the wall) ----------
    def chats_state(self, c: Client) -> dict:
        """Every chat with its title and when it was last used. Private chats stay on his phone, and in private mode they all do."""
        if self.private_on and in_room(c.kind):
            return {"t": "chats", "chats": []}
        return {"t": "chats", "chats": [{"id": x["id"], "title": x["title"], "default": x["default"],
                                         "when": dt.datetime.fromtimestamp(x["updated"]).astimezone().isoformat() if x["updated"] else ""}
                                        for x in self.mem.chats(include_private=not in_room(c.kind))]}

    def history(self, c: Client, chat: int) -> dict:
        """One chat's messages, to show when it's opened (the wall never sees private ones)."""
        msgs = [] if self.private_on and in_room(c.kind) else self.mem.recent(40, include_private=not in_room(c.kind), chat=chat)
        return {"t": "history", "chat": chat,
                "messages": [{"role": m["role"], "text": m["text"], "private": bool(m["private"])} for m in msgs]}

    async def push_chats(self) -> None:
        for c in [c for c in self.clients if c.kind in ("wall", "phone")]:
            await self._send(c, self.chats_state(c))

    def _chat_ok(self, c: Client, chat: int) -> bool:
        return self.mem.has_chat(chat) and not (in_room(c.kind) and self.mem.chat_private(chat))

    async def chat_op(self, c: Client, msg: dict) -> None:
        """George starts, opens, renames or deletes a chat (each screen asks him before it sends a delete)."""
        op = msg.get("op")
        try:
            cid = int(msg.get("id") or 0)
        except (TypeError, ValueError):
            return
        if op == "new":
            cid = self.mem.add_chat(private=not in_room(c.kind) and bool(msg.get("private")))
            await self.push_chats()
            await self._open(c, cid)
        elif op == "open":
            if not self._chat_ok(c, cid):
                await self._send(c, {"t": "toast", "text": "That chat has been deleted."})
                cid = DEFAULT_CHAT
            await self._open(c, cid)
        elif op == "rename" and self._chat_ok(c, cid):
            if not self.mem.rename_chat(cid, str(msg.get("title", ""))[:200]):
                await self._send(c, {"t": "toast", "text": "The Hey Sterling chat keeps its name." if cid == DEFAULT_CHAT else "Give it a name first."})
            await self.push_chats()
        elif op == "delete" and self._chat_ok(c, cid):
            if self.mem.delete_chat(cid):
                await self._send(c, {"t": "toast", "text": "Chat deleted. What I learned from it stays in my memory."})
            else:
                await self._send(c, {"t": "toast", "text": "The Hey Sterling chat can't be deleted."})
            await self.push_chats()   # a screen with it open goes back to Hey Sterling

    async def _open(self, c: Client, chat: int) -> None:
        """Show a chat on this screen, with the reply being written in it, if there is one."""
        c.chat = chat
        await self._send(c, self.history(c, chat))
        t = self.turns.get(chat)
        if t is not None and not (t.private and in_room(c.kind)):
            await self._send(c, {"t": "busy", "chat": chat, "on": True, "steps": t.steps, "text": t.text[t.cut or 0:]})

    def _viewers(self, c: Client, chat: int) -> list[Client]:
        """Who sees a reply being written: the screen that asked, and any of the same kind with that chat open
        (the same phone, back after its screen locked)."""
        return [x for x in self.clients if x is c or (x.kind == c.kind != "voice" and x.chat == chat)]

    # ---------- long-term memory (phone's Memory screen) ----------
    def memory_state(self) -> dict:
        return {"t": "memory", "facts": self.mem.facts(), "rules": self.mem.rules()}

    async def push_memory(self) -> None:
        await self.to("phone", self.memory_state())

    async def edit_memory(self, c: Client, msg: dict) -> None:
        """George adds, edits or deletes a fact or rule on his phone."""
        op, kind = msg.get("op"), msg.get("kind")
        table = {"fact": "facts", "rule": "rules"}.get(kind)
        text = " ".join(str(msg.get("text", "")).split())[:400]
        if table is None or op not in ("add", "edit", "delete"):
            return
        if op in ("add", "edit") and not text:
            return
        if op in ("add", "edit") and looks_secret(text):
            await self._send(c, {"t": "toast", "text": "Not saved: passwords, numbers and codes are never stored."})
            return
        if op == "add":
            self.mem.add_fact(text, str(msg.get("topic") or "other"), source="phone") if kind == "fact" else self.mem.add_rule(text, source="phone")
        elif op == "edit":
            self.mem.update_item(table, int(msg.get("id", 0)), text)
        else:
            self.mem.delete_item(table, int(msg.get("id", 0)))
        await self.push_memory()

    async def make_room(self) -> None:
        """The music down while the voice listens or speaks, so he's heard and can hear, and back up afterwards. What it should be
        is looked at once it's this one's turn, so quick changes settle on the last."""
        async with self.duck_lock:
            await (self.actions.unduck() if self.voice_mode == "idle" or not self.voice_on() else self.actions.duck())

    def drop(self, c: Client) -> None:
        if c in self.clients:
            self.clients.remove(c)
            if c.kind == "voice":
                self.voice_mode = "idle"   # it may have gone part-way through a sentence
                self._background(self.make_room())
                self._background(self.to("wall", {"t": "mode", "mode": "idle", "voice": True}))
                self._background(self.push_state())

    def _background(self, coro) -> None:
        ctx = contextvars.copy_context()
        ctx.run(WAITS.set, None)   # nobody is waiting for it, even if it was George's request that set it going
        try:
            task = asyncio.get_running_loop().create_task(coro, context=ctx)
        except RuntimeError:  # no event loop (shutting down)
            coro.close()
            return
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    # ---------- incoming ----------
    async def handle(self, c: Client, msg: dict) -> None:
        kind = msg.get("t")
        self.actions.asker = (c.kind, False, False)   # until a message says more: this isn't still the last one's asker
        if self.private_on and kind in ROOM_ONLY and in_room(c.kind):
            await self._send(c, {"t": "toast", "text": "Private mode is on. That's on your phone."})
            return
        if kind == "say":
            try:
                chat = int(msg.get("chat") or DEFAULT_CHAT)
            except (TypeError, ValueError):
                chat = DEFAULT_CHAT
            typed = c.kind == "phone" or (c.kind == "wall" and msg.get("typed") is True)
            await self.say(c, str(msg.get("text", ""))[:20000 if typed else 2000], bool(msg.get("private")), chat=chat, typed=typed)
        elif kind == "stop" and c.kind in ("wall", "phone"):   # the chat's Stop button
            try:
                turn = self.turns.get(int(msg.get("chat") or DEFAULT_CHAT))
            except (TypeError, ValueError):
                return
            if turn is not None and not (turn.private and in_room(c.kind)):
                turn.stop()
        elif kind == "chat" and c.kind in ("wall", "phone"):
            await self.chat_op(c, msg)
        elif kind == "approve":
            await self.approve(c, int(msg.get("id", 0)), bool(msg.get("ok")))
        elif kind == "device":
            await self.device(c, str(msg.get("id", "")), str(msg.get("action", "")))
        elif kind == "done":
            self.mem.finish_reminder(int(msg.get("id", 0)))
            await self.push_state()
        elif kind == "job" and c.kind == "phone":   # open a job's report, or stop it
            await self.job(c, str(msg.get("id", "")), str(msg.get("op", "")))
        elif kind == "set_mode" and c.kind == "phone":   # a tap on one of his modes
            await self.press(c, fastlane.Intent("mode", {"id": _whole(msg.get("id"), 0, 10**9)}), say=True)
        elif kind == "plan" and c.kind == "phone":   # the Cancel button on one of his plans
            if p := self.plans.drop(_whole(msg.get("id"), 0, 10**9)):
                await self._send(c, {"t": "toast", "text": f"Cancelled: {p['name']}"})
            await self.push_state()
        elif kind == "ideas" and c.kind == "phone":  # ideas are George's, on his phone only
            self.think_up_ideas(c)
            await self.push_state()
        elif kind == "ideas_job" and c.kind in ("wall", "phone"):  # a screen checking that what it shows is still so
            state = self.snapshot(c.kind)
            if state["ideas_job"] != msg.get("seen"):
                await self._send(c, state)
        elif kind == "idea" and c.kind == "phone":
            await self.idea(c, int(msg.get("id", 0)), str(msg.get("action", "")))
        elif kind == "mode" and c.kind == "voice":  # listening, speaking, or idle again
            m = msg.get("mode")
            if m in ("listening", "speaking", "idle"):
                self.voice_mode = m
                self._background(self.make_room())
                await self.to("wall", {"t": "mode", "mode": m, "voice": True})
        elif kind == "level" and c.kind == "voice":  # how loud the sentence starting now is, moment by moment
            v = msg.get("v")
            if isinstance(v, list):
                await self.to("wall", {"t": "level", "ms": _whole(msg.get("ms"), 10, 200, 40), "v": [_whole(x, 0, 100) for x in v[:3000]]})
        elif kind == "hush" and c.kind == "voice":  # he's finished, and his words are being worked out: that needs the whole processor
            await self.to("wall", {"t": "hush"})
        elif kind == "heard" and c.kind == "voice":  # how loud George is, while it listens
            await self.to("wall", {"t": "heard", "v": _whole(msg.get("v"), 0, 100)})
        elif kind == "listen" and c.kind == "wall":  # the talk button: listen without the wake word
            if self.actions.jabra_muted() or not await self._to_voice({"t": "listen"}):
                await self._send(c, {"t": "deaf"})   # the screen opens its typing box instead
        elif kind == "here" and c.kind in ("wall", "phone"):  # what this screen can show up close, for "show me the music"
            p = msg.get("places")
            c.places = {str(k)[:80]: str(v)[:60] for k, v in list(p.items())[:20]} if isinstance(p, dict) else {}
        elif kind == "private" and c.kind == "phone":  # the switch on his phone
            await self.set_private(msg.get("on") is True)
        elif kind == "light" and c.kind in ("wall", "phone"):  # a light's own controls: brightness, colour, white
            await self.light(c, msg)
        elif kind == "music" and c.kind in ("wall", "phone"):  # shuffle, repeat, save this song, what's next
            await self.music(c, msg)
        elif kind == "alarm" and c.kind in ("wall", "phone"):
            await self.alarm(c, msg)
        elif kind == "jabra" and c.kind in ("wall", "phone"):  # the mic button (muted, it can't hear "unmute")
            muted = bool(msg.get("muted"))
            await self.press(c, fastlane.Intent("jabra", {"muted": muted}))
        elif kind == "volume" and c.kind in ("wall", "phone"):  # the music and voice sliders
            await self.volume(c, str(msg.get("which", "")), msg.get("percent"))
        elif kind == "skip" and c.kind in ("wall", "phone"):  # the skip button in the Soundbar's tile
            await self.skip(c)
        elif kind == "night":
            await self.set_night(msg.get("on"))
            await self.push_state()
        elif kind == "deep" and c.kind in ("wall", "phone"):   # the wall's Deep Think button
            self.actions.set_deep(msg.get("on") is True)
            await self.push_state()
        elif kind == "away_light" and c.kind == "phone":   # the phone's "Lights off when I'm out" setting
            self.actions.set_away_light(msg.get("on") is True)
            await self.push_state()
        elif kind == "bed_light" and c.kind == "phone":    # the phone's "Lights off at bedtime" setting
            self.actions.set_bed_light(msg.get("on") is True)
            await self.push_state()
        elif kind == "active" and c.kind == "wall":  # someone touched the wall
            self.proactive.seen("at the wall screen")
        elif kind == "mem" and c.kind == "phone":  # memory is George's, edited on his phone only
            await self.edit_memory(c, msg)
        elif kind == "journal" and c.kind in ("wall", "phone"):   # the Work journal section
            await self.journal_op(c, msg)

    async def skip(self, c: Client) -> None:
        """The skip button: exactly one "next" per press. Presses while a skip is being sent, or within
        SKIP_LOCK of it finishing (double-fired taps, taps queued while offline, both screens at once), are ignored."""
        if self._skip_busy or time.monotonic() < self._skip_until:
            return
        if (d := self.actions.music_speaker()) is None:
            return
        self._skip_busy = True
        try:
            await self.press(c, fastlane.Intent("music", {"action": "next"}), target=d.id)
        finally:
            self._skip_busy = False
            self._skip_until = time.monotonic() + SKIP_LOCK

    async def device(self, c: Client, eid: str, action: str) -> None:
        """A tile tap on the phone or the wall. Acts on exactly that device, if it is still connected."""
        d = self.home.room.find(eid)
        if d is None:
            await self._send(c, {"t": "msg", "role": "sterling", "text": "That device isn't connected any more.", "chips": []})
            await self.push_state()
            return
        F = fastlane.Intent
        if d.kind == "light":
            act = action if action in ("on", "off", "dim") else ("off" if d.on else "on")
            intent = {"on": F("lights", {"on": True}), "off": F("lights", {"on": False}),
                      "dim": F("lights", {"on": True, "brightness": 30})}[act]
            text = f"Dim {d.name}" if act == "dim" else f"{d.name} {act}"
        elif d.kind == "media":
            act = action if action in ("play", "pause", "next", "previous", "volume_up", "volume_down") \
                else ("pause" if d.playing else "play")
            intent = F("music", {"action": act})
            text = {"play": f"Play {d.name}", "pause": f"Pause {d.name}", "next": f"Skip track on {d.name}",
                    "previous": f"Previous track on {d.name}", "volume_up": f"Volume up on {d.name}",
                    "volume_down": f"Volume down on {d.name}"}[act]
        elif d.kind == "heating":
            delta = -1 if action == "down" else 1
            intent, text = F("heating", {"delta": delta}), f"{d.name} {'down' if delta < 0 else 'up'}"
        else:
            return
        await self.press(c, intent, target=d.id)

    async def volume(self, c: Client, which: str, percent) -> None:
        """A slider let go on the phone or the wall: the music (the Soundbar) or Sterling's own voice."""
        try:
            percent = max(0, min(100, int(percent)))
        except (TypeError, ValueError):
            return
        F = fastlane.Intent
        if which == "voice":
            await self.press(c, F("voice_volume", {"percent": percent}))
        elif which == "music" and (d := self.actions.music_speaker()) is not None:
            await self.press(c, F("set_volume", {"percent": percent}), target=d.id)

    async def light(self, c: Client, msg: dict) -> None:
        """A light's own controls, let go of. Acts on exactly that light, and only with what it can do."""
        d = self.home.room.find(str(msg.get("id", "")), "light")
        if d is None:
            await self._send(c, {"t": "msg", "role": "sterling", "text": "That light isn't connected any more.", "chips": []})
            await self.push_state()
            return
        args = {"on": msg.get("on") is not False}
        if isinstance(msg.get("brightness"), (int, float)) and d.dims:
            args["brightness"] = _whole(msg["brightness"], 1, 100)
        rgb = msg.get("rgb")
        if d.colour and isinstance(rgb, list) and len(rgb) == 3:
            args["rgb"] = [_whole(x, 0, 255) for x in rgb]
        elif d.whites and isinstance(msg.get("kelvin"), (int, float)):
            args["kelvin"] = _whole(msg["kelvin"], *(d.kelvin_range or (2000, 6500)))
        await self.press(c, fastlane.Intent("lights", args), target=d.id)

    async def music(self, c: Client, msg: dict) -> None:
        """The music speaker's other buttons."""
        op, F = msg.get("op"), fastlane.Intent
        if (d := self.actions.music_speaker()) is None:
            return
        if op == "queue":   # what's next, looked up when the soundbar is up close
            r = await self.actions.music_queue(d.id) if d.search else fail("")
            await self._send(c, {"t": "queue", "id": d.id, **(r.card if r.ok and r.card else {"now": "", "next": ""})})
        elif op == "shuffle":
            await self.press(c, F("shuffle_repeat", {"shuffle": msg.get("on") is True}), target=d.id)
        elif op == "repeat" and msg.get("to") in ("off", "all", "one"):
            await self.press(c, F("shuffle_repeat", {"repeat": msg["to"]}), target=d.id)
        elif op == "like":
            await self.press(c, F("like", {}), target=d.id, say=True)

    async def alarm(self, c: Client, msg: dict) -> None:
        """The alarms beside the bed: set one, cancel one, and stop or snooze the one going off."""
        op, a = msg.get("op"), self.actions
        if op == "set":
            days = msg.get("days")
            r = a.set_alarm(str(msg.get("time", "")), days=[str(x) for x in days[:7]] if isinstance(days, list) else None)
        elif op == "cancel":
            r = a.drop_alarm(_whole(msg.get("id"), 0, 10**9))
        elif op in ("stop", "snooze"):
            async with self.act_lock:
                r = await a.stop_alarm(snooze=op == "snooze")
        else:
            return
        await self._send(c, {"t": "toast", "text": r.reply})
        await self.push_state()

    async def set_private(self, on: bool) -> None:
        """Private mode, switched on his phone: at once, the wall has nothing about him on it."""
        if on == self.private_on:
            return
        self.private_on = on
        self.mem.set("private_mode", "1" if on else "")
        if on:
            for w in [w for w in self.clients if in_room(w.kind) and w.kind != "voice"]:
                w.chat = DEFAULT_CHAT
                await self._send(w, self.history(w, DEFAULT_CHAT))   # whatever chat was open there goes too
        await self.push_state()
        await self.push_chats()

    # ---------- moving a screen, because he asked ----------
    def _screens(self, kind: str) -> list[Client]:
        """The screens in front of him: his phone if he's on it, otherwise the wall."""
        return [x for x in self.clients if x.kind == ("phone" if kind == "phone" else "wall") and x.places]

    def places(self) -> dict[str, str]:
        """Where the screen he's asking from can go: id -> name. Only what's really there; empty if it can't move."""
        out: dict[str, str] = {}
        for x in self._screens(self.actions.asker[0]):
            out |= x.places
        return out

    async def go(self, where: str) -> Result:
        """Show him something: the dashboard, the room, or one thing in it. The screen moving is the answer, so it's silent."""
        places = self.places()
        if where not in places:
            return fail(f"That isn't on the screen. What is: {', '.join(places.values())}." if places else "There's no screen here to move.")
        for x in self._screens(self.actions.asker[0]):
            await self._send(x, {"t": "view", "to": where})
        return Result("", ["Claude"], actions=[{"r": f"Showed him this on the screen: {places[where]}.", "ok": True, "silent": True}])

    def shown(self, c: Client, chat: int, typed: bool, room: list[Client]):
        """Sends what a step of an answer really brought back to the screen it's for: which device or service it was, and
        the facts it gave, so what he asked about can appear beside Sterling. Nothing that failed, and nothing made up."""
        async def tell(r: Result) -> None:
            if not r.ok:
                return
            for x in self._viewers(c, chat) + room:
                hide = self.private_on and in_room(x.kind) and r.card and r.card["kind"] not in ("weather", "queue")
                await self._send(x, {"t": "shown", "chat": chat, "typed": typed, "labels": r.route, "card": card_for(x.kind, r.card) if r.card and not hide else None})
        return tell

    async def press(self, c: Client, intent: fastlane.Intent, target: str | None = None, say: bool = False) -> None:
        """A button, tile or slider on a screen: do it and show the result. It isn't a message: nothing goes in
        the chat or Sterling's conversation memory, nothing is said, and no phrase is shown. Only a failure gets
        a line on that screen, so George knows it didn't work (or, with say, one whose result shows nowhere else)."""
        async with self.act_lock:
            self.actions.asker = (c.kind, False, False)
            result = await self.run(intent, target)
            await self._send(c, {"t": "route", "labels": result.route})
            if not result.ok:
                await self._send(c, {"t": "msg", "role": "sterling", "text": result.reply, "chips": [], "speak": False})
            elif intent.name == "music":
                await self.to("wall", {"t": "music", "text": music_caption(intent.args["action"], result.route[1:])})
            elif say:
                await self._send(c, {"t": "toast", "text": result.reply})
            if self.voice_mode == "idle" and not self.turns:   # it mustn't cut short what Sterling is saying
                await self._send(c, {"t": "mode", "mode": "idle"})
            if "Memory" in result.route:
                await self.push_memory()
            await self.push_state()
        if c.kind == "wall":
            self.proactive.seen("at the wall screen")

    def _intent(self, text: str, private: bool) -> fastlane.Intent | None:
        """The fixed command in `text`, if it is one that can be carried out; otherwise None: Claude answers."""
        intent = fastlane.parse(text, speakers={d.name: d.id for d in self.home.room.of("media")})
        if intent is None and (m := self.actions.modes.find(text)):
            return fastlane.Intent("mode", {"id": m["id"]})
        ringing = self.actions.alarm_ringing()
        if intent and ringing and intent.name == "music" and intent.args.get("bare"):
            intent = fastlane.Intent("alarm", {"action": "stop"})   # "stop" while the alarm goes off
        elif intent and intent.name == "alarm" and not ringing:
            intent = None   # Claude answers (he may mean cancel one)
        elif intent and intent.name == "show":
            return intent if intent.args["what"] in self.places() else None   # nothing like that on this screen: Claude answers
        if intent and not self.actions.connected(intent.name):
            if not private:  # remembered in the phone inbox as something George wanted
                self.mem.add_missed(text)
            intent = None   # Claude answers instead, knowing what is and isn't there
        elif intent and intent.args.pop("bare", False) and not any(d.playing for d in self.home.room.of("media")):
            intent = None   # "stop" with nothing playing isn't about the music
        return intent

    async def say(self, c: Client, text: str, private: bool = False, intent: fastlane.Intent | None = None,
                  target: str | None = None, chat: int = DEFAULT_CHAT, typed: bool = False) -> None:
        """A message from George. typed: in a chat he reads (the phone, or the wall's Chats screen), so nothing is spoken."""
        text = text.strip()
        if not text:
            return
        typed = typed or c.kind == "phone"
        if c.kind == "voice":
            chat = DEFAULT_CHAT   # "Hey Sterling" always carries on in the default chat
        if not self._chat_ok(c, chat):
            await self._send(c, {"t": "toast", "text": "That chat has been deleted. Start a new one or pick another."})
            await self._send(c, self.chats_state(c))
            return
        private = private or self.mem.chat_private(chat)   # a chat that began private stays private, whatever the switch says now
        if c.kind == "voice" and self.journal.jabra and intent is None:
            j = fastlane.parse(text)
            if not (j and j.name == "journal"):   # an entry is being dictated: written down, not answered
                if self.journal.add(text):
                    await self.push_state()
                return
        self.actions.asker = (c.kind, private, False)   # which screen "show me" would move
        intent = intent or self._intent(text, private)
        t = self.turns.get(chat)
        if intent is None and t is not None and t.open and t.kind == c.kind != "voice" and t.private == private:
            # He's added something to the reply being worked on: it's taken in at the next step.
            self.mem.log(c.kind, "user", text, private, kind="steer", chat=chat)
            t.inbox.append(text)
            for x in self._viewers(c, chat):
                await self._send(x, {"t": "msg", "role": "user", "text": text, "chat": chat, "typed": typed, "added": True})
            return
        lock = self.act_lock if intent else self.locks.setdefault(chat, asyncio.Lock())
        async with lock:
            turn = None
            if intent is None:
                turn = self.turns[chat] = Turn(chat, c.kind, private)
            try:
                result = await self._answer(c, text, private, intent, target, chat, typed, turn)
            finally:
                if turn is not None:
                    self.turns.pop(chat, None)
                    for x in self._viewers(c, chat):
                        await self._send(x, {"t": "busy", "chat": chat, "on": False})
        if "Memory" in result.route:
            await self.push_memory()
        await self.push_state()
        await self.push_chats()   # its title and date
        if c.kind in ("wall", "voice"):
            self.proactive.seen("spoke to Sterling" if c.kind == "voice" else "at the wall screen")

    async def _answer(self, c: Client, text: str, private: bool, intent, target, chat: int, typed: bool, turn: Turn | None) -> Result:
        self.actions.asker = (c.kind, private, c.kind in ("wall", "voice") and not typed)
        mirror = c.kind == "phone" and not private and not self.private_on
        walls = [w for w in self.clients if w.kind == "wall"]
        voices = [v for v in self.clients if v.kind == "voice"]
        # Spoken to the room: the walls show it as their own question and the voice service answers aloud.
        room = walls if c.kind == "voice" else []
        self.mem.log(c.kind, "user", text, private, chat=chat)
        t = self.turns.get(chat)   # a command typed while that screen is showing another answer: the answer keeps its place
        aside = {"aside": True} if turn is None and t is not None and c.kind != "voice" and in_room(t.kind) == in_room(c.kind) else {}
        for x in self._viewers(c, chat) + room:
            await self._send(x, {"t": "msg", "role": "user", "text": text, "chat": chat, "typed": typed, **aside})
        if mirror:
            await self.to("wall", {"t": "convo", "from": "phone", "q": text})
        audience, shown = [c] + (walls if mirror else room), self.shown(c, chat, typed, room)
        if turn is not None:
            for x in audience:
                await self._send(x, {"t": "mode", "mode": "thinking"})
            for x in self._viewers(c, chat):
                await self._send(x, {"t": "busy", "chat": chat, "on": True, "steps": [], "text": ""})

            async def on_step(label: str) -> None:
                turn.steps.append(label)
                for x in self._viewers(c, chat) + room:
                    await self._send(x, {"t": "step", "chat": chat, "text": label})

            async def on_added() -> None:   # the rest of the reply goes under what he added
                for x in self._viewers(c, chat):
                    await self._send(x, {"t": "split", "chat": chat})
            turn.on_added, turn.on_result = on_added, shown
            # Anyone (or a TV) can talk to the room, so spoken requests never propose upgrades.
            turn.task = asyncio.create_task(self.brain.respond(
                text, from_george=c.kind != "voice", device="chat" if typed else c.kind, chat=chat, turn=turn, on_step=on_step,
                on_text=self._streamer(c, text, room, mirror, chat, typed, turn)))
            try:
                if turn.stopped:
                    turn.task.cancel()
                result = await turn.task
            except asyncio.CancelledError:
                if not turn.stopped:
                    raise
                sofar = strip_records(turn.text)
                result = Result(f"{sofar}\n\n(Stopped.)" if sofar else "Stopped.", ["Claude"], changed=bool(turn.acts), actions=turn.acts)
        else:
            result = await self.run(intent, target)
            await shown(result)
            if result.kind == "chat":  # a command Sterling carried out (or tried to): Claude sees it later
                result.kind, result.actions = "fast", result.actions or [{"r": result.reply, "ok": result.ok}]
        chips = (["Fast lane"] if intent else []) + [r for r in result.route if r != "Claude" or not intent]

        for x in audience:
            await self._send(x, {"t": "route", "labels": result.route})
        self.mem.log("sterling", "sterling", result.reply, private, kind=result.kind, actions=result.actions, chat=chat)
        for a in result.actions or []:   # what failed is kept, so upgrade ideas go after the causes (in a private chat, only which tool)
            if not a.get("ok", True) and a.get("r"):
                what = f"{a.get('tool') or (intent.name if intent else 'A tool')} failed in a private chat" if private else a["r"]
                self.mem.add_failure("failed", what, "" if private else text)
        # Who speaks the answer: the voice service if it is connected, otherwise the wall's browser. Typed chats are only read.
        out = {"t": "msg", "role": "sterling", "text": result.reply, "chips": chips, "chat": chat, "typed": typed, "quick": turn is None, **aside}
        if turn is not None and turn.cut is not None:   # he added something part-way: only what's been said since goes below it
            out["tail"] = strip_records(turn.text[turn.cut:]) or result.reply
        for x in self._viewers(c, chat):
            await self._send(x, {**out, "speak": x is c and not typed and (c.kind == "voice" or (c.kind == "wall" and not voices))})
        for w in room:
            await self._send(w, {**out, "speak": False})
        if c.kind == "wall" and not typed:
            for v in voices[:1]:
                await self._send(v, {"t": "speak", "text": result.reply})
        if mirror:
            await self.to("wall", {"t": "convo", "from": "phone", "q": text, "a": result.reply})
        if intent and intent.name == "music" and result.ok and not private:
            await self.to("wall", {"t": "music", "text": music_caption(intent.args["action"], result.route[1:])})
        if not any(t is not turn for t in self.turns.values()):   # another chat may still be thinking
            for x in audience:   # the voice service may be part-way through saying it: then the wall is told when it's done
                if self.voice_mode == "idle" or not in_room(x.kind):
                    await self._send(x, {"t": "mode", "mode": "idle"})
        return result

    def _streamer(self, c: Client, q: str, room: list[Client], mirror: bool, chat: int, typed: bool, turn: Turn):
        """Sends each piece of Claude's reply as it's written: to the device that asked (and the walls showing
        a spoken question), and as the growing answer on the wall's phone card when a phone chat is mirrored."""
        sent = [0.0]
        async def on_text(piece: str) -> None:
            turn.text += piece
            for x in self._viewers(c, chat) + room:
                await self._send(x, {"t": "delta", "text": piece, "chat": chat, "typed": typed})
            if mirror and time.monotonic() - sent[0] > 0.3:
                sent[0] = time.monotonic()
                await self.to("wall", {"t": "convo", "from": "phone", "q": q, "a": turn.text.strip() + " …"})
        return on_text

    async def run(self, intent: fastlane.Intent, target: str | None = None) -> Result:
        return await self.actions.patiently(self._run(intent, target), background=True)

    async def _run(self, intent: fastlane.Intent, target: str | None = None) -> Result:
        a, n = intent.args, intent.name
        if n == "lights":
            return await self.actions.lights(a["on"], a.get("brightness"), target=target, rgb=a.get("rgb"), kelvin=a.get("kelvin"))
        if n == "show":
            return await self.go(a["what"])
        if n == "shuffle_repeat":
            return await self.actions.shuffle_repeat(a.get("shuffle"), a.get("repeat"), target=target)
        if n == "like":
            return await self.actions.like_song(target=target)
        if n == "heating":
            return await self.actions.heating(a.get("temp"), a.get("delta"), target=target)
        if n == "music":
            return await self.actions.music(a["action"], target=target or a.get("target"))
        if n == "jabra":
            return await self.actions.jabra_mic(a["muted"])
        if n == "voice_volume":
            return await self.actions.set_voice_volume(a["percent"])
        if n == "set_volume":
            return await self.actions.set_volume(a["percent"], target=target)
        if n == "alarm":
            return await self.actions.stop_alarm(snooze=a["action"] == "snooze")
        if n == "sophie":
            return await self.actions.sophie()
        if n == "mode":
            m = self.actions.modes.get(a["id"])
            return await self.brain.run_mode(m) if m else fail("That mode isn't there any more.")
        if n == "journal":
            # Started by voice or on the wall: the Jabra writes it down (if the voice service is there).
            return await self.journal_cmd(a["action"], jabra=self.actions.asker[0] in ("voice", "wall") and self.voice_on())
        return Result("Not sure what you meant.", [])

    # ---------- the work journal ----------
    async def journal_cmd(self, action: str, jabra: bool = False) -> Result:
        """Start or end an entry (said, typed, or the section's buttons). The voice service is told whether to write
        down everything it hears; a saved entry goes into the recall index at once."""
        if action == "start":
            r = self.journal.start(jabra)
        elif action == "discard":
            r = self.journal.discard()
        else:
            r, jid = await self.journal.end()
            if jid is not None:
                await self.journal_saved(jid)
        await self._to_voice({"t": "journal", "on": self.journal.jabra})
        return r

    async def journal_saved(self, jid: int) -> None:
        """An entry is new or has been changed: the Journal views show it, and the recall index takes it in."""
        await self.to("wall", {"t": "journal_saved", "id": jid})
        await self.to("phone", {"t": "journal_saved", "id": jid})
        if self.recall is not None:
            async def index():
                try:
                    await asyncio.to_thread(self.recall.sync, ("journal",), False)
                except Exception:
                    log.exception("recall index of the journal failed")
            self._background(index())

    async def journal_op(self, c: Client, msg: dict) -> None:
        """The Work journal section on the wall and the phone: start, add to, end or throw away an entry;
        list past entries (by keyword and/or date) and open one."""
        op = msg.get("op")
        if op in ("start", "end", "discard"):
            r = await self.journal_cmd(op, jabra=op == "start" and c.kind == "wall" and self.voice_on())
            await self._send(c, {"t": "toast", "text": r.reply})
            await self.push_state()
        elif op == "add":
            if not self.journal.add(str(msg.get("text", ""))[:20000]):
                await self._send(c, {"t": "toast", "text": "Start a journal entry first." if not self.journal.active else "That wasn't added."})
            await self.push_state()
        elif op == "list":
            q, day = str(msg.get("q", ""))[:200], str(msg.get("day", ""))[:10]
            await self._send(c, {"t": "journal_list", "q": q, "day": day, "entries": self.journal.list(q, day)})
        elif op == "open":
            try:
                e = self.journal.get(int(msg.get("id") or 0))
            except (TypeError, ValueError):
                e = None
            await self._send(c, {"t": "journal_entry", "entry": e} if e else {"t": "toast", "text": "That entry isn't there any more."})

    async def approve(self, c: Client, aid: int, ok: bool) -> None:
        """George's tap. One that's kept to his phone can only be answered there, and what comes of it stays there."""
        item = self.mem.resolve_approval(aid, ok, **screen(c.kind))
        if not item:
            return
        kept = item["private"] or item["quiet"]
        if ok:
            result = await self.actions.patiently(self.actions.run_approved(item["action"], aid, item["private"], item["quiet"]), background=True)
            await self.tell({"t": "route", "labels": ["Claude"] + result.route}, kept)
            text = result.reply
            if not result.ok and item["action"].get("kind") == "email":   # not lost: he can approve it again
                self.mem.reopen_approval(aid)
                text += " It's back in your approvals."
        else:
            self.actions.keep_rejected(item)
            text = f"Cancelled: {item['title']}."
        self.mem.log("sterling", "sterling", text, kept, kind="notice")
        await self._send(c, {"t": "msg", "role": "sterling", "text": text, "chips": ["Approvals"]})
        await self.push_state()

    # ---------- jobs for Claude Code ----------
    async def job(self, c: Client, jid: str, op: str) -> None:
        j = self.jobs.get(jid)
        if j is None:
            await self._send(c, {"t": "toast", "text": "That job isn't there any more."})
        elif op == "stop":
            self.jobs.stop(jid)
            await self.push_state()
        else:
            await self._send(c, {"t": "job_report", "id": jid, "title": j.get("title", ""), "text": j.get("report", ""),
                                 "files": j.get("files", []), "folder": j.get("folder", "")})

    async def check_jobs(self) -> bool:
        """Tell him about each job that finished, once, the way upgrades are."""
        jobs = self.jobs.jobs()
        for j in reversed(jobs):
            if j["status"] in JOB_FINISHED and not self.mem.announced(j["id"], j["status"]):
                self.mem.mark_announced(j["id"], j["status"])
                text, kept = self.jobs.describe(j), bool(j.get("private") or j.get("quiet"))
                self.mem.log("sterling", "sterling", text, kept, kind="notice")
                await self.tell({"t": "upgrade", "status": j["status"], "title": j.get("title", ""), "text": text}, kept or self.night())
                await self._notify(text)
        seen = [(j["id"], j["status"], j.get("updated")) for j in jobs]
        moved, self._jobs_seen = self._jobs_seen is not None and seen != self._jobs_seen, seen
        return moved

    # ---------- plans, and Sterling's own upgrades ----------
    def check_plans(self, now: dt.datetime | None = None) -> bool:
        now = now or dt.datetime.now().astimezone()
        run, missed = self.plans.due(now, self.home.room, self.home.states)
        for p in run:
            self._background(self.run_plan(p, now))
        for p in missed:
            self._background(self._plan_said(p, f"I was off at the time, so this plan didn't happen: {p['name']}.", push=True))
        return bool(run or missed)

    async def run_plan(self, p: dict, now: dt.datetime) -> None:
        """Do a plan, with no more power than a spoken request: nobody is there to say yes. What comes of it goes to his phone,
        and is said in the room only if he asked for that."""
        private, aloud = bool(p.get("private")), bool(p.get("aloud")) and not p.get("private") and not self.private_on
        self.actions.asker = ("voice" if aloud else "phone", private, aloud)
        said, failed = [], []
        try:
            if p.get("task"):
                if not self.plans.spend(now.date().isoformat()):
                    failed.append("I've done as many plans that need thinking as I may in a day")
                else:
                    r = await self.brain.respond(f"(A plan George made earlier, \"{p['name']}\", is due now. He isn't talking to you: do it, and write only what "
                                                 f"he should hear about it, or nothing if there's nothing to say.)\n{p['task']}", from_george=False,
                                                 device="voice" if aloud else "phone", fresh=True)
                    (failed if r.kind == "error" else said).append(r.reply)
            for step in p.get("steps") or []:
                if step["tool"] == "say":
                    said.append(str(step["args"].get("text") or "")[:1000])
                    continue
                r = await self.brain.carry_out(step)
                if not r.ok:
                    failed.append(r.reply)
        except Exception:
            log.exception("plan %s failed", p["id"])
            failed.append("something went wrong")
        text = " ".join(x for x in said if x)
        if failed:
            text = f"{text} Your plan \"{p['name']}\" didn't fully work: {'; '.join(x.rstrip('.') for x in failed)}.".strip()
            self.mem.add_failure("failed", "A private plan didn't fully work" if private else text[:400])
        if text:
            await self._plan_said(p, text, push=True, aloud=aloud)
        else:
            await self._plan_said(p, f"Done: {p['name']}.")
        await self.push_state()

    async def _plan_said(self, p: dict, text: str, push: bool = False, aloud: bool = False) -> None:
        kept = bool(p.get("private") or p.get("quiet") or self.actions.marks(text)["quiet"])
        self.mem.log("sterling", "sterling", text, kept, kind="notice")
        await self.to("phone", {"t": "proactive", "label": "Plan", "text": text, "route": ["Plans"], "speak": False})
        if aloud and not await self._to_voice({"t": "speak", "text": text}):
            await self.to("wall", {"t": "proactive", "label": "Plan", "text": text, "route": ["Plans"], "speak": True})
        if push:
            await self._notify(text)

    async def check_own_upgrade(self, now: float | None = None) -> bool:
        """One of its own upgrade ideas a day, if George's setting is "own": built when nobody is about, as the tests slow Sterling
        down, and never close to an alarm. It only takes ideas that were thought up anyway, so it costs no extra API money."""
        now = time.time() if now is None else now
        a = self.actions
        if now < self._own_next or a.self_upgrades() != "own" or not self.ideas.available:
            return False
        self._own_next = now + OWN_EVERY
        local = dt.datetime.fromtimestamp(now).astimezone()
        busy = any(j["status"] in UPGRADE_ACTIVE for j in self.upgrades.jobs()) or any(j["status"] not in JOB_FINISHED for j in self.jobs.jobs())
        recent = [m["ts"] for m in self.mem.recent(20) if m["role"] == "user"]
        if busy or self.turns or self.private_on or a.alarm_ringing() or (recent and now - max(recent) < OWN_QUIET) \
                or any(abs((a._next_ring(x, local) - local).total_seconds()) < 3600 for x in a.alarms()):
            return False
        a.asker = ("phone", False, False)
        for idea in self.ideas.list():
            if a.similar_upgrades(idea["title"], idea["details"]) or not a._alone("own", f"{idea['title']}\n{idea['details']}"):
                continue
            r = a.request_change(idea["title"], idea["details"], by="own")
            if not r.ok:
                continue
            self.mem.take_idea(idea["id"])
            text = f"I'm building an upgrade I thought of: \"{idea['title']}\". {idea['why']}"
            self.mem.log("sterling", "sterling", text, False, kind="notice")
            await self.to("phone", {"t": "proactive", "label": "Upgrade", "text": text, "route": ["Claude Code"], "speak": False})
            return True
        return False

    # ---------- upgrade ideas ----------
    def think_up_ideas(self, c: Client | None = None) -> None:
        """Generate ideas in the background; the phone sees them when they're ready."""
        if self.ideas.busy or not self.ideas.available:
            return
        refused = self.ideas.begin()   # now, so it's shown straight away
        async def go():
            r = refused if refused is not None else await self.ideas.run()
            if c is not None and not r.ok:
                await self._send(c, {"t": "toast", "text": r.reply})
            await self.push_state()
        self._background(go())

    async def idea(self, c: Client, iid: int, action: str) -> None:
        if action == "propose":
            r = self.ideas.propose(iid)
            await self._send(c, {"t": "toast", "text": r.reply})
        elif action == "dismiss":
            self.ideas.dismiss(iid)
        await self.push_state()

    # ---------- background ----------
    async def tick(self) -> None:
        """One pass of the background loop: refresh the room, alerts, reminders, night mode."""
        before = self.home.room.to_dict()
        await self.home.refresh()
        changed = self.home.room.to_dict() != before
        if self.actions.ducked and self.voice_mode == "idle":   # left down by a restart, or Home Assistant didn't answer
            await self.make_room()
        labels = self.actions.music_labels()
        if labels != self._labels_seen:  # a speaker's "Last sent" label aged a minute or cleared
            self._labels_seen = labels
            changed = True

        for d in self.home.room.of("heating"):
            cur = d.current
            if cur is not None and cur < self.s.alert_min_temp and d.id not in self._alerted:
                self._alerted.add(d.id)
                text = f"{d.name} has dropped to {cur:g}°."
                await self.everyone({"t": "alert", "label": d.name, "device": d.id, "text": text})
                await self._notify(text)
            elif cur is not None and cur >= self.s.alert_min_temp + 0.5:
                self._alerted.discard(d.id)

        for r in self.mem.due_reminders():
            self.mem.mark_notified(r["id"])
            await self.tell({"t": "reminder", "text": r["text"]}, kept=r["private"] or r["quiet"])
            await self._notify(f"Reminder: {r['text']}")
            changed = True

        if await self.check_upgrades():
            changed = True
        if await self.check_jobs():
            changed = True

        if self.check_plans():
            changed = True
        if await self.check_own_upgrade():
            changed = True

        if (job := self.ideas.job()) != self._ideas_seen:   # e.g. he asked for ideas in a chat
            self._ideas_seen = job
            changed = True

        await self.check_health()

        if await self.check_wake():
            changed = True

        if await self.check_alarms():
            changed = True
        await self.tell_alarms_back()

        if await self.actions.check_sleep_timer():
            changed = True

        if self.check_screen():
            changed = True

        if (rev := room_rev(self.s.data_dir / "room")) != self.room_rev:   # his room was changed: the screens load it again
            self.room_rev = rev
            changed = True

        if await self.check_away():
            changed = True

        if await self.check_bed():
            changed = True

        if self._watching is None or self._watching.done():   # in the background: slow music mustn't hold up reminders
            self._watching = asyncio.create_task(self._watch_music())

        try:
            await self.proactive.tick()
        except Exception:
            log.exception("proactive tick failed")

        if time.monotonic() >= self._feeds_next:
            self._feeds_next = time.monotonic() + FEEDS_EVERY
            self._background(self.refresh_feeds())

        if self.recall is not None and time.monotonic() >= self._recall_next:
            self._recall_next = time.monotonic() + RECALL_EVERY
            async def index():
                try:
                    await asyncio.to_thread(self.recall.sync)
                except Exception:
                    log.exception("recall index failed; trying again in an hour")
                    self._recall_next = time.monotonic() + 3600
            self._background(index())

        if self.memory_pass.due():
            async def remember():
                out = await self.memory_pass.run()
                if out.get("facts") or out.get("rules"):
                    await self.push_memory()
            self._background(remember())

        auto = is_night(dt.datetime.now(), self.s.night_start, self.s.night_end)
        if self._night_last is not None and auto != self._night_last:
            self.night_override = None  # a manual toggle lasts until the next switchover
            changed = True
        self._night_last = auto

        if changed:
            await self.push_state()

    async def check_upgrades(self) -> bool:
        """Announce each upgrade that finished (done, failed, rolled back, blocked), once.
        Same routing as reminders: phones and a phone notification; the wall too, except at night or if it's kept to his phone."""
        jobs = self.upgrades.jobs()
        for j in reversed(jobs):  # oldest first
            if j["status"] in FINISHED and not self.mem.announced(j["id"], j["status"]):
                self.mem.mark_announced(j["id"], j["status"])
                text, kept = self.upgrades.describe(j), bool(j.get("private") or j.get("quiet"))
                if j.get("needs_tap"):   # built without his tap, but it goes near a safety rule: now it's his to decide
                    why = str(j.get("reason") or "")
                    self.mem.add_approval(f"Upgrade: {j['title']}", f"{j.get('details', '')}\n\nWhy it needs your tap: {why}",
                                          {"kind": "upgrade", "title": j["title"], "details": j.get("details", "")})
                    text = f"Upgrade \"{j['title']}\" needs your tap before it's built: {why.rstrip('.')}. It's in your inbox."
                self.mem.log("sterling", "sterling", text, kept, kind="notice")
                await self.tell({"t": "upgrade", "status": j["status"], "title": j.get("title", ""), "text": text}, kept or self.night())
                await self._notify(text)
        seen = [(j["id"], j["status"], j.get("updated")) for j in jobs]
        moved = self._upgrades_seen is not None and seen != self._upgrades_seen
        self._upgrades_seen = seen
        return moved

    async def check_wake(self, now: dt.datetime | None = None) -> bool:
        """The wake-up light, once per alarm: when the alarm on George's phone goes off (or, without that sensor
        in Home Assistant, at his fixed wake time), the lights fade up. Not if his phone says he's out."""
        now = now or dt.datetime.now().astimezone()
        room = self.home.room
        times = []
        if getattr(room, "alarm_entity", ""):
            try:
                t = dt.datetime.fromisoformat(room.next_alarm) if room.next_alarm else None
                t = t if t is None or t.tzinfo else t.astimezone()
            except ValueError:
                t = None
            # The phone moves the sensor on to the next alarm as this one rings, so the one seen last time counts too.
            times, self._alarm_seen = [x for x in (self._alarm_seen, t) if x], t
        elif fixed := self.mem.get("wake_time", ""):
            times = [now.replace(hour=_hm(fixed).hour, minute=_hm(fixed).minute, second=0, microsecond=0)]
        for t in times:
            key = t.isoformat()
            if t <= now < t + dt.timedelta(seconds=WAKE_WINDOW) and self.mem.get("wake_done", "") != key:
                self.mem.set("wake_done", key)
                if getattr(room, "presence", "") == "away" or not room.of("light"):
                    return False
                r = await self.actions.wake_light()
                if not r.ok:
                    log.warning("wake-up light: %s", r.reply)
                return r.ok
        return False

    async def check_alarms(self, now: dt.datetime | None = None) -> bool:
        """Sterling's own alarms (set by chat): lights fade up and the music plays, getting louder until George
        says stop or snooze. Even if his phone says he's out: one bad GPS reading mustn't make him late."""
        now = now or dt.datetime.now().astimezone()
        due = self.actions.due_alarms(now)
        if not due:
            return False
        r = await self.actions.ring_alarm(due[0])
        if not r.ok:
            log.warning("alarm: nothing came on")
            self.mem.add_alarm_history("nothing came on", self.actions._alarm_named(due[0]), "the light and the music both failed")
        await self.everyone({"t": "reminder", "text": f"Alarm, {now:%H:%M}. Say stop or snooze.", "ring": True})
        self._background(self.actions.ramp_alarm())
        return True

    async def tell_alarms_back(self) -> None:
        """Alarms that had gone missing were put back at startup: the wall says so once, when it has reconnected and it isn't
        night or private mode. His phone's inbox has it already."""
        text = self.actions.alarms_back
        if text and not self.night() and not self.private_on and any(c.kind == "wall" for c in self.clients):
            self.actions.alarms_back = ""
            await self.to("wall", {"t": "proactive", "label": "Alarm", "text": text, "route": ["Alarm"], "speak": False})

    async def check_health(self, now: float | None = None) -> None:
        """Every HEALTH_EVERY seconds, asks the host helper how Sterling's services are. A service that has
        restarted HEALTH_RESTARTS or more times since the last look is crash-looping; one that isn't up has stopped.
        Either gets one phone notification, and one more only after it has been healthy again. Silent without the
        helper. (Tailscale restarted about 5,700 times over six days in Dec 2026 and nothing said so.)"""
        now = time.time() if now is None else now
        if now - self._health_at < HEALTH_EVERY or not self.actions.host.available:
            return
        self._health_at = now
        r = await self.actions.host.ask("status")
        if not r.get("ok"):
            return
        restarts, services = r.get("restarts") or {}, r.get("services") or {}
        bad = {}
        for name, status in services.items():
            st = str(status).lower()
            before, count = self._restarts_seen.get(name), restarts.get(name)
            if count is not None and before is not None and count - before >= HEALTH_RESTARTS:
                bad[name] = f"{name} keeps restarting ({count - before} times in the last {round(HEALTH_EVERY / 60)} minutes)"
            elif st != "not created" and not st.startswith(("up", "active", "running")):
                bad[name] = f"{name} isn't running ({status})"
            if count is not None:
                self._restarts_seen[name] = count
        for name, text in bad.items():
            if name not in self._unhealthy:
                log.warning("health: %s", text)
                await self._notify(f"{text}. Ask me to restart it, or check it on the mini PC.")
        self._unhealthy = set(bad)

    def check_screen(self, now: float | None = None) -> bool:
        """The wall screen goes dark once George's phone has said he's away for AWAY_AFTER, and back to normal when
        it stops saying so. Same setting as the lights, but whatever the lights are doing. True if it changed."""
        now = time.time() if now is None else now
        if getattr(self.home.room, "presence", "") != "away" or not self.actions.away_light():
            self._out_since = None   # an unknown location counts as neither, as in check_away
        elif self._out_since is None:
            self._out_since = now
        before, self.screen_away = self.screen_away, self._out_since is not None and now - self._out_since >= AWAY_AFTER
        return self.screen_away != before

    async def _each_light(self, lights: list, w: dict, goes: int, change) -> bool:
        """change(light) for every light, whatever happens to the others. True once each has worked or had that many goes;
        until then, call it again next tick for the rest. w: the plan it's part of; w["ok"] is the ids that worked."""
        for d in lights:
            if d.id in w["ok"] or w["tries"].get(d.id, 0) >= goes:
                continue
            w["commands"] += 1
            r = await change(d)
            if r.ok:
                w["ok"].append(d.id)
            else:
                w["tries"][d.id] = w["tries"].get(d.id, 0) + 1
                log.warning("%s: %s", d.name, r.reply)
        return all(d.id in w["ok"] or w["tries"].get(d.id, 0) >= goes for d in lights)

    async def check_away(self, now: float | None = None) -> bool:
        """Lights left on when George goes out: dimmed once his phone has said he's away for AWAY_AFTER, then off.
        Once per trip, never on again by itself, and not at all if a light was changed since he left."""
        now = time.time() if now is None else now
        room, a = self.home.room, self.actions
        lights, presence = room.of("light"), getattr(room, "presence", "")
        if (note := a.away_note()) and any(d.on and d.id in note["ids"] for d in lights):
            self.mem.set("away_note", "")   # on again: the note on its tile is out of date
        if presence == "home":
            if self.mem.get("away_done", ""):
                self.mem.set("away_done", "")
            if self._away and (dim := [d for d in lights if d.on and d.id in self._away["dimmed"]]):
                await self._tell_away(f"I dimmed {names(dim)} because your phone said you were out, and stopped there when you got back.", dim)
        if presence != "away" or not a.away_light() or self.mem.get("away_done", ""):
            self._away = None   # an unknown location counts as neither: the wait starts again
            return False
        if self._away is None:
            self._away = {"since": now, "commands": a.light_commands, "levels": {d.id: d.brightness for d in lights}, "dimmed": [], "ok": [], "tries": {}, "off": []}
            return False
        w = self._away
        if now - w["since"] < (AWAY_OFF if w["dimmed"] else AWAY_AFTER) or a.alarm_ringing():
            return False
        on = [d for d in lights if (d.on or d.id in w["off"]) and (not w["dimmed"] or d.id in w["dimmed"])]
        # A command through Sterling, or a light now brighter than it was (the bulb's own app, a wall switch): someone wants it.
        if not any(d.on for d in on) and not w["off"] or a.light_commands != w["commands"] \
                or any(d.on and d.brightness > w["levels"].get(d.id, 0) + 5 for d in on):
            self.mem.set("away_done", "1")
            self._away = None
            return False
        if w["dimmed"]:
            w["off"] = [d.id for d in on]   # these are being turned off, so one that's off already is one of them, not a change
        if not await self._each_light(on, w, OFF_TRIES if w["dimmed"] else DIM_TRIES, lambda d: a.lights(False, target=d.id) if w["dimmed"] else
                                      a.lights(True, min(d.brightness, AWAY_DIM), target=d.id, transition=AWAY_FADE)):
            return bool(w["ok"])   # the rest are tried again next tick
        if not w["dimmed"]:
            w["since"], w["dimmed"] = now, [d.id for d in on]
            w["levels"] = {d.id: AWAY_DIM if d.dims and d.id in w["ok"] else 100 for d in on}
            w["ok"], w["tries"] = [], {}
            return True
        missed = [d for d in on if d.id not in w["ok"]]
        on = [d for d in on if d.id in w["ok"]]
        self.mem.set("away_done", "1")   # kept through a restart, so a light he turns on from afar stays on
        self._away = None
        if on:
            self.mem.set("away_note", json.dumps({"ids": [d.id for d in on], "text": f"Turned off at {dt.datetime.now():%H:%M}, you were out"}))
        said = [f"You've been out for over 10 minutes, so I dimmed {names(on)} and then turned {'it' if len(on) == 1 else 'them'} off."] if on else []
        said += [f"I couldn't turn {names(missed)} off while you were out: no answer from {'it' if len(missed) == 1 else 'them'}."] if missed else []
        await self._tell_away(" ".join(said), on + missed)
        return True

    async def check_bed(self, now: dt.datetime | None = None) -> bool:
        """Bedtime: at night, when the Sleep Focus comes on on George's phone, the lights dim, then go off.
        Once a night. Not while music plays (he isn't settling down yet), and any light command in between cancels it."""
        now = now or dt.datetime.now()
        room, a = self.home.room, self.actions
        phone = getattr(room, "phone", {})
        before = self._phone_seen
        self._phone_seen = before | {k: phone[k] for k in ("sleep",) if k in phone}
        lights = [d for d in room.of("light") if d.on]
        if a.alarm_ringing() or not a.bed_light():
            self._bed = None
            return False
        if b := self._bed:
            if a.light_commands != b["commands"] or not lights:
                self._bed = None
                return False
            if now < b["off_at"]:
                return False
            if not await self._each_light([d for d in lights if d.id in b["ids"]], b, OFF_TRIES, lambda d: a.lights(False, target=d.id)):
                return bool(b["ok"])   # the rest are tried again next tick
            self._bed = None
            return True
        went = phone.get("sleep") and before.get("sleep") is False   # never charging: he plugs it in all the time
        night = str((now - dt.timedelta(hours=12)).date())   # one date for the whole night
        if not went or not is_night(now, self.s.night_start, self.s.night_end) or _hm(self.s.night_end) > now.time() >= BED_UNTIL \
                or getattr(room, "presence", "") == "away" or not lights or any(d.playing for d in room.of("media")) \
                or self.mem.get("bed_done", "") == night:
            return False
        dimmed = []
        for d in lights:   # one that doesn't answer doesn't keep the others on, and still gets turned off with them
            r = await a.lights(True, min(d.brightness or 100, AWAY_DIM), target=d.id, transition=AWAY_FADE)
            if r.ok:
                dimmed.append(d)
            else:
                log.warning("bedtime lights: %s", r.reply)
        self.mem.set("bed_done", night)
        self._bed = {"off_at": now + dt.timedelta(seconds=BED_OFF), "commands": a.light_commands, "ids": [d.id for d in lights], "ok": [], "tries": {}}
        text = (f"Dimming {names(dimmed)} for bed, and off in five minutes." if dimmed else f"I'll turn {names(lights)} off for bed in five minutes.") \
            + " Change the light if you're staying up."
        self.mem.log("sterling", "sterling", text, kind="notice")
        await self.to("phone", {"t": "proactive", "label": "Bedtime", "text": text, "route": [HA] + [d.name for d in lights], "speak": False})
        return True

    async def _tell_away(self, text: str, devs: list) -> None:
        """On the screens, never spoken; the wall only outside night hours (the light's tile says it too)."""
        self.mem.log("sterling", "sterling", text, kind="notice")
        msg = {"t": "proactive", "label": "Away", "text": text, "route": [HA] + [d.name for d in devs], "speak": False}
        await self.to("phone", msg)
        if not self.night():
            await self.to("wall", msg)

    async def _watch_music(self) -> None:
        try:
            await self.actions.note_playing()
            if await self.actions.watch_music():
                await self.push_state()
        except Exception:
            log.exception("watching the music failed")

    async def _music_late(self, text: str, asker: tuple) -> None:
        """Music George asked for (or anything, if Home Assistant was down) failed after he'd had his reply. Said once, where he
        asked: aloud only if he asked out loud or typed on the wall, and a private phone chat stays off the wall."""
        kind, private, aloud = asker
        label = HA if text.startswith(HA) else "Music"
        self.mem.log("sterling", "sterling", text, private, kind="notice")
        self.mem.add_failure("late", f"{label}: something asked for in a private chat failed after the reply" if private else text)
        msg = {"t": "proactive", "label": label, "text": text, "route": [HA], "speak": False}
        await self.to("phone", msg)
        if not private and (kind in ("wall", "voice") or not self.night()):
            await self.to("wall", msg)
        if aloud:
            await self._to_voice({"t": "speak", "text": text})
        await self.push_state()

    async def _notify(self, text: str) -> None:
        try:
            await self.home.notify(text)
        except Exception as e:
            log.warning("notify failed: %s", e)

    async def refresh_feeds(self) -> None:
        """The calendar, mail and weather panels. Each fails on its own: a broken one keeps its last list."""
        agenda, mail, forecast, hours = self.agenda, self.mail, self.forecast, self.hours
        g = self.actions.gmail
        google = g is not None and g.connected
        if google or self.home.room.calendar:
            evs = None
            if google:  # straight from Google, so Sterling's own edits show at once
                try:
                    now = dt.datetime.now().astimezone()
                    evs = await g.events(now.isoformat(), (now + dt.timedelta(days=3)).isoformat(), limit=AGENDA_ITEMS)
                except Exception as e:
                    log.warning("calendar panel: %s", e)
            if evs is None and self.home.room.calendar:  # Google not set up or failing (its sign-in lapses): Home Assistant's copy
                try:
                    evs = await self.home.events(3)
                except Exception as e:
                    log.warning("calendar panel: %s", e)
            if evs is not None:
                agenda = [{"summary": e["summary"], "start": e["start"], "all_day": e["all_day"]} for e in evs[:AGENDA_ITEMS]]
        if g is not None and g.connected:
            try:
                mail = [mail_item(m) for m in await g.search("in:inbox category:primary", MAIL_ITEMS)]
            except Exception as e:
                log.warning("mail panel: %s", e)
        if self.home.room.weather_entity:  # the same forecast as the weather_forecast tool
            try:
                forecast = await self.home.forecast()
            except Exception as e:
                log.warning("weather panel: %s", e)
            try:
                f = await self.home.forecast_hours()
                hours = f["hours"] if f["type"] == "hourly" else []   # half-days aren't the next few hours
            except Exception as e:
                log.warning("weather panel, hours: %s", e)
        status = g.status() if g is not None else ""
        if (agenda, mail, forecast, hours, status) != (self.agenda, self.mail, self.forecast, self.hours, self._mail_status):
            self.agenda, self.mail, self.forecast, self.hours, self._mail_status = agenda, mail, forecast, hours, status
            await self.push_state()

    async def run_forever(self, every: float = 10) -> None:
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("background tick failed")
            await asyncio.sleep(every)
