"""Which app on the mini PC George means. The helper (deploy/host-helper.py) lists what's in its app menu and opens one of
those and nothing else; this only matches what he said, often misheard, to that list and to names of his own."""
from __future__ import annotations

import json
import re
from difflib import SequenceMatcher

NICKNAMES_MAX = 60
CLOSE, MAYBE = 0.84, 0.55
_AROUND = re.compile(r"^(?:the|my|a) | (?:app|game|application|program|please)$")


def key(text: str) -> str:
    t = re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()
    return _AROUND.sub("", _AROUND.sub("", t)).strip()


def _like(a: str, b: str) -> float:
    return SequenceMatcher(None, a.replace(" ", ""), b.replace(" ", "")).ratio()


def match(said: str, apps: list[dict], nicknames: dict[str, str]) -> tuple[dict | None, list[dict]]:
    """The app he means, or None and the ones it could be, likeliest first."""
    k = key(said)
    if not k:
        return None, []
    by_id = {a["id"]: a for a in apps}
    if nicknames.get(k) in by_id:
        return by_id[nicknames[k]], []
    for names in (lambda a: [a["name"]], lambda a: a["words"]):   # its name first, then the words its maker lists for it
        hits = [a for a in apps if k in map(key, names(a))]
        if len(hits) == 1:
            return hits[0], []
        if hits:
            return None, hits[:6]
    known = [(a, [key(a["name"])]) for a in apps] + [(by_id[i], [n]) for n, i in nicknames.items() if i in by_id]
    whole = [a for a, (n,) in known if re.search(rf"\b{re.escape(k)}\b", n)]   # "chess" for "Chess with Claude"
    whole = list({a["id"]: a for a in whole}.values())
    if len(whole) == 1:
        return whole[0], []
    score: dict[str, float] = {}
    for a, (n,) in known:
        score[a["id"]] = max(score.get(a["id"], 0), _like(k, n))
    sure = [i for i, s in score.items() if s >= CLOSE]
    if len(sure) == 1 and not whole:
        return by_id[sure[0]], []
    for a in apps:   # a listed word that's only close is a guess to ask about, never one to open
        score[a["id"]] = max([score[a["id"]], *(_like(k, key(w)) for w in a["words"])])
    near = sorted((i for i, s in score.items() if s >= MAYBE), key=lambda i: -score[i])
    return None, (whole or [by_id[i] for i in near])[:6]


def nicknames(memory) -> dict[str, str]:
    try:
        d = json.loads(memory.get("app_names", "{}") or "{}")
        return d if isinstance(d, dict) else {}
    except ValueError:
        return {}


def add_nickname(memory, name: str, app_id: str) -> bool:
    d, k = nicknames(memory), key(name)[:40]
    if not k or (k not in d and len(d) >= NICKNAMES_MAX):
        return False
    memory.set("app_names", json.dumps({**d, k: app_id}))
    return True
