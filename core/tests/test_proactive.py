"""Sterling speaking first: the morning briefing, heads-ups, the welcome home, and the limits on all of it."""
import asyncio
import datetime as dt
import json
import time

import pytest

from sterling.actions import Actions
from sterling.brain import Brain
from sterling.home import FakeHome
from sterling.hub import Client, Hub
from sterling.memory import Memory
from helpers import FakeClaude, FakeWS, resp, settings, text

MORNING = dt.datetime.now().replace(hour=8, minute=5, second=0, microsecond=0)


def make(script, **kw):
    s = settings(**{"anthropic_key": "x", "proactive": True, "ideas_auto": False, **kw})  # ideas would eat the scripted replies
    mem = Memory(":memory:")
    home = FakeHome(s)
    brain = Brain(Actions(home, mem, s), mem, s, client=FakeClaude(script))
    hub = Hub(s, home, mem, brain=brain)
    hub.night_override = False
    hub.proactive.clock = lambda: MORNING
    return hub


def js(**out):
    return resp("end_turn", text(json.dumps(out)))


async def settle(hub):
    for _ in range(20):
        await asyncio.sleep(0)
    if hub._tasks:
        await asyncio.gather(*list(hub._tasks))


@pytest.mark.asyncio
async def test_first_phone_open_of_the_morning_gets_a_spoken_briefing_once():
    hub = make([js(briefing="Morning, George. Cloudy and eight degrees; bins go out tonight.", later=[])])
    hub.mem.add_fact("Bins go out on Sunday nights.", "home")
    hub.mem.add_rule("Never mention the news.")
    wall, phone = Client(FakeWS(), "wall"), Client(FakeWS(), "phone")
    await hub.join(wall)
    await hub.join(phone)
    await settle(hub)
    said = wall.ws.of("proactive")
    assert len(said) == 1 and said[0]["speak"] is True and said[0]["label"] == "Briefing"
    assert phone.ws.of("proactive")[0]["text"].startswith("Morning, George")
    call = hub.brain.client.calls[0]
    assert "tools" not in call                        # it can only talk, never act
    assert "R1: Never mention the news." in call["system"][0]["text"]
    assert "Bins go out" in call["system"][2]["text"]
    assert "Weather now: cloudy, 8°C" in call["messages"][0]["content"]
    assert hub.mem.recent(5)[-1]["kind"] == "proactive"
    # a second visit the same morning says nothing new
    await hub.join(Client(FakeWS(), "phone"))
    await settle(hub)
    assert len(hub.brain.client.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("when", [dt.time(6, 30), dt.time(13, 0)])
async def test_no_briefing_at_night_or_in_the_afternoon(when):
    hub = make([])
    hub.proactive.clock = lambda: MORNING.replace(hour=when.hour, minute=when.minute)
    hub.night_override = None if when.hour == 13 else True
    await hub.join(Client(FakeWS(), "phone"))
    await settle(hub)
    assert hub.brain.client.calls == []


@pytest.mark.asyncio
async def test_touching_the_wall_or_talking_counts_as_showing_up():
    hub = make([js(briefing="Good morning.", later=[])])
    wall = Client(FakeWS(), "wall")
    await hub.join(wall)
    assert hub.brain.client.calls == []               # the wall being on isn't George being there
    await hub.handle(wall, {"t": "active"})
    await settle(hub)
    assert wall.ws.of("proactive")[0]["text"] == "Good morning."


@pytest.mark.asyncio
async def test_briefing_goes_to_the_voice_service_when_it_is_connected():
    hub = make([js(briefing="Good morning.", later=[])])
    wall, voice = Client(FakeWS(), "wall"), Client(FakeWS(), "voice")
    await hub.join(wall); await hub.join(voice)
    await hub.handle(wall, {"t": "active"})
    await settle(hub)
    assert voice.ws.of("speak") == [{"t": "speak", "text": "Good morning."}]
    assert wall.ws.of("proactive")[0]["speak"] is False   # not said twice


@pytest.mark.asyncio
async def test_planned_heads_up_is_delivered_at_its_time_and_only_once():
    hub = make([js(briefing="Morning.", later=[{"at": "08:40", "text": "Time to leave for the depot."},
                                               {"at": "07:00", "text": "Already gone, dropped."}])])
    wall = Client(FakeWS(), "wall")
    await hub.join(wall)
    await hub.handle(wall, {"t": "active"})
    await settle(hub)
    assert len(json.loads(hub.mem.get("plan"))["items"]) == 1
    await hub.proactive.tick()
    assert len(wall.ws.of("proactive")) == 1           # not yet
    hub.proactive.clock = lambda: MORNING.replace(hour=8, minute=41)
    await hub.proactive.tick()
    await hub.proactive.tick()
    texts = [m["text"] for m in wall.ws.of("proactive")]
    assert texts == ["Morning.", "Time to leave for the depot."]


@pytest.mark.asyncio
async def test_calendar_heads_up_before_an_event_once():
    soon = (dt.datetime.now().astimezone() + dt.timedelta(minutes=10)).isoformat(timespec="minutes")
    hub = make([js(say="Dentist in ten minutes.")])
    hub.home.room.calendar = True
    hub.home.demo_events = [{"summary": "Dentist", "start": soon, "end": "", "all_day": False}]
    wall = Client(FakeWS(), "wall")
    await hub.join(wall)
    hub.mem.set("briefing_date", MORNING.date().isoformat())
    await hub.proactive.tick()
    hub.proactive._cal_checked = 0
    await hub.proactive.tick()
    assert [m["text"] for m in wall.ws.of("proactive")] == ["Dentist in ten minutes."]
    assert wall.ws.of("proactive")[0]["route"] == ["Calendar"]


@pytest.mark.asyncio
async def test_a_rule_can_silence_a_heads_up():
    soon = (dt.datetime.now().astimezone() + dt.timedelta(minutes=5)).isoformat(timespec="minutes")
    hub = make([js(say="")])
    hub.mem.add_rule("Don't tell me about calendar events.")
    hub.home.room.calendar = True
    hub.home.demo_events = [{"summary": "Gym", "start": soon, "end": "", "all_day": False}]
    wall = Client(FakeWS(), "wall")
    await hub.join(wall)
    hub.mem.set("briefing_date", MORNING.date().isoformat())
    await hub.proactive.tick()
    assert "Don't tell me about calendar events." in hub.brain.client.calls[0]["system"][0]["text"]
    assert not wall.ws.of("proactive")


@pytest.mark.asyncio
async def test_hourly_cap_and_night_silence():
    hub = make([], proactive_per_hour=2)
    wall = Client(FakeWS(), "wall")
    await hub.join(wall)
    assert await hub.proactive.deliver("one", "Heads-up")
    assert await hub.proactive.deliver("two", "Heads-up")
    assert not await hub.proactive.deliver("three", "Heads-up")
    hub.mem.set("proactive_sent", "[]")
    hub.night_override = True
    assert not await hub.proactive.deliver("at night", "Heads-up")
    assert [m["text"] for m in wall.ws.of("proactive")] == ["one", "two"]


@pytest.mark.asyncio
async def test_welcome_home_after_being_out():
    hub = make([js(say="Welcome back, George.")])
    hub.mem.set("briefing_date", MORNING.date().isoformat())
    wall = Client(FakeWS(), "wall")
    await hub.join(wall)
    hub.home.room.presence = "away"
    await hub.proactive.tick()
    hub.proactive._away_since = time.time() - 3600
    hub.home.room.presence = "home"
    await hub.proactive.tick()
    await settle(hub)
    assert not wall.ws.of("proactive") and 290 < hub.proactive._welcome["at"] - time.time() <= 300   # not at the door
    hub.home.room.presence = "away"; await hub.proactive.tick()      # GPS drifts, or he pops out again: still one trip
    assert hub.proactive._welcome is None and time.time() - hub.proactive._away_since > 3500
    hub.home.room.presence = "home"; await hub.proactive.tick()
    hub.proactive._welcome["at"] -= 300                             # five minutes in
    await hub.proactive.tick()
    await settle(hub)
    assert [m["text"] for m in wall.ws.of("proactive")] == ["Welcome back, George."]
    hub.home.room.presence = "away"; await hub.proactive.tick()
    hub.home.room.presence = "home"; await hub.proactive.tick()   # back after a minute: no fuss
    await settle(hub)
    assert len(wall.ws.of("proactive")) == 1


@pytest.mark.asyncio
async def test_away_messages_go_to_the_phone_as_a_notification_not_spoken():
    hub = make([])
    sent = []
    async def notify(t): sent.append(t)
    hub._notify = notify
    wall = Client(FakeWS(), "wall")
    await hub.join(wall)
    hub.home.room.presence = "away"
    await hub.proactive.deliver("Parcel's due at four.", "Heads-up")
    assert sent == ["Parcel's due at four."] and wall.ws.of("proactive")[0]["speak"] is False


@pytest.mark.asyncio
async def test_switched_off_means_silent():
    hub = make([], proactive=False)
    await hub.join(Client(FakeWS(), "phone"))
    await settle(hub)
    assert hub.brain.client.calls == []
