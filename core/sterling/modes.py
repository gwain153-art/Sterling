"""George's modes: his own names for how he likes the room ("gaming mode", "bedtime"), each a few steps saved once.

A step is a tool with everything filled in, as in a plan, so a mode does the same thing every time, at once, with no Claude
call. He makes and changes them by telling Sterling; saying or typing the name, or tapping it on his phone, sets it.
"""
from __future__ import annotations

import json
import re

from .fastlane import clean

MODES_MAX = 20
PHRASES_MAX = 8
NAME_MAX = 40
_AROUND = re.compile(r"^(?:(?:go|switch|change|turn|put|set|get|start|activate)(?: (?:it|me|us|the room))? ?)?(?:(?:in ?to|to|on|in) )?(?:the |my |a )?|(?: (?:on|please|now|time))+$")


def key(text: str) -> str:
    """What's left of a phrase once the words round a mode's name are gone: "Turn on my gaming mode" -> "gaming"."""
    t = re.sub(r"[^a-z0-9' ]+", " ", text.lower().replace("\u2019", "'"))
    t = _AROUND.sub("", re.sub(r"\s+", " ", t).strip())
    return re.sub(r" ?\bmode\b", "", t).strip()


def named(text: str) -> bool:
    return bool(re.search(r"\bmode\b", text.lower()))


class Modes:
    def __init__(self, memory):
        self.mem = memory

    def all(self) -> list[dict]:
        try:
            return json.loads(self.mem.get("modes", "[]") or "[]")
        except ValueError:
            return []

    def _save(self, modes: list[dict]) -> None:
        self.mem.set("modes", json.dumps(modes))

    def get(self, mid) -> dict | None:
        return next((m for m in self.all() if m["id"] == mid), None)

    def find(self, text: str) -> dict | None:
        """The mode this whole message asks for. A name of one everyday word ("work") counts only with "mode" after it."""
        text = clean(text)
        k = key(text)
        if not k or len(text) > 80:
            return None
        for m in self.all():
            for p in [m["name"], *m["phrases"]]:
                if key(p) == k and (named(text) or not named(p)):
                    return m
        return None

    def save(self, name: str, phrases: list[str], steps: list[dict]) -> dict:
        """Add one, or change the one with that name (it keeps its number, so a button on his phone still works)."""
        modes = self.all()
        old = next((m for m in modes if key(m["name"]) == key(name)), None)
        mode = {"id": old["id"] if old else max([0, *(m["id"] for m in modes)]) + 1, "name": name, "phrases": phrases, "steps": steps}
        self._save([mode if m is old else m for m in modes] if old else modes + [mode])
        return mode

    def drop(self, mid: int) -> None:
        self._save([m for m in self.all() if m["id"] != mid])
