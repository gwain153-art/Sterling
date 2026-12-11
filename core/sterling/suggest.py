"""Suggestion chips for the phone, generated from what is connected and happening right now.

There is no fixed list: every chip comes from a connected device, the time of day, music state,
reminders, approvals or upgrades. A chip never names a device that isn't connected.

A chip is a dict with a label and exactly one of:
  say:    text to send to Sterling
  device: {"id", "action"} — the same thing a tile tap does
  open:   "inbox"
  fill:   text to put in the message box (George finishes it)
"""
from __future__ import annotations

import datetime as dt
import time

MAX_CHIPS = 6


def part_of_day(now: dt.datetime) -> str:
    h = now.hour
    return "morning" if 5 <= h < 12 else "afternoon" if h < 18 else "evening" if h < 23 else "night"


def suggestions(room, now: dt.datetime, reminders: list[dict], approvals: list[dict],
                upgrades: list[dict] | None = None, claude: bool = True, ideas: int = 0) -> list[dict]:
    pod = part_of_day(now)
    late = pod in ("evening", "night")
    chips: list[dict] = []
    extra: list[dict] = []  # less important; only shown if there's room

    if approvals:
        n = len(approvals)
        chips.append({"label": f"{n} waiting for your approval" if n > 1 else f"Approve: {approvals[0]['title']}"[:40], "open": "inbox"})

    active = [u for u in (upgrades or []) if u.get("status") in ("queued", "running", "testing", "deploying", "waiting")]
    if active:
        chips.append({"label": "How's my upgrade going?", "say": "how's my upgrade going"})

    soon = [r for r in reminders if r.get("due") and r["due"] - time.time() < 3 * 3600]
    if soon:
        chips.append({"label": f"Reminder: {soon[0]['text']}"[:40], "open": "inbox"})

    if room.online:
        for d in room.of("media"):
            if d.playing:
                chips.append({"label": f"Pause {d.name}", "device": {"id": d.id, "action": "pause"}})
                extra.append({"label": "Skip this track", "device": {"id": d.id, "action": "next"}})
            else:
                chips.append({"label": f"Play on {d.name}", "device": {"id": d.id, "action": "play"}})
        for d in room.of("light"):
            if d.on and late and d.brightness > 40:
                chips.append({"label": f"Dim {d.name}", "device": {"id": d.id, "action": "dim"}})
            elif d.on and pod == "night":
                chips.append({"label": f"{d.name} off", "device": {"id": d.id, "action": "off"}})
            elif not d.on and pod != "night":
                chips.append({"label": f"{d.name} on", "device": {"id": d.id, "action": "on"}})
            else:
                chips.append({"label": f"{d.name} {'off' if d.on else 'on'}", "device": {"id": d.id, "action": "off" if d.on else "on"}})
        for d in room.of("heating"):
            if d.current is not None and d.current < 18:
                chips.append({"label": f"Warm up {d.name}", "device": {"id": d.id, "action": "up"}})
            elif d.current is not None and d.current > 22:
                chips.append({"label": f"Turn {d.name} down", "device": {"id": d.id, "action": "down"}})

    if room.calendar:
        chips.append({"label": "What's on tomorrow?", "say": "what's on tomorrow"} if late
                     else {"label": "What's next?", "say": "what's next"})

    if ideas and not approvals:
        extra.append({"label": f"{ideas} upgrade idea{'s' if ideas > 1 else ''}", "open": "inbox"})

    chips += extra
    chips.append({"label": "Remind me…", "fill": "Remind me to "})
    if claude:
        chips.append({"label": "Ask Sterling…", "fill": ""})

    seen, out = set(), []
    for c in chips:  # keep order, drop duplicates, cap
        if c["label"] not in seen:
            seen.add(c["label"])
            out.append(c)
    if len(out) > MAX_CHIPS:  # always keep the two general chips at the end
        tail = [c for c in out if "fill" in c]
        out = [c for c in out if "fill" not in c][: MAX_CHIPS - len(tail)] + tail
    return out
