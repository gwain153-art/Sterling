"""Sterling's own alarms: set by chat, kept through restarts, lights fade up and the Soundbar plays, stop or snooze by voice."""
import datetime as dt
import pytest
from sterling.actions import ALARM_VOLUME, Actions
from sterling.brain import tools_for
from sterling.home import FakeHome
from sterling.hub import Client, Hub
from sterling.memory import Memory
from helpers import settings

SPK = "media_player.demo_speaker"


def make(mem=None):
    s = settings()
    return Hub(s, FakeHome(s), mem or Memory(":memory:"))


def at(h, m, days=0):
    return (dt.datetime.now().astimezone() + dt.timedelta(days=days)).replace(hour=h, minute=m, second=0, microsecond=0)


class WS:
    def __init__(self):
        self.sent = []

    async def send_json(self, m):
        self.sent.append(m)


def test_one_off_alarm_confirms_the_saved_time():
    hub = make()
    now = at(22, 0)
    r = hub.actions.set_alarm("7:00", now=now)
    assert r.ok
    t = at(7, 0, 1)
    assert hub.actions.alarms()[0]["at"] == t.timestamp()
    assert "Alarm set for 07:00" in r.reply and f"{t:%a %d %b}" in r.reply
    assert "Demo lamp fades up" in r.reply and "Morning Motivation plays on Demo speaker" in r.reply
    assert not hub.actions.set_alarm("25:00").ok
    assert not hub.actions.set_alarm("07:00", date="2020-01-01").ok


def test_repeating_alarm_list_and_cancel():
    hub = make()
    a = hub.actions
    r = a.set_alarm("06:30", days=["mon", "tue", "wed", "thu", "fri"], music="Favourite Songs", default=True)
    assert "06:30 every weekday" in r.reply and "Favourite Songs plays" in r.reply
    assert a.alarm_music() == "Favourite Songs"
    a.set_alarm("09:15", days=["sat", "sun"])
    assert not a.set_alarm("08:00", days=["someday"]).ok
    listing = a.list_alarms().reply
    assert "06:30 every weekday" in listing and "09:15 every weekend day" in listing
    assert a.cancel_alarm("09:15").reply == "Cancelled the alarm for 09:15 every weekend day."
    assert not a.cancel_alarm("5").ok
    assert len(a.alarms()) == 1
    assert a.cancel_alarm("all").ok and a.list_alarms().reply == "No alarms set."


def test_alarms_last_through_a_restart(tmp_path):
    db = str(tmp_path / "s.db")
    make(Memory(db)).actions.set_alarm("07:00")
    assert len(make(Memory(db)).actions.alarms()) == 1


@pytest.mark.asyncio
async def test_alarm_goes_off_once_with_light_and_music_then_ramps_up():
    hub = make()
    hub.actions.set_alarm("07:00", now=at(22, 0, -1))
    assert not await hub.check_alarms(at(6, 59))
    assert await hub.check_alarms(at(7, 0) + dt.timedelta(seconds=20))
    calls = hub.home.calls
    assert ("light", "light.demo_lamp", True, 100, {"kelvin": 2700, "transition": 60}) in calls
    assert ("set_volume", SPK, ALARM_VOLUME[0]) in calls
    assert ("play_music", SPK, "Morning Motivation", None, False) in calls
    assert hub.actions.alarms() == []   # one-off: gone once it's gone off
    assert not await hub.check_alarms(at(7, 1))
    async def no_wait(_):
        pass
    await hub.actions.ramp_alarm(sleep=no_wait)
    assert hub.home.calls[-1] == ("set_volume", SPK, ALARM_VOLUME[1])


@pytest.mark.asyncio
async def test_repeating_alarm_only_on_its_days_and_missed_ones_are_dropped():
    hub = make()
    today = at(7, 0)
    hub.actions.set_alarm("07:00", days=[["mon", "tue", "wed", "thu", "fri", "sat", "sun"][today.weekday()]], now=at(6, 0))
    assert await hub.check_alarms(today + dt.timedelta(seconds=5))
    assert not await hub.check_alarms(today + dt.timedelta(seconds=30))   # once a day
    assert len(hub.actions.alarms()) == 1
    hub.actions.set_alarm("08:00", now=at(6, 0))
    hub.home.calls.clear()
    await hub.check_alarms(at(9, 0))   # long missed (Sterling was off): dropped, nothing comes on
    assert len(hub.actions.alarms()) == 1 and hub.home.calls == []


@pytest.mark.asyncio
async def test_stop_and_snooze_by_voice():
    hub = make()
    c = Client(WS(), "voice")
    hub.clients.append(c)
    hub.actions.set_alarm("07:00", music="Gym", now=at(6, 0))
    await hub.check_alarms(at(7, 0, 0) + dt.timedelta(seconds=5))
    await hub.say(c, "snooze")
    assert ("music", SPK, "pause") in hub.home.calls
    snoozed = hub.actions.alarms()
    assert len(snoozed) == 1 and snoozed[0]["snooze"] and snoozed[0]["music"] == "Gym"
    assert any(m.get("text", "").startswith("Snoozed until") for m in c.ws.sent)
    # it goes off again (music, no second light fade), and a bare "stop" stops it
    hub.home.calls.clear()
    await hub.check_alarms(dt.datetime.fromtimestamp(snoozed[0]["at"] + 5).astimezone())
    assert not any(x[0] == "light" for x in hub.home.calls)
    await hub.say(c, "stop")
    assert hub.actions.alarm_ringing() is None
    assert any(m.get("text") == "Alarm off." for m in c.ws.sent)
    assert hub.actions.alarms() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("presence", ["away", "home", ""])
async def test_rings_wherever_his_phone_says_he_is(presence):
    hub = make()
    hub.home.room.presence = presence
    hub.actions.set_alarm("07:00", now=at(6, 0))
    assert await hub.check_alarms(at(7, 0) + dt.timedelta(seconds=5))
    assert hub.actions.alarm_ringing() and any(c[0] == "play_music" for c in hub.home.calls)


@pytest.mark.asyncio
async def test_snooze_without_an_alarm():
    assert not (await make().actions.stop_alarm(snooze=True)).ok


def test_alarm_tools_need_a_light_or_speaker():
    hub = make()
    names = [t["name"] for t in tools_for(hub.home.room)]
    assert {"set_alarm", "list_alarms", "cancel_alarm", "stop_alarm"} <= set(names)
    hub.home.room.devices = [d for d in hub.home.room.devices if d.kind == "heating"]
    assert "set_alarm" not in [t["name"] for t in tools_for(hub.home.room)]
    assert not hub.actions.set_alarm("07:00").ok
    assert isinstance(hub.actions, Actions)
