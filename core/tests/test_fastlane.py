import datetime as dt
import pytest
from sterling.fastlane import parse, parse_when

NOW = dt.datetime(2026, 12, 10, 10, 50).astimezone()

@pytest.mark.parametrize("text,name,args", [
    ("Lights off", "lights", {"on": False}),
    ("Hey Sterling, turn the lights off please", "lights", {"on": False}),
    ("kill the lights", "lights", {"on": False}),
    ("turn on the lights", "lights", {"on": True}),
    ("Lights to 30%", "lights", {"on": True, "brightness": 30}),
    ("set the lights to 45 percent", "lights", {"on": True, "brightness": 45}),
    ("dim the lights", "lights", {"on": True, "brightness": 30}),
    ("pause", "music", {"action": "pause"}),
    ("stop", "music", {"action": "pause"}),
    ("Stop music.", "music", {"action": "pause"}),
    ("play", "music", {"action": "play"}),
    ("play some music", "music", {"action": "play"}),
    ("skip this song", "music", {"action": "next"}),
    ("volume up", "music", {"action": "volume_up"}),
    ("Turn the volume down.", "music", {"action": "volume_down"}),
    ("set the heating to 21", "heating", {"temp": 21.0}),
    ("heating to 20.5 degrees", "heating", {"temp": 20.5}),
    ("I'm cold", "heating", {"delta": 1}),
    ("What's on tomorrow?", "calendar", {}),
    ("what time is it", "time", {}),
    ("What's the date?", "date", {}),
    ("Sterling, what day is it today", "date", {}),
    ("what is today's date", "date", {}),
    ("What can you do?", "abilities", {}),
    ("Sterling, what can you do in this room", "abilities", {}),
    ("what can you control", "abilities", {}),
])
def test_fast_commands(text, name, args):
    i = parse(text, NOW)
    assert i is not None and i.name == name and i.args == args

@pytest.mark.parametrize("text", ["what should I have for tea", "play something by Drake on the soundbar later",
                                   "can you dim the lights and put on jazz", "lights look weird"])
def test_everything_else_goes_to_claude(text):
    assert parse(text, NOW) is None

SPEAKERS = {"Bedroom HomePod": "media.bedroom"}

@pytest.mark.parametrize("text,action", [("play bedroom homepod", "play"), ("Pause  Bedroom   HOMEPOD", "pause"),
                                          ("Hey Sterling, play bedroom homepod please", "play")])
def test_play_pause_named_speaker(text, action):
    i = parse(text, NOW, speakers=SPEAKERS)
    assert i.name == "music" and i.args == {"action": action, "target": "media.bedroom"}

def test_bare_play_pause_unchanged_with_speakers():
    assert parse("play", NOW, speakers=SPEAKERS).args == {"action": "play"}
    assert parse("pause", NOW, speakers=SPEAKERS).args == {"action": "pause"}

@pytest.mark.parametrize("speakers", [SPEAKERS, None, {}])
def test_unknown_speaker_goes_to_claude(speakers):
    assert parse("play kitchen speaker", NOW, speakers=speakers) is None
    assert parse("play bedroom homepod", NOW) is None

def test_remind_in():
    i = parse("remind me to charge the bike in 20 minutes", NOW)
    assert i.args["text"] == "charge the bike"
    assert i.args["due"] == pytest.approx((NOW + dt.timedelta(minutes=20)).timestamp())

def test_remind_at_assumes_evening_when_morning_passed():
    text, due = parse_when("ring the garage at 6", NOW)
    assert text == "ring the garage"
    assert dt.datetime.fromtimestamp(due).hour == 18

def test_remind_tomorrow_at():
    text, due = parse_when("put the bins out tomorrow at 7am", NOW)
    d = dt.datetime.fromtimestamp(due)
    assert text == "put the bins out" and d.day == 11 and d.hour == 7

def test_remind_at_front():
    i = parse("remind me at 9pm to text mum", NOW)
    assert i.args["text"] == "text mum" and dt.datetime.fromtimestamp(i.args["due"]).hour == 21

def test_remind_no_time():
    i = parse("remind me to buy screws", NOW)
    assert i.args == {"text": "buy screws", "due": None}
