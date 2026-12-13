"""Everything Sterling can do to the room. Used by both the fast lane and Claude's tools.

Every device reply is built from the device's discovered name. Nothing here assumes a device exists:
if the room has none of a kind, the action says so and changes nothing.
"""
from __future__ import annotations

import datetime as dt
import time
from dataclasses import dataclass, field

from .home import HomeError

REMIND = ["Reminders", "Phone"]
CAL = ["Calendar"]
HA = "Home Assistant"
NONE_OF = {"light": "There's no light connected, so I can't do that.",
           "heating": "There's no heating connected, so I can't do that.",
           "media": "There's no speaker connected, so I can't do that."}
# Fixed-phrase commands and what each needs connected, with the fixed reply when it isn't.
NEEDS = {"lights": "light", "heating": "heating", "music": "media", "calendar": "calendar"}
NOT_YET = {"light": "Sorry, I can't do that yet. There's no light connected.",
           "heating": "Sorry, I can't do that yet. There's no heating connected.",
           "media": "Sorry, I can't do that yet. There's no speaker connected.",
           "calendar": "Sorry, I can't do that yet. There's no calendar connected."}
# The "last command" label on a speaker tile. It's what Sterling sent, not what the speaker is doing
# (HomePod status isn't read back), and it goes once the speaker has had no commands for an hour.
MUSIC_IDLE = 3600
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


def fmt_cal(e: dict) -> str:
    """One calendar event for Claude, e.g. "Mon 14 Dec 09:00-10:00: Dentist"."""
    try:
        t = dt.datetime.fromisoformat(e["start"])
        when = t.strftime("%a %d %b") + ("" if e.get("all_day") else t.astimezone().strftime(" %H:%M"))
        if e.get("end") and not e.get("all_day"):
            when += dt.datetime.fromisoformat(e["end"]).astimezone().strftime("-%H:%M")
    except (ValueError, KeyError):
        when = e.get("start", "")
    return f"{when}: {e.get('summary', '')}" + (" (all day)" if e.get("all_day") else "")


def last_sent(action: str, ts: float, now: float) -> str:
    """E.g. "Last sent: pause, 5 min ago"."""
    mins = int((now - ts) // 60)
    return f"Last sent: {MUSIC_WORDS.get(action, action)}, {'just now' if mins < 1 else f'{mins} min ago'}"


def names(devs) -> str:
    n = [d.name for d in devs]
    return n[0] if len(n) == 1 else ", ".join(n[:-1]) + " and " + n[-1]


def _and(items: list[str]) -> str:
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " and " + items[-1]


def fail(text: str, route=None) -> Result:
    return Result(text, route or [], ok=False)


class Actions:
    def __init__(self, home, memory, settings, upgrades=None):
        self.home, self.mem, self.s = home, memory, settings
        self.upgrades = upgrades  # set by the hub (Part 5: self-upgrades)
        self.last_music: dict[str, tuple[str, float]] = {}  # entity -> (action, time), in memory only

    @property
    def room(self):
        return self.home.room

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

    async def _do(self, calls, route, ok: str) -> Result:
        try:
            for c in calls:
                await c
        except HomeError:
            for c in calls:
                c.close()  # don't leave unawaited coroutines behind
            return fail("I couldn't reach Home Assistant for that.", route)
        return Result(ok, route, changed=True)

    async def lights(self, on: bool, brightness: int | None = None, target: str | None = None,
                     rgb: list[int] | None = None, kelvin: int | None = None, effect: str | None = None,
                     transition: float | None = None) -> Result:
        """Any change a light can make. Claude picks the values; this only checks the bulb can do them."""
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
        calls = []
        for d in devs:
            k = kelvin if kelvin is None or not d.kelvin_range else max(d.kelvin_range[0], min(d.kelvin_range[1], kelvin))
            calls.append(self.home.set_light(d.id, on, brightness, rgb, k, effect, transition))
        return await self._do(calls, route, msg)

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
            aid = self.mem.add_approval(f"{d.name} to {temp:g}°",
                                        f"That's above your {self.s.heating_max:g}° limit, so it needs your tap.",
                                        {"kind": "heating", "temp": temp, "entity": d.id, "name": d.name})
            return Result(f"{temp:g}° is above your limit. I've put it in approvals for you.", ["Phone"], changed=bool(aid))
        if temp < 5:
            return fail("That's too cold to set.", route)
        return await self._do([self.home.set_heating(d.id, temp)], route, f"{d.name} set to {temp:g}°.")

    async def music(self, action: str, target: str | None = None) -> Result:
        if action == "pause" and not target:
            playing = [d for d in self.room.of("media") if d.playing]
            devs, err = (playing, None) if playing else self._pick("media", None, default_all=True)
        else:
            devs, err = self._pick("media", target, default_all=False)
        if err:
            return err
        n = names(devs)
        replies = {"play": f"Playing on {n}.", "pause": f"Paused {n}.", "next": f"Skipped on {n}.", "previous": f"Going back on {n}.",
                   "volume_up": f"Volume up on {n}.", "volume_down": f"Volume down on {n}."}
        r = await self._do([self.home.music(d.id, action) for d in devs], [HA] + [d.name for d in devs], replies[action])
        if r.ok:
            for d in devs:
                self.last_music[d.id] = (action, time.time())
        return r

    def music_labels(self, now: float | None = None) -> dict[str, str]:
        """The "Last sent" label for each speaker, dropping any idle for an hour."""
        now = time.time() if now is None else now
        self.last_music = {k: v for k, v in self.last_music.items() if now - v[1] < MUSIC_IDLE}
        return {k: last_sent(a, ts, now) for k, (a, ts) in self.last_music.items()}

    async def remind(self, text: str, due: float | None) -> Result:
        text = text.strip().rstrip(".")
        if not text:
            return fail("What should I remind you about?", REMIND)
        self.mem.add_reminder(text, due)
        when = f" at {fmt_due(due)}" if due else ""
        return Result(f"Saved: {text}{when}.", REMIND, changed=True)

    def not_connected(self, intent_name: str) -> str | None:
        """The fixed "can't do that yet" reply if this command needs something that isn't connected, else None."""
        kind = NEEDS.get(intent_name)
        if kind is None:
            return None
        there = self.room.calendar if kind == "calendar" else self.room.of(kind)
        return None if there else NOT_YET[kind]

    def calendar(self) -> Result:
        return Result(fmt_event(self.room), CAL if self.room.calendar else [])

    async def calendar_events(self, start: str | None = None, days: int = 1) -> Result:
        """Claude's calendar tool: every event in a range, read live from Home Assistant."""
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
        if not events:
            return Result(f"Nothing in the calendar from {begin:%a %d %b} for {days} day{'s' if days > 1 else ''}.", CAL)
        return Result("\n".join(fmt_cal(e) for e in events), CAL)

    async def weather(self) -> Result:
        if not getattr(self.room, "weather_entity", ""):
            return fail("There's no weather in Home Assistant.")
        try:
            days = await self.home.forecast()
        except HomeError:
            return fail("I couldn't get the forecast just now.")
        lines = [f"Now: {self.room.weather}."] + [
            f"{d['date']}: {d['condition']}, high {d['high']}, low {d['low']}" + (f", rain {d['rain_mm']} mm" if d.get("rain_mm") else "")
            for d in days]
        return Result("\n".join(lines), ["Weather"])

    def abilities(self, tools: list[dict]) -> Result:
        """"What can you do": built from Claude's live tool list, so it only names connected devices."""
        have = {t["name"] for t in tools}
        r = self.room
        can, missing = [], []
        for tool, kind, label, verb in (("set_lights", "light", "lights", "control"),
                                        ("set_heating", "heating", "heating", "set"),
                                        ("music", "media", "speakers", "play music on")):
            devs = r.of(kind)
            if tool in have and devs:
                can.append(f"{verb} {names(devs)}")
            else:
                missing.append(label)
        if "add_reminder" in have:
            can.append("save reminders")
        if r.calendar:
            can.append("tell you what's next in your calendar")
        else:
            missing.append("calendar")
        reply = f"In this room I can {_and(can)}." if can else "There's nothing I can control in this room yet."
        if missing:
            gap = _and(missing)
            reply += f" {gap[0].upper()}{gap[1:]} {'are' if len(missing) > 1 else 'is'} not connected yet."
        return Result(reply, [])

    def request_change(self, title: str, details: str) -> Result:
        """One upgrade = one approval. Nothing runs until George taps Approve on that item."""
        title = title.strip().rstrip(".")[:120]
        details = details.strip()
        if not title or not details:
            return fail("I need a title and the full details of the change.")
        self.mem.add_approval(f"Upgrade: {title}", details[:4000],
                              {"kind": "upgrade", "title": title, "details": details[:8000]})
        return Result(f"Upgrade \"{title}\" is in your inbox. Nothing happens until you approve it there.",
                      ["Claude Code", "Phone"], changed=True)

    def _log_change(self, action: dict, job_id: str) -> None:
        """data/change-requests.md is kept as a plain log of approved upgrades."""
        path = self.s.data_dir / "change-requests.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        with path.open("a", encoding="utf-8") as f:
            if new:
                f.write("# Change requests\n\nLog of upgrades George approved from Sterling's inbox. "
                        "Each one runs as a job in data/upgrades/.\n\n")
            f.write(f"- {dt.date.today():%Y-%m-%d} [{job_id}] {action['title']}: {action.get('details', '')[:300]}\n")

    async def run_approved(self, action: dict, approval_id: int | None = None) -> Result:
        kind = action.get("kind")
        if kind in ("upgrade", "change"):
            if self.upgrades is None:
                return fail("Upgrades aren't set up on this box.")
            job = self.upgrades.queue(action["title"], action.get("details", ""), approval_id)
            self._log_change(action, job["id"])
            return Result(f"Approved. Upgrade \"{action['title']}\" is queued; I'll tell you how it goes.", ["Claude Code"], changed=True)
        if kind == "heating":
            d = self.room.find(action.get("entity"), "heating") or (None if action.get("entity") else (self.room.of("heating") or [None])[0])
            if d is None:
                return fail(f"{action.get('name') or 'That heating'} isn't connected any more, so I didn't change it.")
            return await self._do([self.home.set_heating(d.id, action["temp"])], [HA, d.name], f"{d.name} set to {action['temp']:g}°.")
        return fail("I don't know how to do that one, so I haven't done anything.")

    def snapshot(self) -> str:
        """What Claude is told about the room. Only connected things are listed."""
        r = self.room
        parts = []
        if not r.online:
            parts.append("Home Assistant is offline right now, so no devices can be controlled.")
        if r.devices:
            parts.append("Connected devices (nothing else exists in this room):")
            for d in r.devices:
                if d.kind == "light":
                    can = [w for w, ok in (("any RGB colour", d.colour),
                                           (f"white {d.kelvin_range[0]}-{d.kelvin_range[1]}K" if d.kelvin_range else "warm/cool white", d.whites),
                                           ("effects: " + ", ".join(d.effects), d.effects)) if ok]
                    now = [f"{d.brightness}%"] + ([f"rgb {d.rgb}"] if d.rgb else []) + ([f"{d.kelvin}K"] if d.kelvin else []) \
                        + ([f"effect {d.effect}"] if d.effect else [])
                    parts.append(f"- {d.name} (light{'; can do ' + ', '.join(can) if can else ''}): "
                                 + ("on, " + ", ".join(now) if d.on else "off"))
                elif d.kind == "heating":
                    parts.append(f"- {d.name} (heating): currently {d.current}°, set to {d.target}°")
                else:
                    parts.append(f"- {d.name} (speaker): " + (f"playing {d.track}" if d.playing and d.track else "playing" if d.playing else "not playing"))
        else:
            parts.append("No devices are connected, so you can't control anything in the room.")
        parts.append(f"Next calendar event: {fmt_event(r)}" if r.calendar else "No calendar is connected.")
        if getattr(r, "weather", ""):
            parts.append(f"Weather outside now: {r.weather}.")
        if getattr(r, "presence", ""):
            parts.append(f"George's phone says he is {'at home' if r.presence == 'home' else 'out'}.")
        rems = self.mem.reminders()
        if rems:
            parts.append("Reminders: " + "; ".join(x["text"] + (f" ({fmt_time(x['due'])})" if x["due"] else "") for x in rems[:8]))
        if self.upgrades is not None:
            parts.append(self.upgrades.summary_for_claude())
        return "\n".join(parts)
