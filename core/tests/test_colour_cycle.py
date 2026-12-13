"""The colour cycle: a light fades round the colours, over and over, until it's stopped or the light is changed."""
import asyncio
import pytest
from sterling.actions import Actions, CYCLE_COLOURS
from sterling.brain import Brain, tools_for
from sterling.home import FakeHome, Device, Room, HomeError
from sterling.hub import Hub
from sterling.memory import Memory
from helpers import settings, Block, FakeClaude, resp

BULB = lambda: Device("light.bulb", "light", "Bedroom light", on=True, brightness=60, colour=True)
LAMP = lambda: Device("light.desk", "light", "Desk lamp", on=True, brightness=60)


async def quick(_):
    await asyncio.sleep(0)


async def steps(n):
    for _ in range(n):
        await asyncio.sleep(0)


def make(*devs):
    s = settings()
    home = FakeHome(s, list(devs) or [BULB()])
    return Actions(home, Memory(":memory:"), s), home


@pytest.mark.asyncio
async def test_cycle_fades_through_the_colours_and_round_again():
    a, home = make()
    r = await a.colour_cycle(True, 80, 3, sleep=quick)
    assert r.ok and r.reply == "Bedroom light fading through colours at 80%, 3s per colour."
    await steps(len(CYCLE_COLOURS) + 1)
    sent = [c[4]["rgb"] for c in home.calls]
    assert sent[:len(CYCLE_COLOURS) + 1] == CYCLE_COLOURS + [CYCLE_COLOURS[0]]   # pink back to red
    assert home.calls[0] == ("light", "light.bulb", True, 80, {"rgb": CYCLE_COLOURS[0], "transition": 0})
    assert all(c[3] == 80 and c[4]["transition"] == 3 for c in home.calls[1:])
    assert "colour cycle running, 3s per colour" in a.snapshot()
    assert (await a.colour_cycle(False)).reply == "Colour cycle stopped."
    n = len(home.calls)
    await steps(5)
    assert len(home.calls) == n and a.cycle is None and "colour cycle" not in a.snapshot()
    assert not (await a.colour_cycle(False)).ok


@pytest.mark.asyncio
async def test_any_other_light_change_stops_the_cycle():
    for change in ({"on": False}, {"on": True, "rgb": [0, 0, 255]}):
        a, home = make()
        await a.colour_cycle(True, sleep=quick)
        task = a.cycle["task"]
        await steps(2)
        await a.lights(target=None, **change)
        await steps(2)
        assert a.cycle is None and task.cancelled()
        assert home.calls[-1][2] is change["on"]   # the change was the last thing sent


@pytest.mark.asyncio
async def test_alarm_wake_light_takes_over_from_the_cycle():
    s = settings()
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    await hub.actions.colour_cycle(True, 50, sleep=quick)
    await steps(2)
    await hub.actions.wake_light()
    await steps(3)
    assert hub.actions.cycle is None
    assert hub.home.calls[-1][3:] == (100, {"kelvin": 2700, "transition": 60})


@pytest.mark.asyncio
async def test_speed_is_kept_in_range_and_plain_bulbs_are_left_alone():
    a, home = make()
    await a.colour_cycle(True, seconds=0.1, sleep=quick)
    assert a.cycle["seconds"] == 1
    a._stop_cycle()
    a, home = make(LAMP())
    r = await a.colour_cycle(True)
    assert not r.ok and "can't do colours" in r.reply and home.calls == [] and a.cycle is None


@pytest.mark.asyncio
async def test_cycle_ends_quietly_if_home_assistant_goes():
    a, home = make()
    await a.colour_cycle(True, sleep=quick)

    async def gone(*_):
        raise HomeError("offline")
    home.set_light = gone
    await steps(3)
    assert a.cycle is None


@pytest.mark.asyncio
async def test_claude_gets_the_tool_only_for_colour_lights():
    assert "colour_cycle" not in {t["name"] for t in tools_for(Room(devices=[LAMP()]))}
    tool = {t["name"]: t for t in tools_for(Room(devices=[BULB()]))}["colour_cycle"]
    assert {"on", "brightness", "seconds", "device"} <= set(tool["input_schema"]["properties"])
    s = settings(anthropic_key="x"); home = FakeHome(s, [BULB()]); mem = Memory(":memory:")
    fake = FakeClaude([resp("tool_use", Block(type="tool_use", id="t1", name="colour_cycle", input={"on": True, "brightness": 80})),
                       resp("end_turn", Block(type="text", text="Fading through colours."))])
    a = Actions(home, mem, s)
    mem.log("phone", "user", "light fading through colours at 80")
    await Brain(a, mem, s, client=fake).respond("light fading through colours at 80")
    assert a.cycle and a.cycle["seconds"] == 5
    a._stop_cycle()
