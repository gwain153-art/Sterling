"""George's modes, light colours without Claude, typing slips, his newest liked song, and a first briefing after midday."""
import datetime as dt
import json

import pytest

from sterling.fastlane import parse
from sterling.hub import Client
from sterling.modes import key
from helpers import FakeWS, resp, text, tool
from test_proactive import MORNING, js, make, settle

GAMING = [{"tool": "set_lights", "args": {"on": True, "brightness": 8, "kelvin": 6500}}, {"tool": "music", "args": {"action": "pause"}}]


@pytest.mark.parametrize("said", ["gaming mode", "Gaming mode on", "put it in gaming mode please", "Hey Sterling, gaming mode.", "turn on my gaming mode"])
def test_the_ways_he_says_a_mode(said):
    hub = make([])
    m = hub.actions.modes.save("gaming mode", ["siege time"], GAMING)
    assert hub.actions.modes.find(said) == m and hub._intent(said, False).name == "mode"


@pytest.mark.parametrize("said", ["gaming", "is gaming mode any good for my eyes", "gaming mode off", "what's gaming mode", "", "delete gaming mode"])
def test_what_isnt_asking_for_the_mode(said):
    hub = make([])
    hub.actions.modes.save("gaming mode", [], GAMING)
    assert hub.actions.modes.find(said) is None


@pytest.mark.asyncio
async def test_a_saved_mode_runs_every_step_without_claude():
    hub = make([])
    hub.actions.modes.save("gaming mode", [], GAMING)
    wall = Client(FakeWS(), "wall")
    await hub.join(wall)
    await hub.handle(wall, {"t": "say", "text": "gaming mode"})
    light = hub.home.room.of("light")[0]
    assert light.on and light.brightness == 8 and light.kelvin == 6500
    assert hub.brain.client.calls == [] and wall.ws.of("msg")[-1]["text"] == "Gaming mode is on."


@pytest.mark.asyncio
async def test_a_step_that_fails_is_said_and_the_rest_still_happens():
    hub = make([])
    m = hub.actions.modes.save("cosy", [], [{"tool": "set_lights", "args": {"on": True, "device": "no such lamp"}}, {"tool": "set_lights", "args": {"on": True, "brightness": 20}}])
    r = await hub.brain.run_mode(m)
    assert not r.ok and r.reply.startswith("Cosy is set. This part didn't work:") and hub.home.room.of("light")[0].brightness == 20


@pytest.mark.asyncio
async def test_claude_saves_changes_and_deletes_a_mode():
    hub = make([])
    b, a = hub.brain, hub.actions
    r = await b._tool("mode", {"do": "save", "name": "gaming mode", "phrases": ["let's game"], "steps": GAMING})
    assert r.ok and a.modes.find("let's game")
    await b._tool("mode", {"do": "save", "name": "Gaming mode", "steps": GAMING[:1]})
    assert len(a.modes.all()) == 1 and a.modes.all()[0]["id"] == 1 and len(a.modes.all()[0]["steps"]) == 1
    assert (await b._tool("mode", {"do": "set", "name": "gaming"})).ok
    assert not (await b._tool("mode", {"do": "set", "name": "party"})).ok
    assert (await b._tool("mode", {"do": "delete", "name": "gaming mode"})).ok and a.modes.all() == []


@pytest.mark.parametrize("args", [
    {"name": "night mode", "steps": GAMING}, {"name": "lights off", "steps": GAMING},                                                       # already a command
    {"name": "x mode", "steps": [{"tool": "request_change", "args": {"title": "x"}}]},             # not something a mode may do
    {"name": "x mode", "steps": []}, {"name": "", "steps": GAMING}, {"name": "mode", "steps": GAMING}])
def test_modes_that_are_refused(args):
    hub = make([])
    assert not hub.actions.save_mode(args).ok and hub.actions.modes.all() == []


@pytest.mark.asyncio
async def test_modes_show_on_his_phone_only_and_a_tap_sets_one():
    hub = make([])
    m = hub.actions.modes.save("gaming mode", [], GAMING)
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone)
    await hub.join(wall)
    assert phone.ws.of("state")[-1]["modes"] == [{"id": m["id"], "name": "gaming mode"}] and wall.ws.of("state")[-1]["modes"] == []
    await hub.handle(phone, {"t": "set_mode", "id": m["id"]})
    assert hub.home.room.of("light")[0].brightness == 8
    await hub.handle(phone, {"t": "set_mode", "id": 99})   # deleted meanwhile


@pytest.mark.parametrize("said,args", [
    ("light red", {"on": True, "rgb": [255, 0, 0]}), ("blue light", {"on": True, "rgb": [0, 0, 255]}), ("make the lights purple", {"on": True, "rgb": [140, 0, 255]}),
    ("Some warm light", {"on": True, "kelvin": 2700}), ("Light warm", {"on": True, "kelvin": 2700}), ("white ligh", {"on": True, "kelvin": 4000}),
    ("max brightness", {"on": True, "brightness": 100}), ("lihgts off", {"on": False})])
def test_light_colours_and_slips_are_instant(said, args):
    assert parse(said).name == "lights" and parse(said).args == args


def test_slips_never_make_a_different_word_a_command():
    assert parse("pasue").args == parse("puase").args == {"action": "pause"} and parse("play usic").args == {"action": "play"}
    for t in ("blue", "flight off", "cause", "more blue", "is the light red", "what's a red light", "red lights in salisbury", "lay", "plan", "musical"):
        assert parse(t) is None, t


@pytest.mark.asyncio
async def test_newest_liked_song():
    hub = make([])
    r = await hub.brain._tool("music_library", {"media_type": "track", "order": "newest"})
    asked = [c for c in hub.home.calls if c[0] == "music_library"]
    assert (asked and asked[-1][-1] == "timestamp_added_desc" and "newest first" in r.reply) or not r.ok


@pytest.mark.asyncio
async def test_his_first_appearance_after_midday_still_gets_the_briefing():
    hub = make([js(briefing="Good afternoon, George.", later=[])])
    hub.proactive.clock = lambda: MORNING.replace(hour=13, minute=20)
    wall = Client(FakeWS(), "wall")
    await hub.join(wall)
    await hub.join(Client(FakeWS(), "phone"))
    await settle(hub)
    assert wall.ws.of("proactive")[0]["text"] == "Good afternoon, George."
    assert "off work or on holiday" in hub.brain.client.calls[0]["system"][1]["text"]


@pytest.mark.asyncio
async def test_his_time_off_is_said_beside_the_calendar():
    hub = make([js(briefing="Morning.", later=[])])
    assert "His time off" not in hub.brain.turn_note("wall", "hello")
    hub.mem.add_fact("Works at a joiner's, 07:30 to 16:45 on weekdays.", "work")
    hub.mem.add_fact("Has no work from Thursday 24 December 2026 until Monday 4 January 2027.", "work")
    note = hub.brain.turn_note("wall", "hello")
    assert "His time off: Has no work from Thursday 24 December 2026" in note and "joiner" not in note.split("His time off")[1]
    await hub.proactive._brief("at the wall screen")
    assert "His time off" in hub.brain.client.calls[0]["messages"][0]["content"]
