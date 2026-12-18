"""Slow or stuck music never holds up anything else (17 December 2026: "Sophie's here" froze Sterling for 142 s)."""
import asyncio

import pytest

from sterling import actions as actions_mod
from sterling.home import Device, FakeHome, HomeError
from sterling.hub import Client, Hub
from sterling.memory import Memory
from helpers import FakeWS, settings

SLOW = "music_assistant.play_media: ReadTimeout"


class SlowHome(FakeHome):
    """Music waits for `gate`, then fails with `error` (or plays, if there isn't one)."""
    def __init__(self, s):
        super().__init__(s, [Device("light.bed", "light", "Bedroom light", colour=True),
                             Device("media.sb", "media", "Soundbar", search=True)])
        self.gate, self.error, self.asked = asyncio.Event(), None, []

    async def play_music(self, entity, query, media_type=None, radio=False, enqueue="replace"):
        self.asked.append(query)
        await self.gate.wait()
        if self.error:
            raise HomeError(self.error)
        await super().play_music(entity, query, media_type, radio, enqueue)


@pytest.fixture
def hub(monkeypatch):
    monkeypatch.setattr(actions_mod, "MUSIC_GRACE", 0.02)
    s = settings()
    return Hub(s, SlowHome(s), Memory(":memory:"))


async def join(hub, kind):
    c = Client(FakeWS(), kind)
    await hub.join(c)
    return c


async def settle():
    for _ in range(20):
        await asyncio.sleep(0)


@pytest.mark.asyncio
async def test_the_lights_work_while_a_song_is_stuck_loading(hub):
    voice, wall = await join(hub, "voice"), await join(hub, "wall")
    await asyncio.wait_for(hub.say(voice, "Sophie's here"), 1)
    assert "hasn't started yet" in voice.ws.of("msg")[-1]["text"]
    assert hub.home.room.of("light")[0].on
    await asyncio.wait_for(hub.say(wall, "lights off"), 1)
    assert not hub.home.room.of("light")[0].on and hub.actions.music_loading()
    hub.home.gate.set(); await settle()
    assert hub.home.room.of("media")[0].playing and not wall.ws.of("proactive")   # it started: nothing more to say


@pytest.mark.asyncio
async def test_a_late_failure_is_told_once_and_nothing_is_sent_again(hub):
    voice, wall = await join(hub, "voice"), await join(hub, "wall")
    hub.home.error = SLOW
    await hub.say(voice, "Sophie's here")
    hub.home.gate.set(); await settle()
    assert len(hub.home.asked) == 1                            # no retries on top of Music Assistant's own
    assert len(wall.ws.of("proactive")) == 1 and "limiting requests" in wall.ws.of("proactive")[0]["text"]
    assert len(voice.ws.of("speak")) == 1
    await hub.say(voice, "Sophie's here")                      # straight away again: told, but Spotify is left alone
    assert len(hub.home.asked) == 1 and "limiting requests" in voice.ws.of("msg")[-1]["text"]


@pytest.mark.asyncio
async def test_a_private_chats_failure_stays_off_the_wall_and_silent(hub):
    phone, wall, voice = await join(hub, "phone"), await join(hub, "wall"), await join(hub, "voice")
    hub.home.error = SLOW
    await hub.say(phone, "Sophie's here", private=True)
    hub.home.gate.set(); await settle()
    assert phone.ws.of("proactive") and not wall.ws.of("proactive") and not voice.ws.of("speak")


@pytest.mark.asyncio
async def test_asking_twice_while_it_loads_sends_one_request(hub):
    c = await join(hub, "wall")
    await hub.say(c, "Sophie's here"); await hub.say(c, "Sophie's here")
    assert len(hub.home.asked) == 1


@pytest.mark.asyncio
async def test_a_new_request_replaces_the_one_loading(hub):
    a = hub.actions
    await a.play_music("One", "track"); await a.play_music("Two", "track")
    hub.home.gate.set(); await settle()
    assert [c[2] for c in hub.home.calls if c[0] == "play_music"] == ["Two"]


@pytest.mark.asyncio
async def test_queueing_waits_for_the_song_that_is_loading(hub):
    a = hub.actions
    await a.play_music("One", "album"); await a.play_music("Two", "album", enqueue="add")
    assert hub.home.asked == ["One"]
    hub.home.gate.set(); await settle()
    assert [c[2] for c in hub.home.calls if c[0] == "play_music"] == ["One", "Two"]


@pytest.mark.asyncio
async def test_pausing_or_stopping_the_alarm_drops_music_still_loading(hub):
    a = hub.actions
    await a.play_music("One", "track"); await a.music("pause")
    await a.ring_alarm({"id": 1}); assert a.music_loading()
    await a.stop_alarm()
    hub.home.gate.set(); await settle()
    assert not [c for c in hub.home.calls if c[0] == "play_music"]


class RestartHost:
    """The host helper: restarting Music Assistant frees Spotify (clears the home's error) unless `fixes` is False."""
    available = True
    def __init__(self, home, fixes=True): self.home, self.fixes, self.asked = home, fixes, []
    async def ask(self, op, **a):
        self.asked.append((op, a.get("service")))
        if self.fixes:
            self.home.error = None
        return {"ok": True, "text": "Restarted music-assistant."}


def restarts(hub, fixes=True):
    async def nap(_): pass
    hub.actions._sleep, hub.actions.host = nap, RestartHost(hub.home, fixes)
    hub.home.gate.set()
    return hub.actions.host


@pytest.mark.asyncio
async def test_stuck_music_restarts_music_assistant_and_plays_without_telling_george(hub):
    host, wall = restarts(hub), await join(hub, "wall")
    hub.home.error = SLOW
    await hub.say(wall, "Sophie's here"); await settle()
    assert host.asked == [("restart", "music-assistant")]
    assert len(hub.home.asked) == 2 and hub.home.room.of("media")[0].playing
    assert "Playing Earned It" in wall.ws.of("msg")[-1]["text"] and not wall.ws.of("proactive")


@pytest.mark.asyncio
async def test_only_one_restart_per_request_and_none_again_within_a_couple_of_minutes(hub):
    host, a = restarts(hub, fixes=False), hub.actions
    hub.home.error = "music_assistant.play_media -> 500 too many simultaneous streams"
    r = await a.play_music("One", "track", radio=True)
    assert not r.ok and "still didn't after I restarted Music Assistant" in r.reply
    assert host.asked == [("restart", "music-assistant")]
    a._busy_until = 0
    assert not (await a.play_music("Two", "track")).ok and len(host.asked) == 1   # too soon for another
    a._ma_restarted -= actions_mod.MA_RESTART_GAP; a._busy_until = 0
    await a.play_music("Three", "track")
    assert len(host.asked) == 2


@pytest.mark.asyncio
async def test_a_stuck_playback_command_restarts_and_retries_once(hub):
    host, sent = restarts(hub), []
    async def stuck_once(entity, action):
        sent.append(action)
        if len(sent) == 1:
            raise HomeError("media_player.media_pause: ReadTimeout")
    hub.home.music = stuck_once
    assert (await hub.actions.music("pause")).ok
    assert sent == ["pause", "pause"] and host.asked == [("restart", "music-assistant")]


@pytest.mark.asyncio
async def test_other_music_failures_do_not_restart_anything(hub):
    host = restarts(hub, fixes=False)
    hub.home.error = "music_assistant.play_media -> 404 not found"
    assert not (await hub.actions.play_music("Nothing by that name", "track")).ok
    assert host.asked == [] and len(hub.home.asked) == 1


@pytest.mark.asyncio
async def test_slow_music_does_not_hold_up_reminders(hub):
    c = await join(hub, "phone")
    async def stuck(): await asyncio.Event().wait()
    hub.actions.watch_music = stuck
    await asyncio.wait_for(hub.tick(), 1)
    hub.mem.add_reminder("Bins", 1.0)
    await asyncio.wait_for(hub.tick(), 1)
    assert c.ws.of("reminder")
    hub._watching.cancel()
