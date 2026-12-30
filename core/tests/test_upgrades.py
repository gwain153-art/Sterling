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
         "core/tests/test_x.py": False, ".gitignore": False, "web/compose.yml": False,
         "core/CLAUDE.md": True, "CLAUDE.local.md": True, "web/claude.md": True, "core/.claude/skills/x/SKILL.md": True, ".dockerignore": True,
         "Dockerfile.dockerignore": True, "tailscale/x": True, "music-assistant/x": True, "deploy/café.sh": True}


@pytest.mark.parametrize("path,bad", CASES.items())
def test_forbidden_paths(path, bad):
    assert forbidden(path) is bad


def test_runner_has_the_same_rules(tmp_path, monkeypatch):
    r = load_runner(tmp_path, monkeypatch)
    assert r.FORBIDDEN == up.FORBIDDEN and r.ANYWHERE == up.ANYWHERE and r.COMPOSE_FILE.pattern == up.COMPOSE_FILE.pattern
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
    assert [j["status"] for j in hub.upgrades.jobs()] == ["rejected"]                    # kept, but never queued
    await hub.approve(phone, ap[0]["id"], True)
    jobs = [j for j in hub.upgrades.jobs() if j["status"] != "rejected"]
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


# ---------- removing and editing entries ----------
def _list_with(tmp_path):
    s = settings(data_dir=tmp_path)
    u = Upgrades(tmp_path / "u")
    a = Actions(FakeHome(s), Memory(":memory:"), s, u)
    spotify = u.queue("Connect Spotify", "x"); time.sleep(0.01)
    spotify.update(status="failed", reason="no login"); u.save(spotify)
    (u.dir / f"{spotify['id']}.log").write_text("log")
    tile = u.queue("Weather tile", "Add a weather tile"); time.sleep(0.01)
    tile.update(status="done"); u.save(tile)
    busy = u.queue("Bigger clock", "Make it bigger")
    return a, u, spotify, tile, busy


def test_remove_upgrade_by_title_or_number(tmp_path):
    a, u, spotify, tile, busy = _list_with(tmp_path)
    assert u.numbered() == '1. "Bigger clock" queued\n2. "Weather tile" done\n3. "Connect Spotify" failed'
    r = a.remove_upgrade("connect spotify")
    assert r.ok and r.changed and r.reply == 'Removed upgrade "Connect Spotify" (failed) from the list.'
    assert not (u.dir / f"{spotify['id']}.json").exists() and not (u.dir / f"{spotify['id']}.log").exists()
    assert a.remove_upgrade("2").reply == 'Removed upgrade "Weather tile" (done) from the list.'
    assert [j["title"] for j in u.jobs()] == ["Bigger clock"]
    assert not a.remove_upgrade("7").ok and not a.remove_upgrade("Nope").ok and not a.remove_upgrade("").ok


def test_in_progress_upgrade_needs_a_clear_yes_to_remove(tmp_path):
    a, u, spotify, tile, busy = _list_with(tmp_path)
    for status in ("queued", "running", "waiting"):
        busy.update(status=status); u.save(busy)
        r = a.remove_upgrade("Bigger clock")
        assert not r.ok and "haven't removed it" in r.reply and len(u.jobs()) == 3
    r = a.remove_upgrade("Bigger clock", confirm=True)
    assert r.ok and r.reply.startswith('Removed upgrade "Bigger clock" (waiting)') and len(u.jobs()) == 2


@pytest.mark.asyncio
async def test_an_upgrade_waiting_for_approval_can_be_withdrawn(tmp_path):
    s = settings(data_dir=tmp_path)
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    a = hub.actions
    a.request_change("Upgrade history memory with dates", "x")
    a.request_change("Bigger clock", "y")
    hub.mem.add_approval("Bedroom to 25°", "Above your limit", {"kind": "heating", "value": 25})
    aid = hub.mem.approvals()[0]["id"]
    b = Brain(a, hub.mem, s, client=object())
    b._from_george = False
    assert not (await b._tool("remove_upgrade", {"upgrade": "history memory"})).ok and len(hub.mem.approvals()) == 3
    b._from_george = True
    r = await b._tool("remove_upgrade", {"upgrade": "history memory"})
    assert r.ok and r.changed and r.reply.startswith('Withdrew upgrade "Upgrade history memory with dates" from the inbox.')
    assert [x["title"] for x in hub.snapshot()["approvals"]] == ["Upgrade: Bigger clock", "Bedroom to 25°"]
    await hub.approve(phone, aid, True)                               # a late tap on it does nothing
    assert hub.upgrades.jobs() == [] and not hub.mem.withdraw_approval(aid)
    assert not a.remove_upgrade("history memory").ok
    assert not a.remove_upgrade("Bedroom to 25°").ok                  # only upgrades
    assert a.remove_upgrade("Upgrade: Bigger clock").ok               # as the inbox shows it
    assert [x["title"] for x in hub.mem.approvals()] == ["Bedroom to 25°"]


def test_withdrawing_never_guesses_between_upgrades(tmp_path):
    a, u, spotify, tile, busy = _list_with(tmp_path)
    a.request_change("Clock colours", "x")
    r = a.remove_upgrade("clock")                                     # one waiting, one in the list
    assert not r.ok and '"Clock colours" waiting for approval (A1); "Bigger clock" in the upgrade list' in r.reply
    a.request_change("Weather tile on the wall", "x", anyway=True)
    assert a.remove_upgrade("Weather tile").reply == 'Removed upgrade "Weather tile" (done) from the list.'
    a.request_change("Bigger clock", "x", anyway=True)
    assert a.remove_upgrade("Bigger clock").reply.startswith("Withdrew")   # the same title: the waiting one first
    assert not a.remove_upgrade("Bigger clock").ok and len(u.jobs()) == 2  # the queued one still needs his yes
    assert [x["title"] for x in a.mem.approvals()] == ["Upgrade: Clock colours", "Upgrade: Weather tile on the wall"]


@pytest.mark.asyncio
async def test_a_private_one_is_only_withdrawn_from_a_private_chat(tmp_path):   # async: who's asking is kept to this test
    a, u, spotify, tile, busy = _list_with(tmp_path)
    a.asker = ("phone", True, False)
    a.request_change("Secret", "x")
    a.asker = ("phone", False, False)
    assert a.remove_upgrade("Secret").reply == "There's no upgrade matching 'Secret'." and len(a.mem.approvals()) == 1
    a.asker = ("phone", True, False)
    assert a.remove_upgrade("Secret").ok and a.mem.approvals() == []


@pytest.mark.asyncio
async def test_delete_that_one_finds_it_by_the_id_in_the_list(tmp_path):
    s = settings(data_dir=tmp_path)
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    hub.actions.self_upgrades("tap")
    b = Brain(hub.actions, hub.mem, s, client=object())
    b._from_george = True
    assert (await b._tool("request_change", {"title": "Rain on the wall", "details": "Show the rain."})).ok
    assert (await b._tool("upgrade_status", {})).reply == 'Waiting for his approval:\nA1. "Rain on the wall": Show the rain.'
    assert 'Upgrades waiting for his approval: A1 "Rain on the wall"' in hub.actions.snapshot()
    hub.upgrades.queue("Weather tile", "x")
    status = (await b._tool("upgrade_status", {})).reply
    assert 'A1. "Rain on the wall"' in status and '1. "Weather tile" queued' in status
    assert not (await b._tool("remove_upgrade", {"upgrade": "A7"})).ok
    assert (await b._tool("remove_upgrade", {"upgrade": "A1"})).reply.startswith('Withdrew upgrade "Rain on the wall"')
    assert hub.snapshot()["approvals"] == [] and "waiting for his approval" not in hub.actions.snapshot()
    hub.actions.request_change("Rain on the wall", "Show the rain.")
    assert hub.actions.remove_upgrade("wall rain").ok and hub.mem.approvals() == []    # close to the title will do


@pytest.mark.asyncio
async def test_one_waiting_for_approval_can_be_reworded(tmp_path):
    s = settings(data_dir=tmp_path)
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    a = hub.actions
    a.asker = ("phone", True, False)
    a.request_change("Rain on the wall", "Show the rain.")
    old = hub.mem.approvals()[0]["id"]
    a.asker = ("phone", False, False)
    assert not a.edit_upgrade(f"A{old}", title="Snow").ok                      # it was proposed in a private chat
    a.asker = ("phone", True, False)
    assert not a.edit_upgrade(f"A{old}").ok and "nothing changed" in a.edit_upgrade(f"A{old}", details="Show the rain.").reply
    r = a.edit_upgrade(f"A{old}", title="Rain on the phone")
    ap = hub.mem.approvals()
    assert r.ok and r.changed and [(x["title"], x["detail"], x["private"]) for x in ap] == [("Upgrade: Rain on the phone", "Show the rain.", 1)]
    await hub.approve(phone, old, True)                                        # a tap on the old words approves nothing
    assert hub.upgrades.jobs() == [] and len(hub.mem.approvals()) == 1
    a.asker = ("phone", True, False)
    assert a.edit_upgrade("Rain on the phone", details="Show rain and snow.").ok
    await hub.approve(phone, hub.mem.approvals()[0]["id"], True)
    assert [(j["title"], j["details"]) for j in hub.upgrades.jobs()] == [("Rain on the phone", "Show rain and snow.")]


@pytest.mark.asyncio
async def test_a_near_duplicate_is_flagged_before_its_proposed(tmp_path):
    a, u, spotify, tile, busy = _list_with(tmp_path)
    a.self_upgrades("tap")
    b = Brain(a, a.mem, a.s, client=object())
    b._from_george = True
    assert (await b._tool("request_change", {"title": "Rain on the wall", "details": "x"})).ok
    again = {"title": "Add the rain to the wall screen", "details": "y"}
    r = await b._tool("request_change", again)
    assert not r.ok and '"Rain on the wall" (A1) is waiting for approval' in r.reply and len(a.mem.approvals()) == 1
    assert not (await b._tool("request_change", {**again, "anyway": "yes"})).ok                  # only a real true
    r = await b._tool("request_change", {**again, "anyway": True})
    assert r.ok and "already a similar one" in r.reply and len(a.mem.approvals()) == 2
    assert '"Bigger clock" is queued' in a.request_change("Make the clock bigger", "x").reply    # approved, not built yet
    assert a.request_change("Connect Spotify", "x").ok                                           # that one failed: not open
    a.asker = ("phone", True, False)
    a.request_change("Secret button", "x")
    a.asker = ("phone", False, False)
    assert "similar" not in a.request_change("Secret button", "x").reply                         # never given away


def test_done_rejected_and_dropped_ones_arent_proposed_again(tmp_path):
    a, u, spotify, tile, busy = _list_with(tmp_path)
    what = "Dim the lamp slowly over twenty minutes once he says goodnight, then switch it off completely."
    u.reject("Sleep fade", what, time.time())
    assert '"Weather tile" is done and live' in a.request_change("Add a weather tile", "x").reply
    r = a.request_change("Goodnight dimming", what.replace("slowly", "gently"))       # another title, the same thing
    assert not r.ok and '"Sleep fade" was rejected' in r.reply and "resend_upgrade" in r.reply
    assert a.remove_upgrade("Connect Spotify").ok                                     # it failed, and he says to drop it
    assert '"Connect Spotify" was taken off the list by George' in a.request_change("Connect Spotify", "x").reply
    assert 'don\'t suggest again): "Connect Spotify"' in a.upgrade_status().reply
    assert a.mem.approvals() == [] and a.mem.last_ideas_batch() is None
    r = a.resend_upgrade("Sleep fade")
    assert r.ok and "similar" not in r.reply and len(a.mem.approvals()) == 1
    assert a.remove_upgrade("Bigger clock", confirm=True).ok and a.request_change("Bigger clock", "x").ok   # only cancelled


def test_edit_upgrade_title_and_details(tmp_path):
    a, u, spotify, tile, busy = _list_with(tmp_path)
    r = a.edit_upgrade("3", title="Spotify (old try)", details="Superseded by Music Assistant")
    assert r.ok and r.reply == 'Edited upgrade "Connect Spotify": changed the title from "Connect Spotify" to "Spotify (old try)" and details.'
    j = json.loads((u.dir / f"{spotify['id']}.json").read_text())
    assert j["title"] == "Spotify (old try)" and j["details"] == "Superseded by Music Assistant" and j["status"] == "failed"
    assert a.edit_upgrade("Weather tile", details="Add a weather tile").reply.endswith("nothing changed.")
    assert not a.edit_upgrade("Weather tile").ok
    r = a.edit_upgrade("Bigger clock", details="Make it huge and red")    # its details are what gets built
    assert not r.ok and "without your approval" in r.reply
    assert json.loads((u.dir / f"{busy['id']}.json").read_text())["details"] == "Make it bigger"


# ---------- rejected ones are kept, and can be sent again ----------
@pytest.mark.asyncio
async def test_a_rejected_upgrade_is_kept_and_can_be_sent_again(tmp_path, monkeypatch):
    s = settings(data_dir=tmp_path / "data")
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    a, details = hub.actions, "Make the clock bigger. " * 250      # longer than the inbox shows
    a.request_change("Bigger clock", details)
    aid = hub.mem.approvals()[0]["id"]
    asked = time.time() - 2 * 86400
    hub.mem._q("update approvals set ts=? where id=?", (asked, aid))
    await hub.approve(phone, aid, False)
    j = Upgrades(hub.upgrades.dir).jobs()[0]                         # read back from disk, as after a restart
    assert j["status"] == "rejected" and j["title"] == "Bigger clock" and j["details"] == details.strip()
    assert j["requested"] == asked and time.time() - j["rejected"] < 60
    status = a.upgrade_status().reply
    assert 'Upgrade "Bigger clock" was rejected.' in status
    assert f'1. "Bigger clock" rejected (requested {up.on_date(asked)}, rejected {up.on_date(j["rejected"])})' in status
    assert hub.snapshot()["upgrades"][0]["status"] == "rejected"
    await hub.tick()
    assert not phone.ws.of("upgrade")                                 # he did it himself: nothing to announce
    assert load_runner(tmp_path, monkeypatch).next_job() is None      # and the runner leaves it alone

    assert not a.edit_upgrade("1", details="Smaller").ok and not a.remove_upgrade("1").ok
    b = Brain(a, hub.mem, s, client=object())
    b._from_george = False
    assert not (await b._tool("resend_upgrade", {"upgrade": "1"})).ok and hub.mem.approvals() == []
    b._from_george = True
    assert (await b._tool("resend_upgrade", {"upgrade": "bigger clock"})).ok
    ap = hub.mem.approvals()
    assert [x["title"] for x in ap] == ["Upgrade: Bigger clock"]
    await hub.approve(phone, ap[0]["id"], True)
    assert [(x["status"], x["details"]) for x in hub.upgrades.jobs()] == [("queued", details.strip()), ("rejected", details.strip())]
    assert not a.resend_upgrade("1").ok                               # that's the queued one
    assert a.remove_upgrade("2", confirm=True).ok


@pytest.mark.asyncio
async def test_only_upgrades_are_kept_and_with_their_marks(tmp_path):
    s = settings(data_dir=tmp_path)
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    hub.mem.add_approval("Bedroom to 25°", "Above your limit", {"kind": "heating", "value": 25})
    hub.mem.add_approval("Upgrade: Secret", "x", {"kind": "upgrade", "title": "Secret", "details": "x"}, private=True)
    for ap in hub.mem.approvals():
        await hub.approve(phone, ap["id"], False)
    assert [j["title"] for j in hub.upgrades.jobs()] == ["Secret"]
    assert hub.upgrades.jobs(include_private=False) == []


def test_delete_ignores_odd_ids(tmp_path):
    u = Upgrades(tmp_path / "u" / "inner")
    u.dir.mkdir(parents=True)
    (tmp_path / "u" / "keep.json").write_text("{}")
    u.delete("../keep")
    assert (tmp_path / "u" / "keep.json").exists()


@pytest.mark.asyncio
async def test_upgrade_tools_from_chat(tmp_path):
    from sterling.home import Room
    names = [t["name"] for t in tools_for(Room())]
    assert "remove_upgrade" in names and "edit_upgrade" in names
    assert "remove_upgrade" not in [t["name"] for t in tools_for(Room(), upgrades=False)]
    a, u, spotify, tile, busy = _list_with(tmp_path)
    b = Brain(a, a.mem, a.s, client=object())
    status = (await b._tool("upgrade_status", {})).reply
    assert '3. "Connect Spotify" failed' in status
    assert not (await b._tool("remove_upgrade", {"upgrade": "Bigger clock", "confirm": "yes"})).ok   # only a real true
    b._from_george = False
    assert not (await b._tool("remove_upgrade", {"upgrade": "3"})).ok and len(u.jobs()) == 3
    assert not (await b._tool("edit_upgrade", {"upgrade": "3", "title": "x"})).ok
    b._from_george = True
    assert (await b._tool("remove_upgrade", {"upgrade": "3"})).ok and len(u.jobs()) == 2
    assert (await b._tool("edit_upgrade", {"upgrade": "Weather tile", "title": "Weather"})).ok
    assert u.jobs()[1]["title"] == "Weather"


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
