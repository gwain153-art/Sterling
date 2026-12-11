import pytest
from types import SimpleNamespace as NS
from sterling.home import FakeHome
from sterling.memory import Memory
from sterling.actions import Actions
from sterling.brain import Brain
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

@pytest.mark.asyncio
async def test_tool_loop_runs_tools_and_tracks_tokens():
    s = settings(anthropic_key="x"); home = FakeHome(s); mem = Memory(":memory:")
    fake = FakeClaude([
        resp("tool_use", Block(type="tool_use", id="t1", name="set_lights", input={"on": True, "brightness": 40}),
             Block(type="tool_use", id="t2", name="music", input={"action": "pause"})),
        resp("end_turn", Block(type="text", text="Done. Lights at 40% and music paused.")),
    ])
    b = Brain(Actions(home, mem, s), mem, s, client=fake)
    mem.log("phone", "user", "make it cosy and stop the music")
    r = await b.respond("make it cosy and stop the music")
    assert r.reply.startswith("Done") and home.room.brightness == 40 and not home.room.music_playing
    assert r.route == ["Claude", "Home Assistant", "Light", "Speaker"]
    assert mem.tokens_this_month() == 240
    second = fake.calls[1]["messages"]
    assert second[-1]["content"][0]["type"] == "tool_result"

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

@pytest.mark.asyncio
async def test_device_names_come_from_settings():
    from sterling.brain import tools_for
    s = settings(light_name="Desk lamp", media_name="HomePod"); home = FakeHome(s); mem = Memory(":memory:")
    a = Actions(home, mem, s)
    assert (await a.music("pause")).route == ["Home Assistant", "HomePod"]
    assert (await a.lights(True)).route == ["Home Assistant", "Desk lamp"]
    assert "HomePod" in next(t for t in tools_for(s) if t["name"] == "music")["description"]
    assert "Music on the HomePod" in a.snapshot() and "Desk lamp:" in a.snapshot()
