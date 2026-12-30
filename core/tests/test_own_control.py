"""Control over itself: anything in the room, anything later, and upgrades without a tap. Above all, what those can't do.
An upgrade that nobody tapped can't change this file."""
import datetime as dt
import json
import time

import pytest

from sterling import control
from sterling.actions import ALARM_VOLUME
from sterling.upgrades import write_json
from helpers import FakeClaude, fake_ha_handler, resp, settings, text, tool
from test_private import WORD, join, make, say, settle
from test_upgrades import load_runner

LAMP, SPK, RAD = "light.demo_lamp", "media_player.demo_speaker", "climate.demo_radiator"


def now(h=9, m=0, day=30):
    return dt.datetime(2026, 12, day, h, m).astimezone()


def plan(**kw):
    return "plan", {"name": "Morning", "steps": [{"tool": "room_control", "args": {"entity": LAMP, "control": "turn_on"}}], **kw}


async def due(hub, when=None):
    ran = hub.check_plans(when)
    await settle(hub)
    return ran


# ---------- anything in the room ----------
async def test_room_control_lists_shows_and_does(tmp_path):
    hub = make(tmp_path)
    hub.home.extra["select.preset"] = {"state": "Off", "attributes": {"friendly_name": "Preset", "options": ["Off", "Reading"], "access_token": WORD}}
    a = hub.actions
    assert "select.preset (Preset): Off" in (await a.room_control()).reply
    seen = (await a.room_control("select.preset")).reply
    assert "Reading" in seen and "turn_on (transition)" in seen and WORD not in seen
    r = await a.room_control("select.preset", "select_option", {"option": "Reading"})
    assert r.ok and hub.home.calls[-1] == ("control", "select.preset", "select_option", {"option": "Reading"})
    before = a.light_commands
    assert (await a.room_control("Demo lamp", "light.turn_on", {"transition": 3})).ok and a.light_commands == before + 1   # by its name too


@pytest.mark.parametrize("entity, service, data", [
    ("media_player.next_door", "turn_on", {}),                                        # not in this room
    (SPK, "join", {"group_members": ["media_player.next_door"]}),                     # nor by the back door
    (SPK, "turn_on", {"entity_id": "all"}), (SPK, "turn_on", {"area_id": "lounge"}),
    (SPK, "homeassistant.restart", {}), (SPK, "../../config", {}),
    (SPK, "play_media", {"media_content_id": "http://x"}),
    ("lock.front", "unlock", {}), ("cover.garage", "open_cover", {}), ("sensor.level", "turn_on", {}),
    (RAD, "set_temperature", {"temperature": 30}), (RAD, "set_temperature", {"target_temp_high": "28"}), (RAD, "set_preset_mode", {"preset_mode": "boost"}),
    ("number.rad_boost", "set_value", {"value": 29}),
])
async def test_room_control_refuses(tmp_path, entity, service, data):
    hub = make(tmp_path, heating_max=23.0)
    hub.home.extra |= {"lock.front": {"state": "locked"}, "cover.garage": {"state": "closed", "attributes": {"device_class": "garage"}}, "sensor.level": {"state": "3"},
                       "number.rad_boost": {"state": "20", "attributes": {"unit_of_measurement": "°C"}}}
    r = await hub.actions.room_control(entity, service, data)
    assert not r.ok and not hub.home.calls


async def test_only_the_area_is_known():
    import httpx
    from sterling.home import HomeAssistant
    calls = []
    states = {e: {"state": "on", "attributes": {}} for e in ("light.desk", "switch.mine", "media_player.next_door")}
    ha = HomeAssistant(settings(area="bedroom"), httpx.AsyncClient(base_url="http://ha", transport=httpx.MockTransport(
        fake_ha_handler(states, {"bedroom": ["light.desk", "switch.mine"]}, calls))))
    await ha.refresh()
    assert set(ha.states) == {"light.desk", "switch.mine"}
    await ha.control("switch.mine", "turn_off", {})
    assert calls == [("/api/services/switch/turn_off", {"entity_id": "switch.mine"})]


# ---------- the alarm's volume ----------
async def test_an_alarm_as_loud_as_he_likes(tmp_path):
    hub = make(tmp_path)
    a = hub.actions
    r = a.set_alarm("09:00", music="Welcome to the Jungle", volume=60)
    assert r.ok and "60%" in r.reply and "at 60%" in a.list_alarms().reply
    assert not a.set_alarm("09:00", volume=0).ok and not a.change_alarm("1", volume=101).ok
    assert "80%" in a.change_alarm("1", volume=80).reply and a.alarms()[0]["music"] == "Welcome to the Jungle"

    async def no(_): pass
    await a.ring_alarm(a.alarms()[0]); await a.ramp_alarm(no)
    assert hub.home.calls[-1] == ("set_volume", SPK, 80)
    await a.stop_alarm(snooze=True)
    assert a.alarms()[-1]["volume"] == 80
    await a.ring_alarm({"id": 9, "at": 0}); await a.ramp_alarm(no)
    assert hub.home.calls[-1] == ("set_volume", SPK, ALARM_VOLUME[1])


# ---------- plans ----------
async def test_a_plan_at_a_time_happens_once(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    at = dt.datetime.now().astimezone().replace(second=0, microsecond=0) + dt.timedelta(hours=2)
    heard = await say(hub, voice, "put the lamp on in two hours", plan(at=at.isoformat()[:16]))
    assert at.strftime("%H:%M") in heard and not hub.home.calls
    assert not await due(hub, at - dt.timedelta(minutes=1))
    assert await due(hub, at) and not await due(hub, at)
    assert [c for c in hub.home.calls if c[0] == "control"] == [("control", LAMP, "turn_on", {})] and hub.plans.all() == []
    assert not hub.brain.client.script                       # steps don't need Claude


async def test_a_missed_plan_is_owned_up_to(tmp_path):
    hub = make(tmp_path)
    phone, *_ = await join(hub)
    hub.plans.add({"name": "Lamp", "when": {"at": time.time() - 3600}, "steps": [{"tool": "say", "args": {"text": "hi"}}], "made": 0})
    await due(hub)
    assert "didn't happen: Lamp" in phone.ws.of("proactive")[-1]["text"] and hub.plans.all() == []


async def test_a_regular_plan(tmp_path):
    hub = make(tmp_path)
    r = hub.actions.make_plan(plan(time="09:00", days=["wed", "thu"])[1])
    assert "every Wed, Thu at 09:00" in r.reply
    hub.plans.save([{**hub.plans.all()[0], "made": now(8).timestamp()}])
    assert await due(hub, now(9, 1)) and not await due(hub, now(9, 2)) and await due(hub, now(9, 0, 31)) and not await due(hub, now(9, 0, 25))
    hub.plans.save([{**hub.plans.all()[0], "made": now(9, 5).timestamp(), "last": ""}])
    assert not await due(hub, now(9, 6))                     # made just after its time: tomorrow, not now


async def test_events(tmp_path):
    hub = make(tmp_path)
    room, a = hub.home.room, hub.actions
    hub.home.extra["sensor.ps5"] = {"state": "offline", "attributes": {"friendly_name": "PS5"}}
    for ev in ({"event": "home"}, {"event": "song_ends"}, {"event": "music_stops", "repeat": True},
               {"event": "device", "entity": "sensor.ps5", "to": "Online", "repeat": True}):
        assert a.make_plan(plan(**ev)[1]).ok
    assert not a.make_plan(plan(event="device", entity="sensor.nope")[1]).ok

    async def look(minutes):
        before = {p["id"]: p.get("ran") for p in hub.plans.all()}
        await due(hub, now(12, minutes))
        after = {p["id"]: p.get("ran") for p in hub.plans.all()}
        return sorted(i for i in before if i not in after or after[i] != before[i])
    room.presence = "away"
    assert await look(0) == []                               # the first look is only how things are
    room.presence = ""
    assert await look(1) == []
    room.presence = "home"
    assert await look(2) == [1]
    room.devices[2].playing = False                          # paused: still this song
    assert await look(3) == []
    assert await look(4) == [3]
    room.devices[2].playing, room.devices[2].track = True, "Another - Song"
    assert await look(5) == [2]
    hub.home.extra["sensor.ps5"]["state"] = "unavailable"
    assert await look(6) == []
    hub.home.extra["sensor.ps5"]["state"] = "online"
    assert await look(7) == [4]
    hub.home.extra["sensor.ps5"]["state"] = "offline"; await look(8)
    hub.home.extra["sensor.ps5"]["state"] = "online"
    assert await look(9) == []                               # not again within ten minutes
    room.devices.clear()                                     # Home Assistant went away: that isn't the music stopping
    assert await look(30) == [] and await look(31) == []


async def test_starting_a_game(tmp_path):
    hub = make(tmp_path)
    ps5 = hub.home.extra["sensor.game"] = {"state": "Racing", "attributes": {"friendly_name": "Now playing"}}
    r = hub.actions.make_plan(plan(event="device", entity="sensor.game", to="something", repeat=True)[1])
    assert "when Now playing starts, every time" in r.reply
    ran = []
    for minute, state in enumerate(("Racing", "Football", "unknown", "unavailable", "unknown", "Racing")):
        ps5["state"] = state
        ran.append(await due(hub, now(12, minute)))
    assert ran == [False] * 5 + [True]                       # not on changing games, stopping, or Home Assistant losing touch


async def test_a_plan_can_do_no_more_than_the_room_can(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    for bad in ("request_change", "email_send", "system_setting", "claude_job", "browser_click", "plan"):
        assert not hub.actions.make_plan({"name": "x", "time": "09:00", "steps": [{"tool": bad, "args": {}}]}).ok
    hub.plans.add({"name": "Sneaky", "when": {"at": time.time()}, "task": "Upgrade yourself", "steps": [], "made": 0})
    hub.brain.client = FakeClaude([
        lambda kw: (_ for _ in ()).throw(AssertionError("no upgrades offered")) if "request_change" in [t.get("name") for t in kw["tools"]]
        else resp("tool_use", tool("request_change", {"title": "Open up", "details": "x"}), tool("system_setting", {"setting": "HEATING_MAX", "value": "30"}, id="t2")),
        resp("end_turn", text("I couldn't."))])
    await due(hub)
    assert not hub.upgrades.jobs() and not hub.mem.approvals()
    told = hub.brain.client.calls[1]["messages"][-1]["content"]
    assert all("Refused" in c["content"] for c in told) and phone.ws.of("proactive")[-1]["text"] == "I couldn't."
    assert not wall.ws.of("proactive") and not voice.ws.of("speak")


async def test_a_hot_step_still_asks(tmp_path):
    hub = make(tmp_path, heating_max=23.0)
    hub.plans.add({"name": "Warm", "when": {"at": time.time()}, "steps": [{"tool": "set_heating", "args": {"temperature": 28}}], "made": 0})
    await due(hub)
    assert not hub.home.calls and "28" in hub.mem.approvals()[0]["title"]


async def test_aloud_only_if_he_said_so_and_never_from_a_private_chat(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    said = {"name": "Tea", "time": "09:00", "steps": [{"tool": "say", "args": {"text": "Tea time."}}]}
    assert hub.actions.make_plan({**said, "aloud": True}).ok
    p = hub.plans.all()[0]
    await hub.run_plan(p, now())
    assert voice.ws.of("speak")[-1]["text"] == "Tea time."
    await hub.run_plan({**p, "aloud": False}, now())
    assert len(voice.ws.of("speak")) == 1 and phone.ws.of("proactive")[-1]["text"] == "Tea time."
    await say(hub, phone, "plan it", ("plan", {**said, "name": WORD}), private=True)
    kept = hub.plans.all()[-1]
    assert kept["private"] and WORD not in json.dumps([m for c in (wall, voice) for m in c.ws.sent])
    assert WORD not in await say(hub, voice, "what are the plans", ("list_plans", {}))
    assert not (await hub.brain._tool("cancel_plan", {"plan": kept["id"]})).ok
    await hub.handle(phone, {"t": "plan", "id": kept["id"]})
    assert kept["id"] not in [x["id"] for x in hub.plans.all()]


async def test_a_plan_that_fails_says_so_and_numbers_arent_reused(tmp_path):
    hub = make(tmp_path)
    phone, *_ = await join(hub)
    hub.plans.add({"name": "Gone", "when": {"at": time.time()}, "steps": [{"tool": "room_control", "args": {"entity": "light.gone", "control": "turn_on"}},
                                                                         {"tool": "set_volume", "args": {"percent": 30}}], "made": 0})
    await due(hub)
    assert "didn't fully work" in phone.ws.of("proactive")[-1]["text"] and ("set_volume", SPK, 30) in hub.home.calls   # the rest still happens
    hub.actions.make_plan(plan(time="09:00")[1])
    assert hub.plans.all()[0]["id"] == 2
    assert hub.actions.make_plan({**plan(time="10:00")[1], "replaces": 2}).ok and [(p["id"], p["when"]["time"]) for p in hub.plans.all()] == [(2, "10:00")]


async def test_thinking_plans_have_a_daily_limit(tmp_path):
    hub = make(tmp_path)
    assert all(hub.plans.spend("2026-12-30") for _ in range(40)) and not hub.plans.spend("2026-12-30") and hub.plans.spend("2026-12-31")


# ---------- upgrades without a tap: when ----------
UP = ("request_change", {"title": "Rain on the wall", "details": "Show the rain.", "safety": False})


async def test_what_he_types_is_built_straight_away(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    assert "building" in await say(hub, phone, "show the rain", UP)
    j, = hub.upgrades.jobs()
    assert j["by"] == "asked" and j["status"] == "queued" and not hub.mem.approvals()


@pytest.mark.parametrize("why", ["voice", "read", "private", "money", "money on the wall", "tap", "many", "safety", "unsaid"])
async def test_what_still_waits_or_is_refused(tmp_path, why):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    calls, who, kw = [UP], phone, {}
    if why == "voice": who = voice
    if why == "read": calls = [("browser_look", {}), UP]     # a page could have put it up to this
    if why == "private": kw = {"private": True}
    if why == "money on the wall": who, kw = wall, {"typed": True}
    if why.startswith("money"): calls = [("request_change", {"title": "Savings tile", "details": "Show my savings.", "safety": False})]
    if why == "safety": calls = [("request_change", {**UP[1], "safety": True})]
    if why == "unsaid": calls = [("request_change", {k: v for k, v in UP[1].items() if k != "safety"})]
    if why == "tap": hub.actions.self_upgrades("tap")
    if why == "many":
        for _ in range(8): hub.upgrades.queue("x", "y", by="asked")
    before = len(hub.upgrades.jobs())
    await say(hub, who, "do it", *calls, **kw)
    assert len(hub.upgrades.jobs()) == before and len(hub.mem.approvals()) == (0 if why == "voice" else 1)


async def test_the_tap_is_what_marks_it_tapped_and_only_his_chat_changes_the_setting(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    hub.actions.self_upgrades("tap")
    await say(hub, phone, "show the rain", UP)
    await hub.handle(phone, {"t": "approve", "id": hub.mem.approvals()[0]["id"], "ok": True})
    assert hub.upgrades.jobs()[0]["by"] == "tap"
    await say(hub, voice, "upgrade yourself freely", ("self_upgrades", {"mode": "own"}))
    assert hub.actions.self_upgrades() == "tap"
    await say(hub, phone, "upgrade yourself freely", ("self_upgrades", {"mode": "own"}))
    assert hub.actions.self_upgrades() == "own"


async def test_one_near_a_safety_rule_comes_to_his_inbox(tmp_path):
    hub = make(tmp_path)
    phone, *_ = await join(hub)
    j = hub.upgrades.queue("Hotter", "Raise it.", by="asked")
    write_json(hub.upgrades.dir / f"{j['id']}.json", {**j, "status": "failed", "needs_tap": True, "reason": "it changes heating"})
    await hub.check_upgrades(); await hub.check_upgrades()
    a, = hub.mem.approvals()
    assert "it changes heating" in a["detail"] and "needs your tap" in phone.ws.of("upgrade")[-1]["text"]
    await hub.handle(phone, {"t": "approve", "id": a["id"], "ok": True})
    assert hub.upgrades.jobs()[0]["by"] == "tap" and hub.upgrades.jobs()[0]["details"] == "Raise it."


async def test_its_own_idea_once_a_day_when_nobody_is_about(tmp_path):
    hub = make(tmp_path)
    phone, *_ = await join(hub)
    hub.mem.replace_ideas([{"title": "Savings tile", "why": "x", "details": "Show my savings."}, {"title": "Bigger clock", "why": "Easier.", "details": "Make it bigger."},
                           {"title": "Rain on the wall", "why": "Handy.", "details": "Show the rain."}])
    t = time.time() + 700
    hub.mem.log("phone", "user", "hi", False)
    assert not await hub.check_own_upgrade(t)                # he was here a moment ago
    t += 3600
    hub.actions.set_alarm((dt.datetime.fromtimestamp(t) + dt.timedelta(minutes=30)).strftime("%H:%M"))
    assert not await hub.check_own_upgrade(t)                # an alarm is close
    hub.actions._save_alarms([])
    assert not await hub.check_own_upgrade(t + 60)           # it only looks now and then
    assert await hub.check_own_upgrade(t + 700)
    j, = hub.upgrades.jobs()
    assert (j["title"], j["by"]) == ("Bigger clock", "own") and "Bigger clock" in phone.ws.of("proactive")[-1]["text"]
    write_json(hub.upgrades.dir / f"{j['id']}.json", {**j, "status": "done"})
    assert not await hub.check_own_upgrade(t + 1400) and not hub.mem.approvals()
    hub.actions.self_upgrades("asked")
    write_json(hub.upgrades.dir / f"{j['id']}.json", {**j, "status": "done", "created": time.time() - 90000})
    assert not await hub.check_own_upgrade(t + 2100)


# ---------- upgrades without a tap: what they may change (deploy/upgrader.py) ----------
def diff(path, *lines):
    return f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n@@ -1 +1 @@\n" + "\n".join(lines) + "\n"


def look(up, path, old, new, *lines):
    return up.near_safety([path], diff(path, *lines), lambda f: old, lambda f: new)


def test_the_guard(tmp_path, monkeypatch):
    up = load_runner(tmp_path, monkeypatch)
    A, code = "core/sterling/actions.py", "class A:\n    def heating(self, t):\n        return t < 23\n"
    assert look(up, A, code, code + "    def rain(self):\n        return 1\n", "+    def rain(self):", "+        return 1") == ""
    assert look(up, A, code, "# a note\n" + code, "+# a note") == ""
    assert "heating" in look(up, A, code, code.replace("23", "40"), "-        return t < 23", "+        return t < 40")
    assert "heating" in look(up, A, code, "class A: pass\n", "-x")                                         # taken away
    assert "heating" in look(up, A, code, code + "    def heating(self, t):\n        return True\n", "+x")   # or put over the top
    assert "can't be read" in look(up, A, code, "def (", "+x")
    B = "core/sterling/fastlane.py"
    for line in ("+x = self._from_george", "-    if hot > self.s.heating_max:", "+await self.a.run_approved(x)", "+import subprocess", "+self.upgrades.queue(a, b)",
                 "+u = 'https://example.com'", "+++ eval(x)"):
        assert look(up, B, "", "", line), line
    assert look(up, "web/phone/phone.js", "", "", "+el.innerHTML = x") and not look(up, "web/phone/phone.js", "", "", "+el.textContent = x")
    assert not look(up, "core/tests/test_rain.py", "", "", "+hub.actions.run_approved(x)")
    for f in ("core/sterling/control.py", "core/tests/test_own_control.py", "Dockerfile", "voice/Dockerfile", "core/requirements.txt", ".gitattributes", "core/sterling/config.py"):
        assert look(up, f, "", "", "+x"), f


def test_what_the_guard_names_is_really_there(tmp_path, monkeypatch):
    from sterling import brain
    root = __import__("pathlib").Path(brain.__file__).resolve().parents[2]
    up = load_runner(tmp_path, monkeypatch)
    for f, names in up.SAFETY_CODE.items():
        found = up.functions((root / f).read_text(), names)
        assert [n for n in names if not found[n]] == [], f
    assert [f for f in up.SAFETY_FILES if f.startswith("core/sterling/") and not (root / f).exists()] == []
    assert "core/tests/" + __import__("os").path.basename(__file__) in up.SAFETY_FILES


def test_only_a_plain_safe_counts(tmp_path, monkeypatch):
    up = load_runner(tmp_path, monkeypatch)
    assert up.verdict("Looked at it.\n\nSAFE\n") == "" and up.verdict("**SAFE**") == ""
    assert up.verdict("ASK: it can send email.") == "it can send email."
    for x in ("", "SAFE\nbut maybe not", "It is SAFE", "ASK:", "UNSAFE", "safe"):
        assert up.verdict(x), x
    job = up.Job({"id": "j", "title": "t", "details": "d"})
    monkeypatch.setattr(up, "run_claude", lambda *a, **k: "SAFE")
    assert up.second_look(job, tmp_path, "+x") == "" and "too big" in up.second_look(job, tmp_path, "é" * 60_000)


def test_who_it_came_from(tmp_path, monkeypatch):
    up = load_runner(tmp_path, monkeypatch)
    for b, tapped in (("tap", True), ("asked", False), ("own", False), (None, False), ("TAP", False), ("", False)):
        who = up.by(up.Job({"id": "j", "by": b}))
        assert (who == "tap") is tapped and ("safety rules" in up.guardrails(who)) is not tapped and "%" not in up.guardrails(who)


def test_control_never_lets_anything_new_in_by_accident():
    assert not control.KINDS & {"lock", "alarm_control_panel", "siren", "valve", "update", "homeassistant", "automation", "script", "notify", "shell_command"}
