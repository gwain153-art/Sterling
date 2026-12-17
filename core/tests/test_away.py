"""Lights off when George is out: dimmed after 10 minutes away, then off, once per trip, and never in his way."""
import time

import pytest

from sterling.brain import tools_for
from sterling.home import FakeHome, HomeError, device_from_state
from sterling.hub import Client, Hub
from sterling.memory import Memory
from helpers import FakeWS, settings

LAMP = "light.demo_lamp"
DIM = ("light", LAMP, True, 10, {"transition": 30})
OFF = ("light", LAMP, False, None)


def make(mem=None):
    s = settings()
    hub = Hub(s, FakeHome(s), mem or Memory(":memory:"))
    hub.night_override = False
    hub.home.room.presence = "away"
    return hub


async def run(hub, *times):
    for t in times:
        await hub.check_away(t)


@pytest.mark.asyncio
async def test_dims_then_turns_off_after_ten_minutes_and_says_so():
    hub = make()
    wall, phone = Client(FakeWS(), "wall"), Client(FakeWS(), "phone")
    hub.clients += [wall, phone]
    await run(hub, 0, 590)
    assert hub.home.calls == []
    await run(hub, 600, 650)
    assert hub.home.calls == [DIM]
    await run(hub, 660, 670, 5000)
    assert hub.home.calls == [DIM, OFF]
    for c in (wall, phone):
        said = c.ws.of("proactive")
        assert len(said) == 1 and "turned it off" in said[0]["text"] and said[0]["speak"] is False
    assert "turned it off" in hub.mem.recent(1)[0]["text"]   # still in the chat when he opens the phone later
    lamp = next(d for d in hub.snapshot()["room"]["devices"] if d["id"] == LAMP)
    assert lamp["note"].startswith("Turned off at")
    hub.home.room.presence = "home"
    await run(hub, 5010)
    assert hub.home.calls == [DIM, OFF]                      # nothing comes on when he's back
    await hub.actions.lights(True)
    await run(hub, 5020)
    assert hub.actions.away_note() == {}


@pytest.mark.asyncio
@pytest.mark.parametrize("blip", ["home", ""])
async def test_gps_drift_or_an_unknown_location_restarts_the_wait(blip):
    hub = make()
    await run(hub, 0, 500)
    hub.home.room.presence = blip
    await run(hub, 510)
    hub.home.room.presence = "away"
    await run(hub, 520, 700, 1110)
    assert hub.home.calls == []
    await run(hub, 1120)
    assert hub.home.calls == [DIM]


@pytest.mark.asyncio
async def test_a_light_already_off_is_left_alone():
    hub = make()
    hub.home.room.find(LAMP).on, hub.home.room.find(LAMP).brightness = False, 0
    await run(hub, 0, 600, 700)
    assert hub.home.calls == [] and hub.mem.recent(5) == []


@pytest.mark.asyncio
async def test_his_own_light_commands_win_for_the_rest_of_the_trip():
    hub = make()
    await run(hub, 0)
    await hub.actions.lights(True, 60)            # from his phone, while out
    calls = list(hub.home.calls)
    await run(hub, 600, 700, 2000)
    assert hub.home.calls == calls

    hub = make()
    await run(hub, 0, 600)
    await hub.actions.lights(True, 60)            # turned back up after the dimming
    calls = list(hub.home.calls)
    await run(hub, 660, 2000)
    assert hub.home.calls == calls

    hub = make()
    await run(hub, 0, 600)
    hub.home.room.find(LAMP).brightness = 80      # changed outside Sterling
    await run(hub, 660, 2000)
    assert hub.home.calls == [DIM]


@pytest.mark.asyncio
async def test_coming_back_after_the_dimming_stops_it_there():
    hub = make()
    phone = Client(FakeWS(), "phone")
    hub.clients.append(phone)
    await run(hub, 0, 600)
    hub.home.room.presence = "home"
    await run(hub, 610, 620, 2000)
    assert hub.home.calls == [DIM]
    assert [("dimmed" in m["text"]) for m in phone.ws.of("proactive")] == [True]


@pytest.mark.asyncio
async def test_a_light_turned_on_from_afar_stays_on_through_a_restart():
    mem = Memory(":memory:")
    await run(make(mem), 0, 600, 660)
    hub = make(mem)                               # restarted; the lamp is on again and he's still out
    await run(hub, 1000, 1600, 1700)
    assert hub.home.calls == []
    hub.home.room.presence = "home"
    await run(hub, 1800)
    hub.home.room.presence = "away"               # the next trip counts again
    await run(hub, 2000, 2600)
    assert hub.home.calls == [DIM]


@pytest.mark.asyncio
async def test_waits_while_an_alarm_is_going_off():
    hub = make()
    hub.actions.ringing = {"id": 1, "speaker": None, "since": time.time(), "music": ""}
    await run(hub, 0, 600)
    assert hub.home.calls == []
    hub.actions.ringing = None
    await run(hub, 610)
    assert hub.home.calls == [DIM]


@pytest.mark.asyncio
async def test_tries_again_if_home_assistant_fails():
    hub = make()
    real = hub.home.set_light
    async def broken(*a, **k): raise HomeError("down")
    hub.home.set_light = broken
    await run(hub, 0, 600)
    hub.home.set_light = real
    await run(hub, 610)
    assert hub.home.calls == [DIM]


@pytest.mark.asyncio
async def test_a_light_that_only_does_on_and_off_still_goes_off():
    plug = {"entity_id": "light.plug", "state": "on", "attributes": {"supported_color_modes": ["onoff"]}}
    hub = make()
    hub.home.room.devices = [device_from_state(plug)]
    await run(hub, 0, 600)
    hub.home.room.devices = [device_from_state(plug)]   # Home Assistant still reports it as simply on
    await run(hub, 660)
    assert hub.home.calls[-1] == ("light", "light.plug", False, None)


@pytest.mark.asyncio
async def test_the_setting_switches_it_off():
    hub = make()
    wall, phone = Client(FakeWS(), "wall"), Client(FakeWS(), "phone")
    assert hub.snapshot()["away_light"] is True
    await hub.handle(wall, {"t": "away_light", "on": False})
    assert hub.actions.away_light()               # it's on his phone only
    await hub.handle(phone, {"t": "away_light", "on": False})
    assert hub.snapshot()["away_light"] is False
    await run(hub, 0, 600, 700)
    assert hub.home.calls == []
    assert (await hub.brain._tool("set_away_light", {"on": True})).ok and hub.actions.away_light()
    assert "set_away_light" in [t["name"] for t in tools_for(hub.home.room)]
    assert "Lights off when he's out: on" in hub.actions.snapshot()


@pytest.mark.asyncio
async def test_the_background_loop_runs_it():
    hub = make()
    wall = Client(FakeWS(), "wall")
    hub.clients.append(wall)
    await hub.tick()
    hub._away["since"] -= 600
    hub._out_since -= 600
    await hub.tick()
    assert hub.home.calls == [DIM]
    assert wall.ws.of("state")[-1]["screen_away"] is True
    hub.home.room.presence = "home"
    await hub.tick()
    assert wall.ws.of("state")[-1]["screen_away"] is False   # back to normal by itself


def test_the_wall_screen_goes_dark_after_ten_minutes_until_he_is_back():
    hub = make()
    hub.home.room.find(LAMP).on = False                      # whatever the lights are doing
    assert not hub.check_screen(0) and not hub.check_screen(590) and not hub.snapshot()["screen_away"]
    assert hub.check_screen(600) and hub.snapshot()["screen_away"]
    assert not hub.check_screen(5000) and hub.snapshot()["screen_away"]
    hub.home.room.presence = "home"
    assert hub.check_screen(5010) and not hub.snapshot()["screen_away"]


@pytest.mark.parametrize("blip", ["home", ""])
def test_the_screen_waits_for_ten_minutes_without_a_break(blip):
    hub = make()
    hub.check_screen(0)
    hub.home.room.presence = blip
    hub.check_screen(510)
    hub.home.room.presence = "away"
    assert not hub.check_screen(520) and not hub.check_screen(1110)
    assert hub.check_screen(1120)


def test_the_setting_covers_the_screen_too():
    hub = make()
    hub.check_screen(0), hub.check_screen(600)
    hub.actions.set_away_light(False)
    assert not hub.snapshot()["screen_away"]                 # bright again at once
    hub.check_screen(610), hub.check_screen(2000)
    assert not hub.screen_away
