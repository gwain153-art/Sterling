"""The wake-up light: lights fade up dim-warm to bright when George's phone alarm goes off, or at a fixed wake time."""
import datetime as dt
import pytest
from sterling.brain import tools_for
from sterling.home import FakeHome, alarm_of
from sterling.hub import Hub
from sterling.memory import Memory
from helpers import settings

FADE = [("light", "light.demo_lamp", True, 1, {"kelvin": 2700}),
        ("light", "light.demo_lamp", True, 100, {"kelvin": 2700, "transition": 60})]


def make():
    s = settings()
    return Hub(s, FakeHome(s), Memory(":memory:"))


def at(h, m, s=0):
    return dt.datetime.now().astimezone().replace(hour=h, minute=m, second=s, microsecond=0)


def test_alarm_sensor_is_found():
    states = {"sensor.pixel_next_alarm": {"state": "2026-12-14T06:30:00+00:00"}, "sensor.pixel_battery": {"state": "80"}}
    assert alarm_of(states) == ("sensor.pixel_next_alarm", "2026-12-14T06:30:00+00:00")
    assert alarm_of({"sensor.pixel_next_alarm": {"state": "unavailable"}}) == ("sensor.pixel_next_alarm", "")
    assert alarm_of({"sensor.pixel_battery": {"state": "80"}}) == ("", "")


@pytest.mark.asyncio
async def test_phone_alarm_fades_the_lights_up_once():
    hub = make()
    hub.home.room.alarm_entity, hub.home.room.next_alarm = "sensor.pixel_next_alarm", at(6, 30).isoformat()
    assert not await hub.check_wake(at(6, 29))
    assert hub.home.calls == []
    assert await hub.check_wake(at(6, 30, 5))
    assert hub.home.calls == FADE
    assert not await hub.check_wake(at(6, 30, 15))   # once per alarm
    assert hub.home.calls == FADE


@pytest.mark.asyncio
async def test_alarm_still_counts_when_the_phone_moves_on_to_the_next_one():
    hub = make()
    room = hub.home.room
    room.alarm_entity, room.next_alarm = "sensor.pixel_next_alarm", at(6, 30).isoformat()
    await hub.check_wake(at(6, 29, 55))
    room.next_alarm = (at(6, 30) + dt.timedelta(days=1)).isoformat()   # rang: the sensor now shows tomorrow's
    assert await hub.check_wake(at(6, 30, 5))
    assert hub.home.calls == FADE


@pytest.mark.asyncio
async def test_fixed_wake_time_without_the_sensor():
    hub = make()
    assert "Next alarm" in hub.actions.snapshot()   # tells George what to turn on in the companion app
    assert not hub.actions.set_wake_time("25:00").ok
    assert hub.actions.set_wake_time("7:05").reply == "The lights will fade up at 07:05 every day."
    assert "Fixed wake time 07:05" in hub.actions.snapshot()
    assert not await hub.check_wake(at(7, 4))
    assert await hub.check_wake(at(7, 5, 10))
    assert hub.home.calls == FADE
    hub.actions.set_wake_time("off")
    assert not await hub.check_wake((at(7, 5, 10) + dt.timedelta(days=1)))


@pytest.mark.asyncio
async def test_fixed_time_ignored_when_phone_alarm_is_there_and_nothing_when_away():
    hub = make()
    hub.actions.set_wake_time("07:00")
    hub.home.room.alarm_entity = "sensor.pixel_next_alarm"   # no alarm set on the phone
    assert not await hub.check_wake(at(7, 0, 10))
    hub.home.room.alarm_entity, hub.home.room.presence = "", "away"
    assert not await hub.check_wake(at(7, 0, 10))
    assert hub.home.calls == []


def test_wake_time_tool_only_with_a_light():
    hub = make()
    assert "set_wake_time" in [t["name"] for t in tools_for(hub.home.room)]
    hub.home.room.devices = [d for d in hub.home.room.devices if d.kind != "light"]
    assert "set_wake_time" not in [t["name"] for t in tools_for(hub.home.room)]
