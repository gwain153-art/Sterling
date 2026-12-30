"""The music goes down while he and Sterling talk, and always comes back; and England's bank holidays."""
import datetime as dt

import pytest

from sterling import bankholidays
from sterling.actions import Actions
from sterling.home import HomeError
from sterling.hub import Client
from helpers import FakeWS
from test_proactive import make, settle


async def talking(volume=40, playing=True):
    hub = make([])
    d = hub.home.room.of("media")[0]
    d.playing, d.volume = playing, volume
    voice = Client(FakeWS(), "voice")
    await hub.join(voice)
    async def mode(m):
        await hub.handle(voice, {"t": "mode", "mode": m})
        await settle(hub)
    return hub, d, voice, mode


@pytest.mark.asyncio
async def test_down_while_it_listens_and_speaks_and_back_after():
    hub, d, _, mode = await talking()
    await mode("listening")
    assert d.volume == 12 and f"volume 40%" in hub.actions.snapshot()   # Claude is told what he set
    await mode("speaking")
    assert d.volume == 12
    await mode("idle")
    assert d.volume == 40 and hub.actions.ducked is None


@pytest.mark.asyncio
@pytest.mark.parametrize("how", [dict(volume=8), dict(playing=False)])
async def test_quiet_or_stopped_music_is_left_alone(how):
    hub, d, _, mode = await talking(**how)
    was = d.volume
    await mode("listening")
    assert d.volume == was and hub.actions.ducked is None


@pytest.mark.asyncio
async def test_a_volume_he_asks_for_meanwhile_is_kept():
    hub, d, _, mode = await talking()
    await mode("listening")
    await hub.actions.set_volume(65)
    await mode("speaking")
    await mode("idle")
    assert d.volume == 65


@pytest.mark.asyncio
async def test_volume_up_counts_from_what_he_had():
    hub, d, _, mode = await talking()
    await mode("listening")
    await hub.actions.music("volume_up")
    assert d.volume >= 40 and hub.actions.ducked is None


@pytest.mark.asyncio
async def test_turned_on_the_speaker_itself_meanwhile_is_kept():
    hub, d, _, mode = await talking()
    await mode("listening")
    d.volume = 25
    await mode("idle")
    assert d.volume == 25 and hub.actions.ducked is None


@pytest.mark.asyncio
async def test_it_comes_back_if_the_voice_goes_or_sterling_restarts():
    hub, d, voice, mode = await talking()
    await mode("listening")
    hub.drop(voice)
    await settle(hub)
    assert d.volume == 40
    await hub.join(voice)
    await mode("listening")
    hub.actions = hub.brain.a = Actions(hub.home, hub.mem, hub.s)   # as after a restart
    hub.voice_mode = "idle"
    await hub.tick()
    assert d.volume == 40


@pytest.mark.asyncio
async def test_if_home_assistant_fails_it_tries_again():
    hub, d, _, mode = await talking()
    await mode("listening")
    real = hub.home.set_volume
    async def broken(*a): raise HomeError("no answer")
    hub.home.set_volume = broken
    await mode("idle")
    assert hub.actions.ducked
    hub.home.set_volume = real
    await hub.tick()
    assert d.volume == 40 and hub.actions.ducked is None


def test_bank_holidays():
    y26, y27 = bankholidays.year(2026), bankholidays.year(2027)
    assert sorted(y26) == [dt.date(2026, *x) for x in ((1, 1), (4, 3), (4, 6), (5, 4), (5, 25), (8, 31), (12, 25), (12, 28))]
    assert sorted(y27) == [dt.date(2027, *x) for x in ((1, 1), (3, 26), (3, 29), (5, 3), (5, 31), (8, 30), (12, 27), (12, 28))]
    assert y26[dt.date(2026, 12, 28)] == "in place of Boxing Day"
    assert "Friday 1 January (New Year's Day)" in bankholidays.line(dt.date(2026, 12, 30))
    assert "today, Monday 28 December" in bankholidays.line(dt.date(2026, 12, 28)) and bankholidays.line(dt.date(2026, 7, 1)) == ""
