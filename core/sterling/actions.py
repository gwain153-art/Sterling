"""Everything Sterling can do to the room. Used by both the fast lane and Claude's tools."""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, field

from .home import HomeError

REMIND = ["Reminders", "Phone"]
CAL = ["Calendar"]


@dataclass
class Result:
    reply: str
    route: list[str] = field(default_factory=list)
    changed: bool = False


def fmt_time(ts: float) -> str:
    t = dt.datetime.fromtimestamp(ts).astimezone()
    now = dt.datetime.now().astimezone()
    day = "" if t.date() == now.date() else ("tomorrow " if t.date() == (now + dt.timedelta(days=1)).date() else t.strftime("%a %d %b "))
    return f"{day}{t:%H:%M}".strip()


def fmt_event(room) -> str:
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


class Actions:
    def __init__(self, home, memory, settings):
        self.home, self.mem, self.s = home, memory, settings
        # Orb routes use the device names from settings, so they match what the screens show.
        self.LIGHTS = ["Home Assistant", settings.light_name]
        self.HEAT = ["Home Assistant", settings.heating_name]
        self.MUSIC = ["Home Assistant", settings.media_name]

    @property
    def room(self):
        return self.home.room

    async def _safe(self, coro, route, ok: str) -> Result:
        try:
            await coro
        except HomeError:
            return Result("I couldn't reach Home Assistant for that.", route)
        return Result(ok, route, changed=True)

    def _missing(self, name: str) -> Result:
        return Result(f"The {name} isn't connected yet, so I can't control it.", [])

    async def lights(self, on: bool, brightness: int | None = None) -> Result:
        if not self.room.has_light:
            return self._missing(self.s.light_name)
        if not on:
            return await self._safe(self.home.set_light(False), self.LIGHTS, "Lights off.")
        msg = f"Lights at {max(1, min(100, int(brightness)))}%." if brightness is not None else "Lights on."
        return await self._safe(self.home.set_light(True, brightness), self.LIGHTS, msg)

    async def heating(self, temp: float | None = None, delta: float | None = None) -> Result:
        if not self.room.has_heating:
            return self._missing(self.s.heating_name)
        if temp is None:
            base = self.room.heating_target or self.room.heating_current or 19.0
            temp = base + (delta or 0)
        temp = round(float(temp) * 2) / 2
        if temp > self.s.heating_max:
            aid = self.mem.add_approval(f"Heating to {temp:g}°",
                                        f"That's above your {self.s.heating_max:g}° limit, so it needs your tap.",
                                        {"kind": "heating", "temp": temp})
            return Result(f"{temp:g}° is above your limit. I've put it in approvals for you.", ["Phone"], changed=bool(aid))
        if temp < 5:
            return Result("That's too cold to set.", self.HEAT)
        return await self._safe(self.home.set_heating(temp), self.HEAT, f"Heating set to {temp:g}°.")

    async def music(self, action: str) -> Result:
        if not self.room.has_media:
            return self._missing(self.s.media_name)
        replies = {"play": "Playing.", "pause": "Paused.", "next": "Skipped.", "previous": "Going back."}
        return await self._safe(self.home.music(action), self.MUSIC, replies[action])

    async def remind(self, text: str, due: float | None) -> Result:
        text = text.strip().rstrip(".")
        if not text:
            return Result("What should I remind you about?", REMIND)
        self.mem.add_reminder(text, due)
        when = f" at {fmt_time(due)}" if due else ""
        return Result(f"I'll remind you to {text}{when}.", REMIND, changed=True)

    def calendar(self) -> Result:
        return Result(fmt_event(self.room), CAL)

    def request_change(self, title: str, details: str) -> Result:
        title = title.strip().rstrip(".")[:120]
        if not title:
            return Result("What change should I log?", [])
        self.mem.add_approval(f"Change: {title}", details.strip()[:1000],
                              {"kind": "change", "title": title, "details": details.strip()})
        return Result(f"Logged \"{title}\" in your inbox. Approve it there and Claude Code on the PC can build it.",
                      ["Claude Code", "Phone"], changed=True)

    def _write_change(self, action: dict) -> None:
        path = self.s.data_dir / "change-requests.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        new = not path.exists()
        with path.open("a", encoding="utf-8") as f:
            if new:
                f.write("# Change requests\n\nApproved by George from Sterling's inbox. Claude Code: build these, then tick them off.\n\n")
            f.write(f"- [ ] {dt.date.today():%Y-%m-%d} {action['title']}: {action.get('details', '')}\n")

    async def run_approved(self, action: dict) -> Result:
        if action.get("kind") == "change":
            self._write_change(action)
            return Result(f"Approved. It's in data/change-requests.md for Claude Code to build.", ["Claude Code"])
        if action.get("kind") == "heating":
            return await self._safe(self.home.set_heating(action["temp"]), self.HEAT, f"Heating set to {action['temp']:g}°.")
        return Result("Done.", [])

    def snapshot(self) -> str:
        r = self.room
        parts = []
        if not r.online:
            parts.append("Home Assistant is offline right now, so no devices can be controlled.")
        parts.append(f"{self.s.light_name}: " + (('on at ' + str(r.brightness) + '%' if r.light_on else 'off') if r.has_light else "NOT CONNECTED"))
        parts.append(f"Music on the {self.s.media_name}: " + (('playing ' + r.track if r.music_playing else 'paused') if r.has_media else "NOT CONNECTED"))
        parts.append(f"{self.s.heating_name}: " + (f"currently {r.heating_current}°, set to {r.heating_target}°" if r.has_heating else "NOT CONNECTED"))
        parts.append(f"Next calendar event: {fmt_event(r)}" if self.s.calendar_entity else "Calendar: NOT CONNECTED")
        rems = self.mem.reminders()
        if rems:
            parts.append("Reminders: " + "; ".join(x["text"] + (f" ({fmt_time(x['due'])})" if x["due"] else "") for x in rems[:8]))
        return "\n".join(parts)
