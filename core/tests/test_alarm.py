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
    assert a.cancel_alarm("09:15").reply.startswith("Cancelled the alarm for 09:15 every weekend day, which was next due on S")
    assert not a.cancel_alarm("5").ok
    assert len(a.alarms()) == 1
    assert a.cancel_alarm("all").ok and a.list_alarms().reply == "No alarms set."


WEEKDAYS = ["mon", "tue", "wed", "thu", "fri"]


def test_change_a_repeating_alarms_time_keeps_its_days():
    a = make().actions
    a.set_alarm("06:30", days=WEEKDAYS, music="Gym")
    before = a.alarms()[0]
    r = a.change_alarm("06:30", when="6:00")
    assert r.ok and r.changed
    assert r.reply == "Alarm set for 06:00 every weekday: Demo lamp fades up and Gym plays on Demo speaker."
    assert len(a.alarms()) == 1   # the same alarm, not a copy
    after = a.alarms()[0]
    assert (after["id"], after["time"], after["days"], after["music"]) == (before["id"], "06:00", [0, 1, 2, 3, 4], "Gym")
    assert a.list_alarms().reply == "1. 06:00 every weekday, playing Gym"


def test_change_only_the_music_leaves_the_time_alone():
    a = make().actions
    a.set_alarm("07:00", now=at(22, 0))
    before = a.alarms()[0]
    r = a.change_alarm("1", music="Gym", now=at(22, 0))
    assert "Alarm set for 07:00" in r.reply and "Gym plays" in r.reply
    assert a.alarms() == [{**before, "music": "Gym"}]


def test_change_a_one_off_keeps_its_date_and_can_start_or_stop_repeating():
    a, now = make().actions, at(22, 0)
    a.set_alarm("07:00", date=at(7, 0, 3).date().isoformat(), now=now)
    assert a.change_alarm("1", when="08:15", now=now).ok
    assert a.alarms()[0]["at"] == at(8, 15, 3).timestamp()
    assert "08:15 every weekend day" in a.change_alarm("08:15", days=["sat", "sun"], now=now).reply
    assert "at" not in a.alarms()[0]
    assert a.change_alarm("1", date=at(0, 0, 2).date().isoformat(), now=now).ok
    assert a.alarms() == [{"id": 1, "music": "", "at": at(8, 15, 2).timestamp()}]


def test_change_that_cant_be_made_changes_nothing():
    a, now = make().actions, at(12, 0)
    assert a.change_alarm("1", when="06:00").reply == "There's no alarm 1. There are no alarms set."
    a.set_alarm("07:00", days=WEEKDAYS, now=now)
    a.set_alarm("07:00", days=["sat", "sun"], now=now)
    before = a.alarms()
    r = a.change_alarm("07:00", when="06:00", now=now)
    assert not r.ok and "07:00 every weekday" in r.reply and "07:00 every weekend day" in r.reply and "Which one?" in r.reply
    r = a.change_alarm("5", when="06:00", now=now)
    assert not r.ok and r.reply == "There's no alarm 5."
    for bad in ({}, {"when": "25:00"}, {"days": ["someday"]}, {"date": "soon"}, {"date": "2020-01-01"},
                {"date": "2020-01-01", "days": ["mon"]}):
        assert not a.change_alarm("1", music="Gym" if bad else None, now=now, **bad).ok
    assert a.alarms() == before


@pytest.mark.asyncio
async def test_a_changed_alarm_goes_off_later_today_but_not_straight_away():
    hub = make()
    a = hub.actions
    a.set_alarm("07:00", days=WEEKDAYS + ["sat", "sun"], now=at(6, 0))
    assert await hub.check_alarms(at(7, 0))
    a.change_alarm("1", when="07:58", now=at(8, 0))   # just gone: not until tomorrow
    assert not await hub.check_alarms(at(8, 0))
    a.change_alarm("1", when="09:00", now=at(8, 0))   # it rang at 7, but the new time is still to come
    assert await hub.check_alarms(at(9, 0))


@pytest.mark.asyncio
async def test_change_alarm_tool():
    hub = make()
    hub.actions.set_alarm("06:30", days=WEEKDAYS)
    r = await hub.brain._tool("change_alarm", {"alarm": "06:30", "time": "06:00"})
    assert r.ok and "06:00 every weekday" in r.reply and len(hub.actions.alarms()) == 1


THU, FRI = "Thursday 07 January 2027", "Friday 08 January 2027"


def clock(day, h, m=0):
    return dt.datetime(2027, 1, day, h, m).astimezone()


NIGHT = clock(7, 4, 21)   # a Thursday


@pytest.mark.parametrize("word", ["today", "Tomorrow"])
@pytest.mark.parametrize("which", ["07:00", "1", "all"])
def test_today_and_tomorrow_before_5am_change_nothing_and_give_both_mornings(word, which):
    hub = make()
    a = hub.actions
    a.set_alarm("07:00", days=WEEKDAYS, now=NIGHT)
    before = a.alarms()
    r = a.cancel_alarm(which, word, now=NIGHT)
    assert not r.ok and not r.changed and THU in r.reply and FRI in r.reply
    assert a.alarms() == before and history(hub) == ["set"]


def test_a_date_cancels_only_that_days_alarm():
    a = make().actions
    a.set_alarm("07:00", date="2027-01-07", now=NIGHT)
    a.set_alarm("07:00", date="2027-01-08", now=NIGHT)
    r = a.cancel_alarm("07:00", "2027-01-08", now=NIGHT)
    assert r.changed and r.reply == f"Cancelled the alarm for 07:00 on {FRI}. The next alarm rings at 07:00 on {THU}."
    assert [x["at"] for x in a.alarms()] == [clock(7, 7).timestamp()]
    r = a.cancel_alarm("1", "fri", now=NIGHT)   # the one that's left is Thursday's
    assert not r.ok and FRI in r.reply and len(a.alarms()) == 1
    assert a.cancel_alarm("1", now=NIGHT).reply == f"Cancelled the alarm for 07:00 on {THU}. No alarms are set now."


@pytest.mark.asyncio
async def test_a_skipped_repeating_alarm_misses_one_morning_and_rings_the_next_week():
    hub = make()
    a = hub.actions
    a.set_alarm("07:00", days=["fri"], now=NIGHT)
    r = a.cancel_alarm("07:00", "Friday", now=NIGHT)
    assert r.reply == (f"Skipped the 07:00 alarm on {FRI} only: it still repeats every Fri. "
                       "The next alarm rings at 07:00 on Friday 15 January 2027.")
    assert a.list_alarms(now=NIGHT).reply.startswith(f"1. 07:00 every Fri (skipping {FRI}), playing")
    assert a.alarm_list(now=NIGHT)[0]["next"] == clock(15, 7).isoformat()
    assert history(hub) == ["set", "skipped once"] and FRI in a.alarm_history()
    assert not a.cancel_alarm("07:00", "2027-01-08", now=NIGHT).ok   # already skipped
    assert not await hub.check_alarms(clock(8, 7)) and history(hub) == ["set", "skipped once"]
    assert "skipping" not in a.list_alarms(now=clock(9, 12)).reply   # over
    assert await hub.check_alarms(clock(15, 7))


def test_a_date_by_day_and_all_that_ring_then():
    a, noon = make().actions, clock(7, 12)
    a.set_alarm("07:00", days=WEEKDAYS, now=noon)
    a.set_alarm("08:00", date="2027-01-08", now=noon)
    a.set_alarm("09:00", date="2027-01-09", now=noon)
    before = a.alarms()
    for bad in ("today", "thursday", "soon", "2020-01-01"):   # today's has already gone
        assert not a.cancel_alarm("07:00", bad, now=noon).changed
        assert not a.cancel_alarm("all", bad, now=noon).changed
    assert a.alarms() == before
    r = a.cancel_alarm("all", "tomorrow", now=noon)
    assert r.reply.count(FRI) == 2 and r.reply.endswith("The next alarm rings at 09:00 on Saturday 09 January 2027.")
    assert [x["id"] for x in a.alarms()] == [1, 3]


def test_a_skip_outlasts_a_new_time_and_giving_the_days_again_undoes_it():
    a = make().actions
    a.set_alarm("07:00", days=WEEKDAYS, now=NIGHT)
    a.cancel_alarm("1", "fri", now=NIGHT)
    assert f"06:30 every weekday (skipping {FRI})" in a.change_alarm("1", when="06:30", now=NIGHT).reply
    assert "skipping" not in a.change_alarm("1", days=WEEKDAYS, now=NIGHT).reply and "skip" not in a.alarms()[0]


@pytest.mark.asyncio
async def test_cancel_alarm_tool_passes_the_date_on():
    hub = make()
    hub.actions.set_alarm("06:30", days=WEEKDAYS)
    r = await hub.brain._tool("cancel_alarm", {"alarm": "06:30", "date": "2020-01-01"})
    assert not r.ok and "Wednesday 01 January 2020" in r.reply and len(hub.actions.alarms()) == 1
    tool = next(t for t in tools_for(hub.home.room) if t["name"] == "cancel_alarm")
    assert "date" in tool["input_schema"]["properties"] and "ask him which" in tool["description"]


def test_alarms_last_through_a_restart(tmp_path):
    db = str(tmp_path / "s.db")
    make(Memory(db)).actions.set_alarm("07:00")
    assert len(make(Memory(db)).actions.alarms()) == 1


def history(hub):
    return [h["what"] for h in reversed(hub.mem.alarm_history())]


@pytest.mark.asyncio
async def test_every_step_is_in_the_history_and_survives_restarts(tmp_path):
    db = str(tmp_path / "s.db")
    hub = make(Memory(db))
    hub.actions.asker = ("phone", False, False)
    hub.actions.set_alarm("06:30", days=WEEKDAYS + ["sat", "sun"], now=at(5, 0))
    hub.actions.set_alarm("07:00", now=at(5, 0))
    hub = make(Memory(db))
    assert len(hub.actions.alarms()) == 2
    hub.actions.change_alarm("07:00", when="08:00", now=at(5, 0))
    hub = make(Memory(db))
    assert await hub.check_alarms(at(6, 30)) and await hub.check_alarms(at(8, 0))   # the one-off goes; the repeating one stays
    hub = make(Memory(db))
    assert [a["time"] for a in hub.actions.alarms()] == ["06:30"] and hub.actions.alarms_back == ""
    hub.actions.set_alarm("09:00", now=at(8, 30))
    await hub.check_alarms(at(10, 0))         # Sterling was off: too late to ring, but it doesn't go without a trace
    hub.actions.cancel_alarm("all")
    assert history(hub) == ["set", "set", "changed", "went off", "went off", "set", "expired without going off", "cancelled"]
    said = (await hub.brain._tool("list_alarms", {})).reply
    assert said.startswith("No alarms set.") and "expired without going off: 09:00 on" in said and "asked on the phone" in said


@pytest.mark.asyncio
@pytest.mark.parametrize("damaged", ["{not json", "null", "", "[1]", "[]"])
async def test_lost_or_unreadable_alarms_come_back_from_the_copy(tmp_path, damaged):
    db = str(tmp_path / "s.db")
    mem = Memory(db)
    make(mem).actions.set_alarm("06:30", days=WEEKDAYS)
    mem.set("alarms", damaged)
    hub = make(Memory(db))
    assert [a["time"] for a in hub.actions.alarms()] == ["06:30"] and history(hub)[-1] == "put back"
    assert "06:30 every weekday had gone missing" in hub.snapshot("phone")["pending"][0]["text"]
    hub.night_override = False
    await hub.tell_alarms_back()              # the wall hasn't reconnected yet: it's told when it has
    wall = Client(WS(), "wall")
    hub.clients.append(wall)
    await hub.tell_alarms_back()
    await hub.tell_alarms_back()
    assert [m["text"] for m in wall.ws.sent if m["t"] == "proactive"] == [hub.mem.pending()[0]["text"]]
    again = make(Memory(db))
    assert again.actions.alarms_back == "" and len(again.mem.pending()) == 1


@pytest.mark.asyncio
async def test_a_missed_repeating_alarm_is_noted_once_and_stays_set():
    hub = make()
    hub.actions.set_alarm("07:00", days=WEEKDAYS + ["sat", "sun"], now=at(6, 0))
    assert not await hub.check_alarms(at(9, 0)) and not await hub.check_alarms(at(9, 1))
    assert history(hub) == ["set", "expired without going off"]
    assert await hub.check_alarms(at(7, 0, 1))   # and tomorrow's still goes off


def test_an_unreadable_list_is_never_saved_over_as_no_alarms():
    hub = make()
    hub.actions.set_alarm("06:30", days=WEEKDAYS)
    hub.mem.set("alarms", "{not json")        # while Sterling is running
    hub.actions.set_alarm("09:15", days=["sat", "sun"])
    assert [a["time"] for a in hub.actions.alarms()] == ["06:30", "09:15"]


def test_alarms_from_before_there_was_a_copy_get_one():
    mem = Memory(":memory:")
    mem.set("alarms", '[{"id": 1, "music": "", "time": "06:30", "days": [0]}]')
    hub = make(mem)
    assert mem.get("alarms_good") == mem.get("alarms") and hub.actions.alarms_back == "" and history(hub) == []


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
    assert {"set_alarm", "list_alarms", "change_alarm", "cancel_alarm", "stop_alarm"} <= set(names)
    hub.home.room.devices = [d for d in hub.home.room.devices if d.kind == "heating"]
    assert "set_alarm" not in [t["name"] for t in tools_for(hub.home.room)]
    assert not hub.actions.set_alarm("07:00").ok
    assert isinstance(hub.actions, Actions)
