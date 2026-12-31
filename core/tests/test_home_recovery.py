"""Home Assistant stops answering: reconnect, restart it if that isn't enough, try once more, and say what happened."""
import asyncio

import httpx
import pytest

from sterling import actions as actions_mod
from sterling.home import HA_RESTART_GAP, HomeAssistant, HomeError
from sterling.hub import Client, Hub
from sterling.memory import Memory
from helpers import FakeClaude, FakeWS, fake_ha_handler, resp, settings, text, tool

STATES = {
    "light.desk": {"state": "off", "attributes": {"friendly_name": "Desk lamp", "supported_color_modes": ["hs"]}},
    "light.shelf": {"state": "off", "attributes": {"friendly_name": "Shelf lamp", "supported_color_modes": ["hs"]}},
    "media_player.pod": {"state": "playing", "attributes": {"friendly_name": "Speaker", "volume_level": 0.3}},
    "weather.home": {"state": "cloudy", "attributes": {"temperature": 8}},
}


class House:
    """A pretend Home Assistant that can go down (`error` is raised for every request) and a host helper that restarts it."""
    available = True

    def __init__(self, fixes=True):
        self.calls, self.error, self.fixes, self.restarts, self.clients, self.gate = [], None, fixes, 0, 0, None
        self.stale = None   # a connection number that no longer works, though Home Assistant is fine
        self.base = fake_ha_handler(STATES, {"bedroom": ["light.desk", "light.shelf", "media_player.pod"]}, self.calls)

    def connect(self):
        self.clients += 1
        number = self.clients

        def handler(req):
            if self.error or number == self.stale:
                raise (self.error or httpx.ReadTimeout)("no answer", request=req)
            if req.url.path == "/api/config":
                return httpx.Response(200, json={"state": "RUNNING"})
            if req.url.path.endswith("get_forecasts"):
                return httpx.Response(200, json={"service_response": {"weather.home": {"forecast": [{"datetime": "2027-01-01", "condition": "rainy", "temperature": 9, "templow": 4}]}}})
            return self.base(req)
        return httpx.AsyncClient(base_url="http://ha", transport=httpx.MockTransport(handler))

    async def ask(self, op, **a):
        assert (op, a) == ("restart", {"service": "homeassistant"})
        self.restarts += 1
        if self.gate:
            await self.gate.wait()
        if self.fixes:
            self.error = None
        return {"ok": True, "text": "Restarted homeassistant."}

    def sent(self, entity="light.desk"):
        return [p.rsplit("/", 1)[1] for p, data in self.calls if data.get("entity_id") == entity]


async def make(fixes=True, script=()):
    house, s = House(fixes), settings(ha_url="http://ha", ha_token="tok", area="bedroom", anthropic_key="x")
    home = HomeAssistant(s, house.connect())
    home.connect = house.connect

    async def nap(_):
        await asyncio.sleep(0)
    home._sleep = nap
    hub = Hub(s, home, Memory(":memory:"))
    hub.actions._sleep, hub.actions.host = nap, house
    hub.brain.client = FakeClaude(script)
    await home.refresh()
    return hub, house


async def until(check):
    for _ in range(400):
        if check():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("it never happened")


@pytest.mark.asyncio
async def test_a_stale_connection_is_only_reconnected():
    hub, house = await make()
    house.stale = 1
    r = await hub.actions.patiently(hub.actions.lights(True, target="Desk lamp"))
    assert r.ok and "reconnected to it" in r.reply and house.restarts == 0
    assert house.sent() == ["turn_on"] and house.clients == 2 and hub.home.room.online


@pytest.mark.asyncio
@pytest.mark.parametrize("error", [httpx.ConnectError, httpx.ReadTimeout])
async def test_it_is_restarted_when_reconnecting_is_not_enough(error):
    hub, house = await make()
    house.error = error
    r = await hub.actions.patiently(hub.actions.lights(True, target="Desk lamp"))
    assert r.ok and "restarted it" in r.reply and house.restarts == 1
    assert house.sent() == ["turn_on"] and hub.home.room.online and hub.mem.pending() == []


@pytest.mark.asyncio
async def test_claude_is_told_it_is_still_down_and_each_light_is_noted_once():
    hub, house = await make(fixes=False, script=[resp("tool_use", tool("set_lights", {"on": True})), resp("end_turn", text("It's down."))])
    house.error = httpx.ConnectError
    await hub.brain.respond("lamps on please")
    told = hub.brain.client.calls[1]["messages"][-1]["content"][0]
    assert told["is_error"] and "still down" in told["content"] and "after I restarted it" in told["content"]
    assert [x["text"].split(" (")[0] for x in hub.mem.pending()] == ["Desk lamp: turn on", "Shelf lamp: turn on"]
    assert house.restarts == 1 and house.sent() == []
    house.error = None
    await hub.home.refresh()
    assert house.sent() == []   # back again, but nothing is sent by itself


@pytest.mark.asyncio
async def test_it_is_not_restarted_again_within_the_gap():
    hub, house = await make(fixes=False)
    house.error = httpx.ConnectError
    a, on = hub.actions, lambda: hub.actions.lights(True, target="Desk lamp")
    await a.patiently(on())
    hub.home._down_until = 0
    assert "already restarted it" in (await a.patiently(on())).reply and house.restarts == 1
    hub.home._down_until, hub.home._restarted = 0, hub.home._restarted - HA_RESTART_GAP
    await a.patiently(on())
    assert house.restarts == 2 and len(hub.mem.pending()) == 1


@pytest.mark.asyncio
async def test_a_newer_command_replaces_the_one_waiting_which_is_never_sent():
    hub, house = await make()
    house.error, house.gate = httpx.ConnectError, asyncio.Event()
    a = hub.actions
    on = asyncio.create_task(a.patiently(a.lights(True, target="Desk lamp")))
    await until(lambda: house.restarts)
    off = asyncio.create_task(a.patiently(a.lights(False, target="Desk lamp")))
    await asyncio.sleep(0.02)
    house.gate.set()
    assert "newer request" in (await on).reply and (await off).ok
    assert house.sent() == ["turn_off"] and house.restarts == 1 and hub.mem.pending() == []


@pytest.mark.asyncio
async def test_a_newer_command_replaces_the_unfinished_note_too():
    hub, house = await make(fixes=False)
    house.error, a = httpx.ConnectError, hub.actions
    await a.patiently(a.lights(True, target="Desk lamp"))
    await a.patiently(a.lights(False, target="Desk lamp"))
    assert [x["text"].split(" (")[0] for x in hub.mem.pending()] == ["Desk lamp: turn off"]
    house.error = None
    await a.patiently(a.lights(True, target="Shelf lamp"))
    assert len(hub.mem.pending()) == 1   # another light: nothing to do with it
    await a.patiently(a.lights(True, target="Desk lamp"))
    assert hub.mem.pending() == [] and house.sent() == ["turn_on"]


@pytest.mark.asyncio
async def test_a_tap_does_not_hold_up_the_next_one_and_the_screens_say_why(monkeypatch):
    monkeypatch.setattr(actions_mod, "HA_GRACE", 0.01)
    hub, house = await make()
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    house.error, house.gate = httpx.ConnectError, asyncio.Event()
    await asyncio.wait_for(hub.handle(phone, {"t": "device", "id": "light.desk", "action": "on"}), 2)
    assert "reconnecting" in phone.ws.of("msg")[-1]["text"]
    for c in (phone, wall):
        room = c.ws.of("state")[-1]["room"]
        assert room["online"] is False and len(room["devices"]) == 3   # the tiles stay, with the line on them
    await hub.home.refresh()                                           # as the background loop does: they still do
    assert len(hub.home.room.devices) == 3
    await asyncio.wait_for(hub.handle(phone, {"t": "device", "id": "light.desk", "action": "off"}), 2)
    house.gate.set()
    await until(lambda: house.sent())
    await until(lambda: phone.ws.of("state")[-1]["room"]["online"])
    assert house.sent() == ["turn_off"] and not phone.ws.of("proactive")


@pytest.mark.asyncio
async def test_a_tap_that_never_works_is_told_afterwards(monkeypatch):
    monkeypatch.setattr(actions_mod, "HA_GRACE", 0.01)
    hub, house = await make(fixes=False)
    phone = Client(FakeWS(), "phone")
    await hub.join(phone)
    house.error, house.gate = httpx.ConnectError, asyncio.Event()
    await hub.handle(phone, {"t": "device", "id": "light.desk", "action": "on"})
    house.gate.set()
    await until(lambda: phone.ws.of("proactive"))
    said = phone.ws.of("proactive")[-1]
    assert said["label"] == "Home Assistant" and "still down" in said["text"] and len(hub.mem.pending()) == 1


@pytest.mark.asyncio
async def test_the_colour_cycle_music_and_weather_recover_as_well():
    hub, house = await make()
    a = hub.actions
    for ask in (lambda: a.colour_cycle(True, target="Desk lamp"), lambda: a.music("pause"), lambda: a.weather()):
        house.error, hub.home._restarted = httpx.ConnectError, 0
        r = await a.patiently(ask())
        assert r.ok and "restarted it" in r.reply
    a._stop_cycle()
    assert house.restarts == 3 and "media_pause" in house.sent("media_player.pod")


@pytest.mark.asyncio
async def test_what_may_have_arrived_is_not_done_twice():
    """A skip that timed out may still have skipped, so only a refused connection is sent again."""
    hub, house = await make()
    house.stale = 1
    assert not (await hub.actions.patiently(hub.actions.music("next"))).ok
    assert house.sent("media_player.pod") == [] and house.clients == 2


@pytest.mark.asyncio
async def test_the_background_loop_never_waits_or_restarts_anything():
    hub, house = await make()
    house.error = httpx.ConnectError
    with pytest.raises(HomeError):
        await hub.home.set_light("light.desk", False)
    assert not (await hub.home.refresh()).online and house.restarts == 0


def test_the_tiles_say_it_is_reconnecting():
    web = settings().web_dir
    assert 'devSub(d) : "Home Assistant reconnecting"' in (web / "shared/fmt.js").read_text()
    for js in ("wall/dash.js", "phone/phone.js"):
        assert "tileSub(s, d)" in (web / js).read_text()
    for js in ("classic/wall/wall.js", "classic/phone/phone.js"):
        assert "Home Assistant reconnecting" in (web / js).read_text()
