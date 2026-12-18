"""George's phone's own sensors: lights off at bedtime, and a low battery mentioned in heads-ups."""
import datetime as dt
import json

import pytest

from sterling.home import FakeHome, phone_of
from sterling.hub import Client, Hub
from sterling.memory import Memory
from helpers import FakeWS, settings

LAMP = "light.demo_lamp"
DIM, OFF = ("light", LAMP, True, 10, {"transition": 30}), ("light", LAMP, False, None)
NIGHT = dt.datetime(2026, 12, 18, 23, 0)


def make(mem=None):
    s = settings()
    hub = Hub(s, FakeHome(s), mem or Memory(":memory:"))
    for d in hub.home.room.of("media"):
        d.playing = False
    return hub


async def plug_in(hub, at=NIGHT, key="sleep"):
    hub.home.room.phone = {key: False}
    await hub.check_bed(at)
    hub.home.room.phone = {key: True}
    return await hub.check_bed(at)


def lights(hub):
    return [c for c in hub.home.calls if c[0] == "light"]


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["charging", "focus"])
async def test_plugging_in_or_another_focus_never_touches_the_lights(key):
    hub = make()
    await plug_in(hub, key=key)
    await hub.check_bed(NIGHT + dt.timedelta(minutes=10))
    assert lights(hub) == []


@pytest.mark.asyncio
async def test_lights_dim_then_go_off_once_a_night(key="sleep"):
    hub = make()
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    hub.clients += [phone, wall]
    assert await plug_in(hub, key=key) and lights(hub) == [DIM]
    await hub.check_bed(NIGHT + dt.timedelta(minutes=4))
    assert lights(hub) == [DIM]
    assert await hub.check_bed(NIGHT + dt.timedelta(minutes=5)) and lights(hub) == [DIM, OFF]
    assert len(phone.ws.of("proactive")) == 1 and not wall.ws.of("proactive")
    await hub.actions.lights(True)
    n = len(lights(hub))
    await plug_in(hub, NIGHT + dt.timedelta(hours=2), key)     # up in the night: left alone
    assert len(lights(hub)) == n


@pytest.mark.asyncio
async def test_touching_the_light_cancels_it():
    hub = make()
    await plug_in(hub)
    await hub.actions.lights(True, 60)
    n = len(lights(hub))
    await hub.check_bed(NIGHT + dt.timedelta(minutes=10))
    assert len(lights(hub)) == n


@pytest.mark.asyncio
@pytest.mark.parametrize("at", [dt.datetime(2026, 12, 18, 18, 0), dt.datetime(2026, 12, 19, 5, 0)])
async def test_not_in_the_evening_or_early_morning(at):
    hub = make()
    await plug_in(hub, at)
    assert lights(hub) == []


@pytest.mark.asyncio
async def test_not_with_music_on_or_when_he_is_out_or_switched_off_or_already_asleep_at_start():
    hub = make(); hub.home.room.of("media")[0].playing = True
    await plug_in(hub); assert lights(hub) == []
    hub = make(); hub.home.room.presence = "away"
    await plug_in(hub); assert lights(hub) == []
    hub = make(); hub.actions.set_bed_light(False)
    await plug_in(hub); assert lights(hub) == []
    hub = make(); hub.home.room.phone = {"sleep": True}      # Sterling restarted while Sleep was on
    await hub.check_bed(NIGHT); assert lights(hub) == []


@pytest.mark.asyncio
async def test_the_setting_is_on_his_phone_only():
    hub = make()
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.handle(wall, {"t": "bed_light", "on": False}); assert hub.snapshot()["bed_light"] is True
    await hub.handle(phone, {"t": "bed_light", "on": False}); assert hub.snapshot()["bed_light"] is False
    assert (await hub.brain._tool("set_bed_light", {"on": True})).ok and hub.actions.bed_light()
    json.dumps(hub.snapshot())


def test_a_low_battery_is_mentioned_once_and_only_when_it_matters():
    hub = make(); p = hub.proactive
    hub.home.room.phone = {"battery": 18, "charging": True}; assert p._battery() == ""
    hub.home.room.phone = {"battery": 80, "charging": False}; assert p._battery() == ""
    hub.home.room.phone = {}; assert p._battery() == ""
    hub.home.room.phone = {"battery": 18, "charging": False}
    assert "18%" in p._battery() and p._battery() == ""


def test_reading_the_iphone_sensors():
    now = dt.datetime(2026, 12, 18, 12, tzinfo=dt.timezone.utc)
    def st(v, ago=0, **a): return {"state": v, "attributes": a, "last_updated": (now - dt.timedelta(hours=ago)).isoformat()}
    s = {"device_tracker.gwains_iphone": st("home", source_type="gps"), "sensor.gwains_iphone_battery_level": st("42"),
         "sensor.gwains_iphone_battery_state": st("Not Charging"), "binary_sensor.gwains_iphone_focus": st("on"),
         "sensor.someone_else_battery_level": st("7")}
    assert phone_of(s, now) == {"battery": 42, "charging": False, "focus": True, "sleep": False}
    s["sensor.gwains_iphone_focus_name"] = st("Sleep"); assert phone_of(s, now)["sleep"] is True
    s["binary_sensor.gwains_iphone_focus"] = st("off"); assert phone_of(s, now)["sleep"] is False
    s["binary_sensor.gwains_iphone_focus"] = st("on"); s["sensor.gwains_iphone_focus_name"] = st("Do Not Disturb")
    s["sensor.gwains_iphone_battery_state"] = st("Charging"); s["sensor.gwains_iphone_battery_level"] = st("42", ago=5)
    assert phone_of(s, now) == {"charging": True, "focus": True, "sleep": False}
    assert phone_of({"device_tracker.gwains_iphone": st("unknown", source_type="gps")}, now) == {}
