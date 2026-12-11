import datetime as dt
import json
import time
from sterling.home import Room, Device
from sterling.suggest import suggestions

POD = lambda playing=True: Device("media_player.pod", "media", "Bedroom homepod", playing=playing)
LAMP = lambda on=True, b=80: Device("light.desk", "light", "Desk lamp", on=on, brightness=b)
RAD = lambda cur=16.0: Device("climate.rad", "heating", "Radiator", current=cur, target=20)
EVENING, MORNING = dt.datetime(2026, 12, 11, 20, 0), dt.datetime(2026, 12, 11, 8, 0)


def labels(chips): return [c["label"] for c in chips]


def test_chips_follow_state_and_time():
    room = Room(devices=[LAMP(), RAD(), POD()], calendar=True)
    ev = labels(suggestions(room, EVENING, [], []))
    assert "Pause Bedroom homepod" in ev and "Dim Desk lamp" in ev and "Warm up Radiator" in ev and "What's on tomorrow?" in ev
    room.devices = [LAMP(on=False), POD(playing=False)]
    mo = labels(suggestions(room, MORNING, [], []))
    assert "Play on Bedroom homepod" in mo and "Desk lamp on" in mo and "What's next?" in mo


def test_no_chip_mentions_a_missing_device():
    room = Room(devices=[POD()])
    text = json.dumps(suggestions(room, EVENING, [], []))
    assert "Desk lamp" not in text and "Radiator" not in text and "light" not in text.lower()
    assert "tomorrow" not in text  # no calendar connected, so no calendar chip


def test_zero_devices_still_sensible():
    chips = suggestions(Room(), MORNING, [], [], claude=True)
    assert labels(chips) == ["Remind me…", "Ask Sterling…"]
    assert all("device" not in c for c in chips)


def test_reminders_approvals_and_upgrades_come_first():
    rems = [{"id": 1, "text": "stretch", "due": time.time() + 600}]
    appr = [{"id": 3, "title": "Upgrade: weather tile", "detail": "x"}]
    ups = [{"id": "u1", "status": "running"}]
    chips = suggestions(Room(devices=[POD()]), MORNING, rems, appr, ups)
    assert labels(chips)[:3] == ["Approve: Upgrade: weather tile", "How's my upgrade going?", "Reminder: stretch"]
    assert chips[0]["open"] == "inbox"
    assert len(chips) <= 6 and labels(chips)[-2:] == ["Remind me…", "Ask Sterling…"]


def test_offline_home_gives_no_device_chips():
    assert all("device" not in c for c in suggestions(Room(online=False, devices=[POD()]), MORNING, [], []))
