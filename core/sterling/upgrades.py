"""Self-upgrades, Sterling's side: write a job when one is to be built, read how it's going.

Sterling never builds anything itself. An upgrade that George approved, or that his
setting lets start by itself (Actions.request_change), becomes data/upgrades/<id>.json with status "queued"; the host runner (deploy/upgrader.py, outside Docker) picks it up, runs Claude Code,
tests, deploys or rolls back, and updates the file. Sterling only reads it back.

One he rejects is kept here too, with status "rejected". The runner doesn't know that status, so it never builds it.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import secrets
import time
from pathlib import Path

from .audience import allowed

STATUSES = ("queued", "running", "testing", "deploying", "done", "failed", "rolled_back", "waiting", "blocked", "rejected")
ACTIVE = ("queued", "running", "testing", "deploying", "waiting")
FINISHED = ("done", "failed", "rolled_back", "blocked")
WORDS = {"queued": "is queued", "running": "is being built by Claude Code", "testing": "is being tested",
         "deploying": "is being deployed", "done": "is done and live", "failed": "failed",
         "rolled_back": "was rolled back", "waiting": "is waiting for Claude usage to free up",
         "blocked": "is blocked", "rejected": "was rejected"}

# An upgrade may never touch these. The runner (deploy/upgrader.py) has its own copy and is what
# actually enforces it, since this file is exactly what an upgrade can change. A test keeps them equal.
FORBIDDEN = (".env", "data/", "deploy/", ".git/", "homeassistant/", "tailscale/", "music-assistant/")
# Nor these, in any folder: instructions and settings Claude Code picks up by itself, and what's kept out of the containers.
ANYWHERE = (".claude", ".mcp.json", "claude.md", "claude.local.md")
COMPOSE_FILE = re.compile(r"^(docker-)?compose(\.[\w.-]+)?\.ya?ml$")


def forbidden(path: str) -> bool:
    """True if an upgrade isn't allowed to touch this repo-relative path."""
    p = path.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if p == ".env" or (p.startswith(".env.") and p != ".env.example"):
        return True
    if "/" not in p and COMPOSE_FILE.match(p):
        return True
    parts = p.lower().split("/")
    if any(x in ANYWHERE for x in parts) or parts[-1].endswith(".dockerignore"):
        return True
    for f in FORBIDDEN:
        if f.endswith("/") and (p.startswith(f) or p == f[:-1]):
            return True
        if p == f:
            return True
    return False


def new_id(now: float | None = None) -> str:
    t = dt.datetime.fromtimestamp(now or time.time())
    return f"{t:%Y%m%d-%H%M%S}-{secrets.token_hex(2)}"


def write_json(path: Path, data: dict) -> None:
    """Write atomically, readable and replaceable by the host runner (which isn't root)."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(3)}.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o666)
    os.replace(tmp, path)


def ago(ts: float | None) -> str:
    if not ts:
        return ""
    s = time.time() - ts
    if s < 90:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    t = dt.datetime.fromtimestamp(ts)
    return t.strftime("%H:%M") if t.date() == dt.date.today() else t.strftime("%a %d %b %H:%M")


def on_date(ts: float) -> str:
    return dt.datetime.fromtimestamp(ts).strftime("%a %d %b %Y %H:%M")


class Upgrades:
    def __init__(self, directory: Path):
        self.dir = Path(directory)

    def _ensure_dir(self) -> None:
        if not self.dir.exists():
            self.dir.mkdir(parents=True, exist_ok=True)
            os.chmod(self.dir, 0o777)  # the runner on the host must be able to update jobs

    def queue(self, title: str, details: str, approval_id: int | None = None, private: bool = False, quiet: bool = False,
              by: str = "") -> dict:
        """One upgrade -> one job. Never batched. private, quiet: the marks its approval had (audience.py).
        by: "tap" (George approved it), "asked" (he typed it) or "own" (Sterling's idea). The runner lets only a tapped one near the safety rules."""
        self._ensure_dir()
        now = time.time()
        job = {"id": new_id(now), "title": title.strip()[:120], "details": details.strip(), "status": "queued",
               "approval_id": approval_id, "by": by, "created": now, "updated": now, "summary": "", "reason": "",
               "history": [{"status": "queued", "at": now}],
               **{mark: True for mark, on in (("private", private), ("quiet", quiet)) if on}}
        write_json(self.dir / f"{job['id']}.json", job)
        return job

    def reject(self, title: str, details: str, requested: float, approval_id: int | None = None, private: bool = False, quiet: bool = False) -> dict:
        """One he rejected, kept for good as it was proposed. created is when he rejected it, so it's listed by that."""
        self._ensure_dir()
        now = time.time()
        job = {"id": new_id(now), "title": title.strip()[:120], "details": details.strip(), "status": "rejected",
               "approval_id": approval_id, "requested": requested, "rejected": now, "created": now, "updated": now,
               "summary": "", "reason": "", "history": [{"status": "rejected", "at": now}],
               **{mark: True for mark, on in (("private", private), ("quiet", quiet)) if on}}
        self.save(job)
        return job

    def jobs(self, include_private: bool = True, include_quiet: bool = True) -> list[dict]:
        """All jobs, newest first. Unreadable or half-written files are skipped."""
        out = []
        if not self.dir.exists():
            return out
        for f in self.dir.glob("*.json"):
            if f.name.startswith("."):
                continue
            try:
                j = json.loads(f.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if isinstance(j, dict) and j.get("id") and j.get("status") in STATUSES:
                out.append(j)
        return sorted(allowed(out, include_private, include_quiet), key=lambda j: j.get("created", 0), reverse=True)

    def numbered(self, jobs: list[dict] | None = None) -> str:
        """Every entry, numbered newest first: the numbers remove_upgrade, edit_upgrade and resend_upgrade take.
        jobs, here and below: only these."""
        def dates(j: dict) -> str:
            return f" (requested {on_date(j['requested'])}, rejected {on_date(j['rejected'])})" if j["status"] == "rejected" else ""
        return "\n".join(f"{i}. \"{j.get('title', '')}\" {j['status']}{dates(j)}" for i, j in enumerate(self.jobs() if jobs is None else jobs, 1))

    def save(self, job: dict) -> None:
        write_json(self.dir / f"{job['id']}.json", job)

    def delete(self, job_id: str) -> None:
        if not re.fullmatch(r"[\w-]+", job_id or ""):
            return
        for suffix in (".json", ".log"):
            (self.dir / f"{job_id}{suffix}").unlink(missing_ok=True)

    def list(self, limit: int = 8, **may) -> list[dict]:
        """may: include_private and include_quiet."""
        return [{"id": j["id"], "title": j.get("title", ""), "status": j["status"],
                 "summary": j.get("summary") or j.get("reason") or "", "when": ago(j.get("updated")),
                 "updated": j.get("updated") or 0}
                for j in self.jobs(**may)[:limit]]

    @staticmethod
    def describe(j: dict) -> str:
        head = f"Upgrade \"{j.get('title', '')}\" {WORDS.get(j['status'], j['status'])}"
        if j["status"] in ("failed", "blocked") and j.get("reason"):
            return f"{head}: {j['reason'].rstrip('.')}."
        extra = j.get("summary") if j["status"] == "done" else (j.get("reason") or j.get("summary"))
        return f"{head}. {extra}".strip() if extra else f"{head}."

    def status_text(self, jobs: list[dict] | None = None) -> str:
        jobs = self.jobs() if jobs is None else jobs
        if not jobs:
            return "There are no upgrades yet."
        active = [j for j in jobs if j["status"] in ACTIVE]
        shown = active or jobs[:1]
        return " ".join(self.describe(j) for j in shown[:3])

    def summary_for_claude(self, jobs: list[dict] | None = None) -> str:
        jobs = (self.jobs() if jobs is None else jobs)[:5]
        if not jobs:
            return "Upgrades: none yet."
        return "Upgrades (newest first): " + "; ".join(
            f"\"{j.get('title', '')}\" {j['status']}" + (f" ({(j.get('summary') or j.get('reason'))[:160]})" if (j.get('summary') or j.get('reason')) else "")
            for j in jobs)
