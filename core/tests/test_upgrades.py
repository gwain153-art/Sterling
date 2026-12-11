import importlib.util
import json
import os
import stat
import time
from pathlib import Path

import pytest
from types import SimpleNamespace as NS

from sterling import upgrades as up
from sterling.upgrades import Upgrades, forbidden
from sterling.home import FakeHome
from sterling.memory import Memory
from sterling.actions import Actions
from sterling.brain import Brain, tools_for
from sterling.hub import Hub, Client
from sterling.fastlane import parse
from helpers import settings, FakeWS

RUNNER = Path(__file__).resolve().parents[2] / "deploy" / "upgrader.py"


def load_runner(tmp_path, monkeypatch):
    monkeypatch.setenv("STERLING_REPO", str(tmp_path))
    monkeypatch.setenv("UPGRADER_STATE_DIR", str(tmp_path / "state"))
    spec = importlib.util.spec_from_file_location("upgrader_under_test", RUNNER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


# ---------- job writing ----------
def test_queue_writes_one_job_file(tmp_path):
    u = Upgrades(tmp_path / "upgrades")
    a = u.queue("Weather tile", "Add a tile with the outside temperature", approval_id=7)
    b = u.queue("Bigger clock", "Make the wall clock bigger")
    assert a["id"] != b["id"]
    f = tmp_path / "upgrades" / f"{a['id']}.json"
    data = json.loads(f.read_text())
    assert data["status"] == "queued" and data["title"] == "Weather tile" and data["approval_id"] == 7
    assert data["details"] == "Add a tile with the outside temperature" and data["history"][0]["status"] == "queued"
    assert stat.S_IMODE(f.stat().st_mode) == 0o666            # the host runner (not root) can replace it
    assert stat.S_IMODE((tmp_path / "upgrades").stat().st_mode) == 0o777
    assert not [p for p in (tmp_path / "upgrades").iterdir() if p.name.startswith(".")]  # no temp files left


# ---------- status reading ----------
def test_status_reading_and_wording(tmp_path):
    d = tmp_path / "upgrades"
    u = Upgrades(d)
    assert u.status_text() == "There are no upgrades yet." and u.list() == []
    j = u.queue("Weather tile", "x")
    (d / "garbage.json").write_text("{not json")
    (d / "other.json").write_text(json.dumps({"id": "x", "status": "exploded"}))
    assert [x["id"] for x in u.jobs()] == [j["id"]]
    assert u.status_text() == 'Upgrade "Weather tile" is queued.'
    j.update(status="done", summary="Added a weather tile to the phone.", updated=time.time())
    up.write_json(d / f"{j['id']}.json", j)
    assert u.status_text() == 'Upgrade "Weather tile" is done and live. Added a weather tile to the phone.'
    j.update(status="rolled_back", reason="The new version didn't come up healthy, so I put the old one back.")
    up.write_json(d / f"{j['id']}.json", j)
    assert "was rolled back. The new version" in u.status_text() and "put the old one back" in u.status_text()
    assert u.list()[0]["status"] == "rolled_back" and u.list()[0]["when"] == "just now"
    assert '"Weather tile" rolled_back' in u.summary_for_claude()


# ---------- forbidden paths ----------
CASES = {".env": True, "./.env": True, ".env.local": True, ".env.example": False, "data/upgrades/x.json": True,
         "data": True, "deploy/upgrader.py": True, "deploy/sterling-upgrader.service": True,
         "deploy/upgrader-setup.sh": True, "deploy/update.sh": True, "docker-compose.yml": True,
         "docker-compose.override.yml": True, "compose.yaml": True, ".claude/settings.json": True,
         ".git/hooks/pre-commit": True, "homeassistant/configuration.yaml": True, "CLAUDE.md": True,
         "README.md": False, "core/sterling/data.py": False, "web/wall/wall.js": False, "Dockerfile": False,
         "core/tests/test_x.py": False, ".gitignore": False, "web/compose.yml": False}


@pytest.mark.parametrize("path,bad", CASES.items())
def test_forbidden_paths(path, bad):
    assert forbidden(path) is bad


def test_runner_has_the_same_rules(tmp_path, monkeypatch):
    r = load_runner(tmp_path, monkeypatch)
    assert r.FORBIDDEN == up.FORBIDDEN and r.COMPOSE_FILE.pattern == up.COMPOSE_FILE.pattern
    assert all(r.forbidden(p) is bad for p, bad in CASES.items())


def test_runner_picks_jobs_in_order_and_respects_waiting(tmp_path, monkeypatch):
    r = load_runner(tmp_path, monkeypatch)
    u = Upgrades(tmp_path / "data" / "upgrades")
    first = u.queue("one", "x"); time.sleep(0.01); second = u.queue("two", "y")
    assert r.next_job()["id"] == first["id"]
    first.update(status="waiting", retry_at=time.time() + 600); up.write_json(u.dir / f"{first['id']}.json", first)
    assert r.next_job()["id"] == second["id"]
    second.update(status="done"); up.write_json(u.dir / f"{second['id']}.json", second)
    assert r.next_job() is None
    first.update(retry_at=time.time() - 1); up.write_json(u.dir / f"{first['id']}.json", first)
    assert r.next_job()["id"] == first["id"]


def test_runner_strips_api_key_from_claudes_environment(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-secret")
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "tok")
    r = load_runner(tmp_path, monkeypatch)
    env = r.subscription_env()
    assert "ANTHROPIC_API_KEY" not in env and "ANTHROPIC_AUTH_TOKEN" not in env and env["HOME"]
    cmd = r.claude_cmd(tmp_path, NS(id="j1", d={"title": "t", "details": "d"}))
    tools = cmd[cmd.index("--tools") + 1]
    assert tools == "Read,Edit,Write,Glob,Grep" and "Bash" not in " ".join(cmd)  # no shell at all
    assert "--restricted" in cmd and cmd[cmd.index("--permission-mode") + 1] == "dontAsk" and "--max-turns" in cmd


# ---------- approval -> job, end to end inside Sterling ----------
@pytest.mark.asyncio
async def test_one_approval_per_upgrade_then_a_queued_job(tmp_path):
    s = settings(data_dir=tmp_path)
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    r1 = hub.actions.request_change("Weather tile", "Add a weather tile to the phone home screen.")
    r2 = hub.actions.request_change("Bigger clock", "Make the wall clock 20% bigger.")
    assert "Nothing happens until you approve" in r1.reply
    ap = hub.mem.approvals()
    assert [a["title"] for a in ap] == ["Upgrade: Weather tile", "Upgrade: Bigger clock"]  # never batched
    assert ap[0]["detail"] == "Add a weather tile to the phone home screen."            # full details shown
    assert hub.upgrades.jobs() == []                                                     # nothing runs before a tap
    await hub.approve(phone, ap[1]["id"], False)
    assert hub.upgrades.jobs() == []
    await hub.approve(phone, ap[0]["id"], True)
    jobs = hub.upgrades.jobs()
    assert len(jobs) == 1 and jobs[0]["title"] == "Weather tile" and jobs[0]["status"] == "queued"
    log = (tmp_path / "change-requests.md").read_text()
    assert jobs[0]["id"] in log and "Weather tile" in log
    assert hub.snapshot()["upgrades"][0]["status"] == "queued"


@pytest.mark.asyncio
async def test_outcomes_are_announced_once_even_after_restart(tmp_path):
    s = settings(data_dir=tmp_path)
    mem = Memory(tmp_path / "s.db")
    hub = Hub(s, FakeHome(s), mem)
    hub.night_override = False
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    j = hub.upgrades.queue("Weather tile", "x")
    await hub.tick()
    assert not phone.ws.of("upgrade")
    j.update(status="done", summary="Added it."); up.write_json(hub.upgrades.dir / f"{j['id']}.json", j)
    await hub.tick(); await hub.tick()
    assert len(phone.ws.of("upgrade")) == 1 and len(wall.ws.of("upgrade")) == 1
    assert hub.home.notifications == ['Upgrade "Weather tile" is done and live. Added it.']
    hub2 = Hub(s, FakeHome(s), Memory(tmp_path / "s.db"))   # Sterling restarted (as it does on deploy)
    p2 = Client(FakeWS(), "phone"); await hub2.join(p2); await hub2.tick()
    assert not p2.ws.of("upgrade")


@pytest.mark.asyncio
async def test_at_night_only_the_phone_hears_about_it(tmp_path):
    s = settings(data_dir=tmp_path)
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    hub.night_override = True
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    j = hub.upgrades.queue("Weather tile", "x")
    j.update(status="failed", reason="the tests failed"); up.write_json(hub.upgrades.dir / f"{j['id']}.json", j)
    await hub.tick()
    assert phone.ws.of("upgrade")[0]["text"] == 'Upgrade "Weather tile" failed: the tests failed.'
    assert not wall.ws.of("upgrade")


@pytest.mark.asyncio
async def test_hows_my_upgrade_going(tmp_path):
    assert parse("how's my upgrade going?").name == "upgrades"
    assert parse("Hey Sterling, how is the upgrade doing").name == "upgrades"
    s = settings(data_dir=tmp_path)
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    hub.upgrades.queue("Weather tile", "x")
    await hub.say(phone, "how's my upgrade going")
    assert phone.ws.of("msg")[-1]["text"] == 'Upgrade "Weather tile" is queued.'


@pytest.mark.asyncio
async def test_upgrades_only_proposed_from_georges_own_chat(tmp_path):
    from sterling.home import Room
    s = settings(data_dir=tmp_path)
    assert "request_change" not in [t["name"] for t in tools_for(Room(), upgrades=False)]
    mem = Memory(":memory:")
    b = Brain(Actions(FakeHome(s), mem, s, Upgrades(tmp_path / "u")), mem, s, client=object())
    b._from_george = False
    r = await b._tool("request_change", {"title": "x", "details": "y"})
    assert not r.ok and mem.approvals() == []
