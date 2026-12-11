import pytest
from types import SimpleNamespace
from sterling.home import FakeHome
from sterling.memory import Memory
from sterling.hub import Hub, Client, is_night
from helpers import settings, FakeWS
import datetime as dt

def make(**kw):
    s = settings(**kw)
    return Hub(s, FakeHome(s), Memory(":memory:"))

@pytest.mark.asyncio
async def test_phone_chat_mirrors_silently_to_wall():
    hub = make()
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    await hub.say(phone, "lights to 25%")
    assert hub.home.room.brightness == 25
    reply = [m for m in phone.ws.of("msg") if m["role"] == "sterling"][-1]
    assert reply["text"] == "Lights at 25%." and reply["speak"] is False and "Fast lane" in reply["chips"]
    convo = wall.ws.of("convo")
    assert convo[-1] == {"t": "convo", "from": "phone", "q": "lights to 25%", "a": "Lights at 25%."}
    assert not wall.ws.of("msg")  # the wall never speaks a phone chat
    assert wall.ws.of("route")[-1]["labels"] == ["Home Assistant", "Light"]

@pytest.mark.asyncio
async def test_private_mode_keeps_wall_out():
    hub = make()
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    await hub.say(phone, "pause", private=True)
    assert not wall.ws.of("convo") and not wall.ws.of("route")
    assert hub.home.room.music_playing is False

@pytest.mark.asyncio
async def test_wall_voice_replies_are_spoken():
    hub = make()
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    await hub.say(wall, "lights off")
    assert wall.ws.of("msg")[-1]["speak"] is True

@pytest.mark.asyncio
async def test_claude_lane_in_demo_says_so():
    hub = make()
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "what should I cook tonight")
    assert "demo mode" in phone.ws.of("msg")[-1]["text"]
    assert {"t": "mode", "mode": "thinking"} in phone.ws.sent

@pytest.mark.asyncio
async def test_heating_above_limit_needs_approval_then_runs():
    hub = make(heating_max=23.0)
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "set the heating to 26")
    assert hub.home.room.heating_target == 20.0
    appr = hub.mem.approvals(); assert len(appr) == 1
    await hub.approve(phone, appr[0]["id"], True)
    assert hub.home.room.heating_target == 26.0 and hub.mem.approvals() == []

@pytest.mark.asyncio
async def test_reminder_fires_once_and_notifies():
    hub = make()
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    hub.mem.add_reminder("charge the bike", 1.0)
    await hub.tick(); await hub.tick()
    assert len(phone.ws.of("reminder")) == 1
    assert hub.home.notifications == ["Reminder: charge the bike"]

@pytest.mark.asyncio
async def test_cold_alert_once_until_recovered():
    hub = make(alert_min_temp=15.0)
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    hub.home.room.heating_current = 14.0
    await hub.tick(); await hub.tick()
    assert len(wall.ws.of("alert")) == 1
    hub.home.room.heating_current = 16.0; await hub.tick()
    hub.home.room.heating_current = 14.0; await hub.tick()
    assert len(wall.ws.of("alert")) == 2

def test_night_window_crosses_midnight():
    assert is_night(dt.datetime(2026,1,1,23,0), "22:30", "07:00")
    assert is_night(dt.datetime(2026,1,1,3,0), "22:30", "07:00")
    assert not is_night(dt.datetime(2026,1,1,12,0), "22:30", "07:00")


@pytest.mark.asyncio
async def test_fast_lane_refuses_devices_that_are_not_connected():
    hub = make()
    hub.home.room.has_light = False
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "lights off")
    assert "isn't connected yet" in phone.ws.of("msg")[-1]["text"]
    assert hub.home.room.light_on is True  # untouched
