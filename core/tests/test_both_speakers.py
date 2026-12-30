"""The soundbar and the HomePod together: one player for both, joined on each play, and never what an alarm uses."""
import json

import httpx
import pytest

from sterling.actions import Actions
from sterling.brain import tools_for
from sterling.home import Device, FakeHome, HomeAssistant, HomeError
from sterling.hub import Hub
from sterling.memory import Memory
from helpers import settings

BAR, BOTH, POD = "media_player.soundbar", "media_player.both", "media_player.bedroom"


class House:
    """Home Assistant with the soundbar, and the pair in the same area. What it's asked to do is in calls."""
    def __init__(self, joined=False, can_join=True):
        self.calls, self.can_join = [], can_join
        self.state = {BAR: ["idle", {"friendly_name": "Soundbar", "volume_level": .5}],
                      BOTH: ["idle", {"friendly_name": "Both speakers", "volume_level": .4, "group_members": [BOTH, POD] if joined else []}]}

    def __call__(self, req):
        path = req.url.path
        if path == "/api/template":
            t = json.loads(req.content)["template"]
            return httpx.Response(200, text=json.dumps([{"id": e, "entry": "x", "like": ""} for e in self.state] if "music_assistant" in t else list(self.state)))
        if path == "/api/states":
            return httpx.Response(200, json=[self.one(e) for e in self.state])
        if path.startswith("/api/states/"):
            return httpx.Response(200, json=self.one(path.rsplit("/", 1)[1]))
        if path.startswith("/api/services/"):
            service, data = path.rsplit("/", 1)[1], json.loads(req.content)
            self.calls.append((service, data))
            if service == "join" and not self.can_join:
                return httpx.Response(500, text="unavailable")
            return httpx.Response(200, json=[])
        return httpx.Response(200, json={})

    def one(self, e): return {"entity_id": e, "state": self.state[e][0], "attributes": self.state[e][1]}


async def home(house, **kw):
    s = settings(ha_url="http://ha", ha_token="tok", area="bedroom", **{"pair_player": BOTH, "pair_with": POD, **kw})
    h = HomeAssistant(s, httpx.AsyncClient(base_url="http://ha", transport=httpx.MockTransport(house)))
    await h.refresh()
    return h


def order(h): return [d.name for d in h.room.of("media")]


@pytest.mark.asyncio
async def test_playing_on_both_joins_them_and_pauses_the_plain_one():
    house = House()
    house.state[BAR][0] = "playing"
    h = await home(house)
    assert order(h) == ["Soundbar", "Both speakers"]
    await h.play_music(BOTH, "Mary")
    assert [c[0] for c in house.calls] == ["media_pause", "join", "volume_set", "volume_set", "play_media"]
    assert house.calls[0][1]["entity_id"] == BAR and house.calls[1][1] == {"entity_id": BOTH, "group_members": [POD]}
    assert order(h) == ["Both speakers", "Soundbar"] and not h.pair_apart


@pytest.mark.asyncio
async def test_already_joined_isnt_joined_again_and_adding_to_the_queue_touches_nothing_else():
    house = House(joined=True)
    h = await home(house)
    await h.play_music(BOTH, "Mary", enqueue="add")
    await h.play_music(BOTH, "Mary")
    assert [c[0] for c in house.calls] == ["play_media", "play_media"]


@pytest.mark.asyncio
async def test_a_homepod_that_wont_join_doesnt_stop_the_music():
    house = House(can_join=False)
    h = await home(house)
    await h.play_music(BOTH, "Mary")
    assert house.calls[-1][0] == "play_media" and h.pair_apart


@pytest.mark.asyncio
async def test_volume_goes_to_both_halves_but_skip_goes_to_the_pair_once():
    house = House(joined=True)
    h = await home(house)
    await h.music(BOTH, "volume_up")
    await h.music(BOTH, "next")
    await h.set_volume(BAR, 30)
    assert [(c[1]["entity_id"], c[1].get("volume_level")) for c in house.calls] == [(BOTH, .45), (POD, .65), (BOTH, None), (BAR, .3)]


@pytest.mark.asyncio
async def test_the_two_are_as_loud_as_each_other():
    """Same loudness, not the same number: 0.3 dB a point on AirPlay, 30 * log10 on the soundbar's player."""
    h = await home(House())
    assert [h._other_half(p) for p in (0, 5, 28, 40, 100)] == [0, 5, 45, 60, 100]
    h = await home(House(), pair_boost=5)
    assert [h._other_half(p) for p in (0, 28, 100)] == [0, 50, 100]
    assert all(h._other_half(p) <= h._other_half(p + 1) for p in range(100))


@pytest.mark.asyncio
async def test_the_one_he_is_using_stays_first_while_paused():
    house = House(joined=True)
    h = await home(house)
    house.state[BOTH] = ["playing", {**house.state[BOTH][1], "media_title": "Mary"}]
    await h.refresh()
    house.state[BOTH][0] = "idle"            # what a pause looks like on this kind of player
    await h.refresh()
    d = h.room.of("media")[0]
    assert d.pair and not d.playing and not d.idle   # paused, not run out: watch_music mustn't start it again
    await h.player_state(BOTH)
    assert not d.idle
    await h.transfer_music(BOTH, BAR)
    assert order(h)[0] == "Soundbar"


@pytest.mark.asyncio
async def test_without_a_pair_nothing_changes():
    house = House()
    h = await home(house, pair_player="", pair_with="")
    assert order(h) == ["Both speakers", "Soundbar"] and not any(d.pair for d in h.room.devices)
    await h.play_music(BAR, "Mary")
    await h.set_volume(BAR, 20)
    assert [c[0] for c in house.calls] == ["play_media", "volume_set"] and house.calls[1][1]["entity_id"] == BAR


def pair_hub(playing=BOTH):
    s = settings()
    kw = dict(search=True, ma_entry="x", can_shuffle=True, can_repeat=True, volume=40)
    devs = [Device(BOTH, "media", "Both speakers", pair=True, playing=playing == BOTH, track="Mary", **kw),
            Device(BAR, "media", "Soundbar", playing=playing == BAR, **kw)]
    return Hub(s, FakeHome(s, devs if playing == BOTH else devs[::-1]), Memory(":memory:"))


@pytest.mark.asyncio
async def test_skip_and_the_screens_follow_the_pair_but_alarms_dont():
    hub = pair_hub()
    a = hub.actions
    assert a.music_speaker().id == BOTH and a.alarm_speaker().id == BAR
    await a.music("next")
    assert ("music", BOTH, "next") in hub.home.calls
    snap = hub.snapshot("wall")
    assert [d["id"] for d in snap["room"]["devices"]] == [BOTH] and snap["volume"]["music"] == BOTH
    assert "plays on Soundbar" in a.set_alarm("09:00").reply
    await a.ring_alarm({"id": 1, "music": "Gym", "volume": 60})
    assert a.ringing["speaker"] == BAR
    a.cancel_music()


@pytest.mark.asyncio
async def test_he_is_told_if_only_the_soundbar_is_playing():
    a = pair_hub().actions
    a.home.pair_apart = "the other speaker"
    r = await a._play_now(a.room.find("Both speakers"), "Gym", "playlist", False)
    assert r.ok and "Only the Soundbar half" in r.reply
    assert "Only the Soundbar" not in (await a._play_now(a.room.find("Soundbar"), "Gym", "playlist", False)).reply
    a.cancel_music()


def test_claude_is_told_which_is_which():
    room = pair_hub().home.room
    prop = next(t for t in tools_for(room) if t["name"] == "play_music")["input_schema"]["properties"]["device"]
    assert prop["enum"] == ["Both speakers", "Soundbar"] and "HomePod" in prop["description"]
