"""Plans: anything Sterling can do, done later. At a time, on repeat, or when something happens.

A plan holds steps (tools with everything filled in, run as they are: no Claude, no cost, and they work if Claude can't be
reached) or a task in words, which Claude does when it's due. Either way it can do no more than a spoken request can: what
needs George's tap still waits for it, and it can't change settings, playlists or Sterling's code (Hub.run_plan).

Kept in memory under "plans" so they last through restarts. A one-off is taken off the list before it runs, so a crash
can't make it run twice.
"""
from __future__ import annotations

import datetime as dt
import json
import re

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
EVENTS = {"home": "when he gets home", "out": "when he goes out", "song_ends": "when this song ends", "music_stops": "when the music stops",
          "sunset": "at sunset", "sunrise": "at sunrise", "device": ""}
# What a step may be. Everything else needs Claude at the time, so it's a task.
STEPS = {"set_lights", "colour_cycle", "set_heating", "music", "play_music", "set_volume", "shuffle_repeat", "seek", "move_music", "start_radio",
         "sleep_timer", "room_control", "screen_control", "set_voice_volume", "mute_jabra", "add_reminder", "say"}
PLANS_MAX = 30
STEPS_MAX = 12
TASK_MAX = 2000
LATE = 600                # still done this long after its time (a restart); later than that, he's told it was missed
AGAIN = 600               # one that repeats when something happens waits at least this long
TASKS_A_DAY = 40          # each one is a Claude call George pays for
UNKNOWN = ("", None, "unavailable")   # can't be told. "unknown" is Home Assistant's word for nothing there, e.g. no game being played
NOTHING = ("unknown", "off", "idle", "none", "offline", "standby")
STARTS = "something"      # a device's "to": anything at all, after nothing


class Plans:
    def __init__(self, memory):
        self.mem = memory
        self.before: dict = {}    # how things were at the last look, for spotting a change
        self._quiet = 0           # looks in a row with no music, as there's a gap between songs

    # ---------- the list ----------
    def all(self) -> list[dict]:
        try:
            return json.loads(self.mem.get("plans", "[]") or "[]")
        except ValueError:
            return []

    def save(self, plans: list[dict]) -> None:
        self.mem.set("plans", json.dumps(plans))

    def list(self, include_private: bool = True, include_quiet: bool = True) -> list[dict]:
        return [p for p in self.all() if (include_private or not p.get("private")) and (include_quiet or not p.get("quiet"))]

    def drop(self, pid: int) -> dict | None:
        plans = self.all()
        hit = next((p for p in plans if p["id"] == pid), None)
        if hit:
            self.save([p for p in plans if p["id"] != pid])
        return hit

    def add(self, plan: dict, replaces: int | None = None) -> dict:
        plans = self.all()
        last = int(self.mem.get("plans_last", "0") or 0)
        plan["id"] = replaces or max([last] + [p["id"] for p in plans]) + 1   # never one that's been used: "cancel 3" must mean what he heard
        self.mem.set("plans_last", str(max(last, plan["id"])))
        self.save([p for p in plans if p["id"] != replaces] + [plan])
        return plan

    @staticmethod
    def when(p: dict) -> str:
        w = p["when"]
        if "at" in w:
            t = dt.datetime.fromtimestamp(w["at"]).astimezone()
            return f"{t:%a %d %b at %H:%M}"
        if "time" in w:
            days = "every day" if len(w["days"]) == 7 else "every " + ", ".join(DAYS[d].title() for d in w["days"])
            return f"{days} at {w['time']}"
        if w["on"] == "device":
            what = f"when {w['name']} " + ("starts" if w.get("to") == STARTS else f"becomes {w['to']}" if "to" in w else f"goes above {w['above']:g}" if "above" in w
                                           else f"goes below {w['below']:g}" if "below" in w else "changes")
        else:
            what = EVENTS[w["on"]]
        return what + (", every time" if w.get("repeat") else "")

    def line(self, p: dict) -> str:
        return f"{p['id']}. {p['name']}: {self.when(p)}"

    # ---------- checking a new one ----------
    @staticmethod
    def parse_when(args: dict, states: dict, track: str, due) -> dict | str:
        """The "when" of a plan from Claude's words for it, or what's wrong with them. due: words to a timestamp, or None."""
        given = [k for k in ("at", "time", "event") if args.get(k)]
        if len(given) != 1:
            return "Give one of at, time (with days) or event."
        if args.get("at"):
            t = due(str(args["at"]))
            return {"at": t} if t else "I can't tell when that is, or it's already gone. Give a date and time, e.g. 2026-12-31T09:00."
        if args.get("time"):
            m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", str(args["time"]).strip())
            if not m or int(m[1]) > 23 or int(m[2]) > 59:
                return "Give the time as HH:MM, e.g. 07:00."
            try:
                days = sorted({DAYS.index(str(d).strip().lower()[:3]) for d in args.get("days") or DAYS})
            except ValueError:
                return "Give the days as mon, tue, wed, thu, fri, sat or sun."
            return {"time": f"{int(m[1]):02d}:{m[2]}", "days": days}
        on = str(args["event"])
        if on not in EVENTS:
            return "I can't wait for that. Events: " + ", ".join(EVENTS) + "."
        w = {"on": on, "repeat": args.get("repeat") is True}
        if on == "song_ends":
            if not track:
                return "Nothing is playing, so there's no song to wait for."
            w |= {"track": track, "repeat": False}
        if on == "device":
            e = str(args.get("entity") or "")
            if e not in states:
                return f"There's no {e or 'device given'}. room_control lists them."
            w |= {"entity": e, "name": (states[e].get("attributes") or {}).get("friendly_name") or e}
            if args.get("to") not in ("", None):
                w["to"] = str(args["to"])[:100]
            for k in ("above", "below"):
                if isinstance(args.get(k), (int, float)) and not isinstance(args.get(k), bool):
                    w[k] = float(args[k])
        return w

    @staticmethod
    def parse_steps(steps) -> list[dict] | str:
        if not isinstance(steps, list) or not steps:
            return "Give steps or a task."
        if len(steps) > STEPS_MAX:
            return f"That's too many steps: {STEPS_MAX} at most."
        out = []
        for s in steps:
            tool, args = (s.get("tool"), s.get("args") or {}) if isinstance(s, dict) else (None, None)
            if tool not in STEPS or not isinstance(args, dict):
                return f"A step can't be {tool}: give that as a task instead. Steps: {', '.join(sorted(STEPS))}."
            if tool == "say" and not str(args.get("text") or "").strip():
                return "A say step needs its text."
            out.append({"tool": tool, "args": args})
        return out

    # ---------- what's due ----------
    def due(self, now: dt.datetime, room, states: dict) -> tuple[list[dict], list[dict]]:
        """The plans to run now, and the one-offs whose time went by while Sterling was off. Each comes up once."""
        seen = self._look(room, states)
        plans, keep, run, missed = self.all(), [], [], []
        changed = False
        for p in plans:
            w, fire = p["when"], False
            if "at" in w:
                late = now.timestamp() - w["at"]
                if late >= 0:
                    (run if late < LATE else missed).append(p)
                    changed = True
                    continue
            elif "time" in w:
                h, m = (int(x) for x in w["time"].split(":"))
                t = now.replace(hour=h, minute=m, second=0, microsecond=0)
                today = now.date().isoformat()
                if now.weekday() in w["days"] and t <= now < t + dt.timedelta(seconds=LATE) and p.get("last") != today and p.get("made", 0) < t.timestamp():
                    p["last"], fire = today, True
            elif self._happened(w, seen) and now.timestamp() - p.get("ran", 0) >= AGAIN:
                p["ran"], fire = now.timestamp(), True
            if fire:
                changed = True
                run.append(p)
                if "on" in w and not w.get("repeat"):
                    continue
            keep.append(p)
        self.before = {**self.before, **{k: v for k, v in seen.items() if v not in UNKNOWN}}   # unknown isn't a change
        if changed:
            self.save(keep)
        return run, missed

    def _look(self, room, states: dict) -> dict:
        media = room.of("media")
        playing = any(d.playing for d in media)
        self._quiet = 0 if playing else self._quiet + 1
        now = {"presence": getattr(room, "presence", ""), "track": next((d.track for d in media if d.playing and d.track), ""),
               "idle": bool(media) and all(not d.playing and d.idle for d in media),
               "sun": None if room.sun is None else "up" if room.sun >= 0 else "down"}
        if media and (playing or self._quiet >= 2):
            now["music"] = "on" if playing else "off"
        return now | {e: s.get("state") for e, s in states.items()}

    def _happened(self, w: dict, now: dict) -> bool:
        def turned(key, to):
            return now.get(key) == to and self.before.get(key) not in (*UNKNOWN, to)
        on = w["on"]
        if on in ("home", "out"):
            return turned("presence", "home" if on == "home" else "away")
        if on == "music_stops":
            return turned("music", "off")
        if on in ("sunset", "sunrise"):
            return turned("sun", "down" if on == "sunset" else "up")
        if on == "song_ends":   # another one is playing, or the speaker has finished; paused, it's still this song
            return bool(now["track"] and now["track"] != w["track"]) or now["idle"]
        a, b = self.before.get(w["entity"]), now.get(w["entity"])
        if a in UNKNOWN or b in UNKNOWN or a == b:
            return False
        if w.get("to") == STARTS:
            return str(a).lower() in NOTHING and str(b).lower() not in NOTHING
        if "to" in w:
            return str(b).lower() == w["to"].lower()
        for k, past in (("above", lambda x: x > w["above"]), ("below", lambda x: x < w["below"])):
            if k in w:
                try:
                    return past(float(b)) and not past(float(a))
                except ValueError:
                    return False
        return True

    def spend(self, today: str) -> bool:
        """One task more today? False once there have been TASKS_A_DAY."""
        day, _, n = (self.mem.get("plans_spent", "") or "").partition(" ")
        n = int(n or 0) if day == today else 0
        if n >= TASKS_A_DAY:
            return False
        self.mem.set("plans_spent", f"{today} {n + 1}")
        return True
