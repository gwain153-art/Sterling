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
    ("stop", "music", {"action": "pause", "bare": True}),
    ("Stop music.", "music", {"action": "pause"}),
    ("play", "music", {"action": "play"}),
    ("play some music", "music", {"action": "play"}),
    ("skip this song", "music", {"action": "next"}),
    ("volume up", "music", {"action": "volume_up"}),
    ("Turn the volume down.", "music", {"action": "volume_down"}),
    ("set the heating to 21", "heating", {"temp": 21.0}),
    ("heating to 20.5 degrees", "heating", {"temp": 20.5}),
    ("heating up", "heating", {"delta": 1}),
    ("Um, lights on.", "lights", {"on": True}),
])
def test_fast_commands(text, name, args):
    i = parse(text)
    assert i is not None and i.name == name and i.args == args

@pytest.mark.parametrize("text", ["what should I have for tea", "play something by Drake on the soundbar later",
                                   "can you dim the lights and put on jazz", "lights look weird",
                                   # questions, small talk and reminders are Claude's, not fixed answers
                                   "Night", "night night", "what's today", "What's on tomorrow?", "what time is it",
                                   "What's the date?", "what day is it", "What can you do?", "what can you control",
                                   "I'm cold", "go back", "how's my upgrade going?", "remind me to buy screws",
                                   "what's next"])
def test_everything_else_goes_to_claude(text):
    assert parse(text) is None

SPEAKERS = {"Bedroom HomePod": "media.bedroom"}

@pytest.mark.parametrize("text,action", [("play bedroom homepod", "play"), ("Pause  Bedroom   HOMEPOD", "pause"),
                                          ("Hey Sterling, play bedroom homepod please", "play")])
def test_play_pause_named_speaker(text, action):
    i = parse(text, speakers=SPEAKERS)
    assert i.name == "music" and i.args == {"action": action, "target": "media.bedroom"}

def test_bare_play_pause_unchanged_with_speakers():
    assert parse("play", speakers=SPEAKERS).args == {"action": "play"}
    assert parse("pause", speakers=SPEAKERS).args == {"action": "pause"}

@pytest.mark.parametrize("speakers", [SPEAKERS, None, {}])
def test_unknown_speaker_goes_to_claude(speakers):
    assert parse("play kitchen speaker", speakers=speakers) is None
    assert parse("play bedroom homepod") is None

def test_remind_at_assumes_evening_when_morning_passed():
    text, due = parse_when("ring the garage at 6", NOW)
    assert text == "ring the garage"
    assert dt.datetime.fromtimestamp(due).hour == 18

def test_remind_tomorrow_at():
    text, due = parse_when("put the bins out tomorrow at 7am", NOW)
    d = dt.datetime.fromtimestamp(due)
    assert text == "put the bins out" and d.day == 11 and d.hour == 7

def test_remind_at_front():
    text, due = parse_when("at 9pm text mum", NOW)
    assert text == "text mum" and dt.datetime.fromtimestamp(due).hour == 21
