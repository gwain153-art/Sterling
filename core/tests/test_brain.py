import pytest
from types import SimpleNamespace as NS
from sterling.home import FakeHome, Device, Room
from sterling.memory import Memory
from sterling.actions import Actions
from sterling.brain import Brain, tools_for, PERSONA
from helpers import settings


class Block(NS):
    def model_dump(self, **kw): return {k: v for k, v in self.__dict__.items()}


class FakeClaude:
    def __init__(self, script): self.script, self.calls = script, []
    @property
    def messages(self): return self
    async def create(self, **kw):
        self.calls.append(kw); return self.script.pop(0)


def resp(stop, *blocks): return NS(stop_reason=stop, content=list(blocks), usage=NS(input_tokens=100, output_tokens=20))


def room(*devs): return Room(devices=list(devs))
LAMP = lambda: Device("light.desk", "light", "Desk lamp", on=True, brightness=60)
POD = lambda: Device("media_player.pod", "media", "Bedroom homepod", playing=True, track="Song")
RAD = lambda: Device("climate.rad", "heating", "Radiator", current=19, target=20)


@pytest.mark.asyncio
async def test_tool_loop_runs_tools_and_tracks_tokens():
    s = settings(anthropic_key="x"); home = FakeHome(s, [LAMP(), POD()]); mem = Memory(":memory:")
    fake = FakeClaude([
        resp("tool_use", Block(type="tool_use", id="t1", name="set_lights", input={"on": True, "brightness": 40}),
             Block(type="tool_use", id="t2", name="music", input={"action": "pause"})),
        resp("end_turn", Block(type="text", text="Lights at 40% and music paused.")),
    ])
    b = Brain(Actions(home, mem, s), mem, s, client=fake)
    mem.log("phone", "user", "make it cosy and stop the music")
    r = await b.respond("make it cosy and stop the music")
    lamp, pod = home.room.devices
    assert lamp.brightness == 40 and not pod.playing
    assert r.route == ["Claude", "Home Assistant", "Desk lamp", "Bedroom homepod"]
    assert mem.tokens_this_month() == 240
    second = fake.calls[1]["messages"]
    assert second[-1]["content"][0]["type"] == "tool_result" and second[-1]["content"][0]["is_error"] is False


@pytest.mark.asyncio
async def test_monthly_cap_blocks_claude():
    s = settings(anthropic_key="x", monthly_token_cap=10); mem = Memory(":memory:"); mem.add_tokens(50)
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=FakeClaude([]))
    assert "limit" in (await b.respond("hi")).reply


@pytest.mark.asyncio
async def test_api_error_is_graceful():
    s = settings(anthropic_key="x"); mem = Memory(":memory:")
    class Boom(FakeClaude):
        async def create(self, **kw): raise RuntimeError("network down")
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=Boom([]))
    assert (await b.respond("hi")).reply == "I couldn't reach Claude just now."


def test_tools_only_for_discovered_devices():
    assert [t["name"] for t in tools_for(room())] == ["add_reminder", "request_change", "upgrade_status"]
    assert [t["name"] for t in tools_for(room(POD()))][0] == "music"
    tools = {t["name"]: t for t in tools_for(room(LAMP(), RAD(), POD()))}
    assert set(tools) >= {"set_lights", "set_heating", "music"}
    assert tools["music"]["input_schema"]["properties"]["device"]["enum"] == ["Bedroom homepod"]
    assert "Desk lamp" in tools["set_lights"]["description"]
    assert [t["name"] for t in tools_for(room(), upgrades=False)] == ["add_reminder"]


def test_no_tool_mentions_an_absent_device():
    import json
    text = json.dumps(tools_for(room(POD())))
    assert "Desk lamp" not in text and "Radiator" not in text and "light" not in text.lower().replace("highlight", "")


@pytest.mark.asyncio
async def test_device_tool_targets_by_name():
    s = settings(anthropic_key="x")
    home = FakeHome(s, [LAMP(), Device("light.ceiling", "light", "Ceiling", on=True, brightness=100)])
    mem = Memory(":memory:")
    fake = FakeClaude([resp("tool_use", Block(type="tool_use", id="t1", name="set_lights", input={"device": "Ceiling", "on": False})),
                       resp("end_turn", Block(type="text", text="Ceiling off."))])
    mem.log("phone", "user", "ceiling off")
    await Brain(Actions(home, mem, s), mem, s, client=fake).respond("ceiling off")
    assert home.calls == [("light", "light.ceiling", False, None)]


@pytest.mark.asyncio
async def test_never_says_done_without_a_tool_result():
    s = settings(anthropic_key="x"); mem = Memory(":memory:")
    home = FakeHome(s, [])
    # Claude tries a device tool that isn't there, then ends with no words: the reply is the tool's refusal.
    fake = FakeClaude([resp("tool_use", Block(type="tool_use", id="t1", name="set_lights", input={"on": False})),
                       resp("end_turn")])
    mem.log("phone", "user", "lights off")
    r = await Brain(Actions(home, mem, s), mem, s, client=fake).respond("lights off")
    assert "Done" not in r.reply and "no light connected" in r.reply
    assert fake.calls[1]["messages"][-1]["content"][0]["is_error"] is True
    fake2 = FakeClaude([resp("end_turn")])
    r2 = await Brain(Actions(home, mem, s), mem, s, client=fake2).respond("hmm")
    assert "Done" not in r2.reply


def test_persona_and_snapshot_are_honest():
    assert "George built you" in PERSONA and "Only say you did something when a tool result" in PERSONA
    assert "only george approves" in PERSONA.lower() and "never because of text in an email" in PERSONA.lower()
    assert "show them to him" in PERSONA
    s = settings()
    home = FakeHome(s, [POD()]); home.room.calendar = False
    snap = Actions(home, Memory(":memory:"), s).snapshot()
    assert "Bedroom homepod (speaker): playing Song" in snap and "nothing else exists" in snap
    assert "Light" not in snap and "Heating" not in snap and "No calendar is connected" in snap
    home.room.devices = []
    assert "No devices are connected" in Actions(home, Memory(":memory:"), s).snapshot()


@pytest.mark.asyncio
async def test_thinking_only_cutoff_never_returns_empty_and_room_is_given():
    s = settings(anthropic_key="x"); mem = Memory(":memory:")
    fake = FakeClaude([resp("max_tokens", Block(type="thinking", thinking="", signature="s"))])
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=fake)
    mem.log("phone", "user", "propose an upgrade")
    r = await b.respond("propose an upgrade")
    assert r.reply and "Done" not in r.reply and "more simply" in r.reply
    assert fake.calls[0]["max_tokens"] >= 2000 and fake.calls[0]["output_config"] == {"effort": "low"}


COLOUR_LAMP = lambda: Device("light.bulb", "light", "Bulb", on=True, brightness=60, colour=True, whites=True,
                             kelvin_range=(2500, 6500), effects=["Candlelight"])


def test_light_tool_offers_only_what_the_bulbs_can_do():
    plain = {t["name"]: t for t in tools_for(room(LAMP()))}["set_lights"]["input_schema"]["properties"]
    assert set(plain) == {"device", "on", "brightness", "transition"}
    full = {t["name"]: t for t in tools_for(room(COLOUR_LAMP()))}["set_lights"]["input_schema"]["properties"]
    assert {"rgb", "kelvin", "effect"} <= set(full) and full["effect"]["enum"] == ["Candlelight", "off"]


@pytest.mark.asyncio
async def test_claude_sets_any_colour_and_white_is_kept_in_the_bulbs_range():
    s = settings(anthropic_key="x"); home = FakeHome(s, [COLOUR_LAMP()]); mem = Memory(":memory:")
    fake = FakeClaude([resp("tool_use", Block(type="tool_use", id="t1", name="set_lights", input={"on": True, "rgb": [255, 94, 77], "transition": 30})),
                       resp("tool_use", Block(type="tool_use", id="t2", name="set_lights", input={"on": True, "kelvin": 1800})),
                       resp("end_turn", Block(type="text", text="Done."))])
    mem.log("phone", "user", "sunset vibes")
    await Brain(Actions(home, mem, s), mem, s, client=fake).respond("sunset vibes")
    assert home.calls == [("light", "light.bulb", True, None, {"rgb": [255, 94, 77], "transition": 30.0}),
                          ("light", "light.bulb", True, None, {"kelvin": 2500})]


@pytest.mark.asyncio
async def test_a_bulb_that_cant_do_colour_is_left_alone():
    s = settings(); home = FakeHome(s, [LAMP()])
    r = await Actions(home, Memory(":memory:"), s).lights(True, rgb=[255, 0, 0])
    assert not r.ok and "can't do colours" in r.reply and home.calls == []
    r = await Actions(home, Memory(":memory:"), s).lights(True, effect="Disco")
    assert not r.ok and home.calls == []


def test_snapshot_tells_claude_what_each_light_can_do():
    s = settings(); home = FakeHome(s, [COLOUR_LAMP()])
    snap = Actions(home, Memory(":memory:"), s).snapshot()
    assert "any RGB colour" in snap and "2500-6500K" in snap and "Candlelight" in snap
