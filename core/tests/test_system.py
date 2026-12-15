"""Deep Think, Sterling's control of its own systems, and the host helper's limits."""
import asyncio
import importlib.util
import json
from pathlib import Path

import pytest

from helpers import FakeClaude, FakeWS, resp, settings, text, tool
from sterling import host as host_mod
from sterling.brain import Brain, tools_for
from sterling.home import FakeHome
from sterling.hub import Client, Hub
from sterling.memory import Memory

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def hub(tmp_path, script=()):
    s = settings(data_dir=tmp_path, model="claude-sonnet-5-5")
    mem, home = Memory(tmp_path / "s.db"), FakeHome(s)
    h = Hub(s, home, mem)
    h.brain.client = FakeClaude(script)
    return h


class FakeHost:
    available = True
    def __init__(self, **answers): self.asked, self.answers = [], answers
    async def ask(self, op, **a):
        self.asked.append((op, a))
        return self.answers.get(op, {"ok": True, "text": "Done."})


# ---------- Deep Think ----------
async def test_deep_think_switches_the_chat_model_and_back(tmp_path):
    h = hub(tmp_path, [resp("end_turn", text("a")), resp("end_turn", text("b")), resp("end_turn", text("c"))])
    wall = Client(FakeWS(), "wall")
    await h.join(wall)
    assert wall.ws.of("state")[-1]["deep"] is False
    await h.say(wall, "why is the sky blue")
    await h.handle(wall, {"t": "deep", "on": True})
    assert wall.ws.of("state")[-1]["deep"] is True
    await h.say(wall, "why is the sky blue")
    await h.handle(wall, {"t": "deep", "on": False})
    await h.say(wall, "why is the sky blue")
    assert [c["model"] for c in h.brain.client.calls] == ["claude-sonnet-5-5", "claude-opus-5-5", "claude-sonnet-5-5"]
    assert wall.ws.of("state")[-1]["deep"] is False


async def test_deep_think_lasts_through_a_restart_and_is_charged_at_its_own_price(tmp_path):
    h = hub(tmp_path)
    h.actions.set_deep(True)
    again = hub(tmp_path, [resp("end_turn", text("x"), i=1_000_000, o=0)])
    assert again.snapshot()["deep"] is True
    await again.say(Client(FakeWS(), "phone"), "think about this")
    assert again.mem.usd_this_month() == pytest.approx(4.0)


# ---------- screen and system tools ----------
async def test_screen_control(tmp_path):
    h = hub(tmp_path)
    wall = Client(FakeWS(), "wall")
    await h.join(wall)
    r = await h.actions.screen_control(night="on", deep_think=True, reload=True)
    assert r.ok and h.night() and h.actions.deep() and wall.ws.of("reload")
    await h.actions.screen_control(night="auto")
    assert h.night_override is None
    assert not (await h.actions.screen_control()).ok


def test_system_tools_only_with_the_helper_and_settings_only_when_typed(tmp_path):
    room = FakeHome(settings()).room
    names = lambda **k: {t["name"] for t in tools_for(room, **k)}
    assert not {"system_status", "browser_open"} & names(system=True)
    typed, spoken = names(system=True, host=True), names(system=True, host=True, upgrades=False)
    assert {"system_status", "system_restart", "system_setting", "browser_click"} <= typed
    assert "system_setting" not in spoken and {"system_restart", "browser_fill"} <= spoken


async def test_spoken_setting_change_is_refused(tmp_path):
    h = hub(tmp_path)
    h.actions.host = FakeHost()
    h.brain._from_george = False
    assert not (await h.brain._tool("system_setting", {"setting": "PROACTIVE", "value": "off"})).ok
    assert h.actions.host.asked == []


async def test_safety_limits_wait_for_approval(tmp_path):
    h = hub(tmp_path)
    h.actions.host = fake = FakeHost()
    r = await h.actions.system_setting("MONTHLY_TOKEN_CAP", "8000000")
    assert r.ok and "Nothing has changed yet" in r.reply and fake.asked == []
    await h.approve(Client(FakeWS(), "phone"), h.mem.approvals()[0]["id"], True)
    assert fake.asked == [("set", {"key": "MONTHLY_TOKEN_CAP", "value": "8000000"})]
    await h.actions.system_setting("proactive", "off")
    assert fake.asked[-1] == ("set", {"key": "PROACTIVE", "value": "off"})
    assert not (await h.actions.system_setting("HA_TOKEN", "x")).ok


async def test_without_the_helper_it_says_so(tmp_path):
    h = hub(tmp_path)
    r = await h.actions.system_restart("voice")
    assert not r.ok and "isn't running" in r.reply


# ---------- the host helper ----------
@pytest.fixture
def helper(tmp_path, monkeypatch):
    monkeypatch.setenv("STERLING_REPO", str(tmp_path))
    monkeypatch.setenv("HOST_HELPER_SOCKET", str(tmp_path / "h.sock"))
    spec = importlib.util.spec_from_file_location("host_helper", DEPLOY / "host-helper.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    (tmp_path / ".env").write_text("# top\nSTERLING_PIN=4321\nVOICE_OUT=soundbar\nNIGHT_END=07:00\n")
    m.calls = []
    ok = lambda *a, **k: m.subprocess.CompletedProcess(a, 0, "", "")
    monkeypatch.setattr(m, "compose", lambda *a: (m.calls.append(a), ok())[1])
    monkeypatch.setattr(m, "later", lambda fn, *a: m.calls.append(("later",) + a))
    return m


def test_lists_match_the_helpers(helper):
    assert tuple(helper.SETTINGS) == host_mod.SETTINGS and helper.SERVICES == host_mod.SERVICES
    assert not [k for k in helper.SETTINGS if any(w in k for w in ("PIN", "KEY", "TOKEN", "SECRET")) and k != "MONTHLY_TOKEN_CAP"]


def test_helper_changes_one_setting_and_nothing_else(helper, tmp_path):
    assert helper.handle({"op": "set", "key": "VOICE_OUT", "value": "Jabra"})["ok"]
    assert (tmp_path / ".env").read_text() == "# top\nSTERLING_PIN=4321\nVOICE_OUT=jabra\nNIGHT_END=07:00\n"
    assert helper.calls == [("up", "-d", "--no-build", "--no-deps", "voice")]
    assert helper.handle({"op": "set", "key": "NIGHT_END", "value": "06:30"})["ok"] and helper.calls[-1][0] == "later"


@pytest.mark.parametrize("req", [
    {"op": "set", "key": "STERLING_PIN", "value": "1"}, {"op": "set", "key": "NIGHT_END", "value": "07:00\nSTERLING_PIN="},
    {"op": "set", "key": "VOICE_OUT", "value": "hw:0"}, {"op": "set", "key": "HEATING_MAX", "value": "99"},
    {"op": "set", "key": "MONTHLY_TOKEN_CAP", "value": "nan"}, {"op": "restart", "service": "sterling; rm -rf /"},
    {"op": "restart", "service": "--all"}, {"op": "run", "cmd": "ls"}, {"op": ["x"]}, {}, [], "x"])
def test_helper_refuses_everything_else(helper, tmp_path, req):
    before = (tmp_path / ".env").read_text()
    assert helper.handle(req)["ok"] is False
    assert (tmp_path / ".env").read_text() == before and helper.calls == []


def test_helper_wont_restart_sterling_during_an_upgrade(helper, tmp_path):
    jobs = tmp_path / "data" / "upgrades"
    jobs.mkdir(parents=True)
    (jobs / "a.json").write_text(json.dumps({"status": "deploying"}))
    assert "upgrade" in helper.handle({"op": "restart", "service": "sterling"})["error"]
    assert "upgrade" in helper.handle({"op": "set", "key": "PROACTIVE", "value": "off"})["error"]
    assert helper.handle({"op": "restart", "service": "soundbar"})["ok"]


async def test_core_talks_to_the_helper_over_its_socket(helper, tmp_path):
    import threading
    with helper.Server(str(tmp_path / "h.sock"), helper.Handler) as srv:
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        r = await host_mod.Host(tmp_path / "h.sock").ask("restart", service="soundbar")
        srv.shutdown()
    assert r == {"ok": True, "text": "Restarted soundbar."}
