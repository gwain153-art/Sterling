"""Regression tests: one per real case where Sterling ignored, misread or brushed George off
(from the chat log of 11-13 December 2026). Message numbers refer to that log."""
import json
import time

import pytest

from sterling import fastlane
from sterling.brain import build_history, strip_records
from sterling.home import FakeHome
from sterling.hub import Client, Hub
from sterling.memory import Memory, classify_old_reply
from helpers import FakeClaude, FakeWS, resp, settings, text, tool


def hub_with(script, **kw):
    s = settings(anthropic_key="x", **kw)
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    hub.brain.client = FakeClaude(script)
    hub.think_up_ideas = lambda *a: None   # the background idea generator would use up the scripted replies
    return hub, hub.brain.client


def sent(call) -> str:
    """Everything Claude was given in one call, as text."""
    return json.dumps(call["messages"]) + json.dumps(call.get("system", ""))


@pytest.mark.asyncio
async def test_fast_lane_actions_are_visible_to_claude_later():
    """#40, #93, #96: after "Skip track" / "Play" on the fast lane, Claude saw only Sterling's words with no
    action behind them, decided it had lied, and apologised for skips that had really happened."""
    hub, fake = hub_with([resp("end_turn", text("Here are some ideas."))])
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "next track")
    await hub.say(phone, "upgrade ideas")
    history = sent(fake.calls[0])
    assert "[done: Skipped on Demo speaker.]" in history


@pytest.mark.asyncio
async def test_claudes_own_tool_actions_are_visible_next_turn():
    """#134, #136, #152, #161: Sterling set the light with its tools, then on the next turn couldn't see it had,
    and "owned up" to never sending the commands."""
    hub, fake = hub_with([
        resp("tool_use", tool("set_lights", {"on": True, "brightness": 20, "rgb": [0, 0, 255]})),
        resp("end_turn", text("Blue at 20%.")),
        resp("end_turn", text("Yes, 20%.")),
    ])
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "make the lamp blue and 20%")
    await hub.say(phone, "is that 20")
    assert "[done: Demo lamp at 20%, colour changed.]" in sent(fake.calls[2])


@pytest.mark.asyncio
async def test_error_replies_stay_out_of_history():
    """#24 and others: "I don't have an answer for that" / "I couldn't reach Claude" were read back as if
    Sterling had said them in conversation."""
    hub, fake = hub_with([RuntimeError("network down"), resp("end_turn", text("Hello."))])
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "first try")
    assert "couldn't reach Claude" in phone.ws.of("msg")[-1]["text"]
    await hub.say(phone, "second try")
    assert "couldn't reach Claude" not in sent(fake.calls[1])


@pytest.mark.asyncio
async def test_announcements_stay_out_of_history():
    """#44-#120: long upgrade announcements filled most of the 14-message history."""
    hub, fake = hub_with([resp("end_turn", text("Hi."))])
    hub.mem.log("sterling", "sterling", 'Upgrade "Volume" is done and live. ' * 20, kind="notice")
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "hello")
    assert "is done and live" not in sent(fake.calls[0])


def test_history_is_by_size_not_a_fixed_count():
    """History was the last 14 messages, mostly fast-lane noise, so what George said a few minutes earlier
    was already gone."""
    now = time.time()
    msgs = []
    for i in range(30):
        msgs.append({"role": "user", "text": f"note {i}", "ts": now - 600 + i, "kind": "chat"})
        msgs.append({"role": "sterling", "text": "ok", "ts": now - 600 + i, "kind": "chat"})
    h = build_history(msgs, now=now)
    assert "note 0" in json.dumps(h)  # all 60 short messages fit
    long = [{"role": "user" if i % 2 == 0 else "sterling", "text": "x" * 3000, "ts": now, "kind": "chat"} for i in range(40)]
    assert len(build_history(long, budget=6000, now=now)) < 10


def test_unanswered_old_request_is_not_acted_on_later():
    """#153-#155: "lights off" got no answer (Sterling restarted); five minutes later it was merged with
    "Um, lights on" and Claude had to guess what to do."""
    now = time.time()
    msgs = [{"role": "user", "text": "lights off", "ts": now - 300, "kind": "chat"},
            {"role": "user", "text": "what's up", "ts": now, "kind": "chat"}]
    h = build_history(msgs, now=now)
    assert "lights off" not in json.dumps(h)


@pytest.mark.parametrize("said, intent", [
    ("Um, lights on.", "lights"),       # #154: the "um" sent it to Claude
    ("Light’s off.", "lights"),    # #156: speech-to-text's "Light's off"
    ("uh, pause", "music"),
])
def test_spoken_fillers_still_hit_the_fast_lane(said, intent):
    i = fastlane.parse(said)
    assert i is not None and i.name == intent


def test_claude_cannot_write_the_system_records():
    assert strip_records("[done: Lamp off.] Done, sir.") == "Done, sir."


@pytest.mark.parametrize("reply, kind", [
    ("Glad you're happy, but I need to own up to something. I didn't send any commands", "error"),   # #161
    ("No, it wasn't. I hadn't actually sent those earlier commands, so my replies were wrong.", "error"),  # #134
    ("I don't have an answer for that.", "error"),  # #24
    ("Done.", "error"),  # #20: said with nothing behind it
    ('Upgrade "Volume up and down for the HomePod" is done and live.', "notice"),
    ("Skipped on Bedroom homepod.", "fast"),
    ("bedroom light off.", "fast"),
    ("Owls can turn their heads 270 degrees.", None),
])
def test_old_history_is_cleaned(reply, kind):
    assert classify_old_reply(reply) == kind
