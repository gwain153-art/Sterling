"""Chatting like the Claude app: stop a reply, add to it while it's working, see its steps, and nothing else waits for it."""
import asyncio
from types import SimpleNamespace as NS

import pytest

from sterling.brain import build_history, step_label
from sterling.home import FakeHome
from sterling.hub import Client, Hub
from sterling.memory import Memory
from helpers import FakeClaude, FakeWS, resp, settings, text, tool


class Gated(FakeClaude):
    """Each reply waits for its gate to open, after streaming its first words."""
    def __init__(self, script):
        super().__init__(script)
        self.gates = [asyncio.Event() for _ in script]

    def stream(self, **kw):
        gate, r = self.gates[len(self.calls)], self._next(kw)

        class S:
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            def __aiter__(self):
                async def gen():
                    for b in r.content:
                        if b.type == "text":
                            yield NS(type="text", text=b.text)
                    await gate.wait()
                return gen()
            async def get_final_message(self): return r
        return S()


def make(script):
    s = settings(anthropic_key="x")
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    hub.think_up_ideas = lambda *a: None
    hub.brain.client = Gated(script)
    return hub, hub.brain.client


async def settle():
    for _ in range(60):
        await asyncio.sleep(0)


async def join(hub, kind):
    c = Client(FakeWS(), kind)
    await hub.join(c)
    return c


@pytest.mark.asyncio
async def test_stop_keeps_what_was_written_and_the_chat_carries_on():
    hub, fake = make([resp("end_turn", text("Once upon a time")), resp("end_turn", text("Hello."))])
    phone = await join(hub, "phone")
    going = asyncio.create_task(hub.say(phone, "tell me a long story"))
    await settle()
    assert phone.ws.of("busy")[-1]["on"] is True
    await hub.handle(phone, {"t": "stop", "chat": 0})
    await asyncio.wait_for(going, 1)
    assert phone.ws.of("msg")[-1]["text"] == "Once upon a time\n\n(Stopped.)"
    assert phone.ws.of("busy")[-1]["on"] is False and phone.ws.of("mode")[-1]["mode"] == "idle" and not hub.turns
    fake.gates[1].set()
    await asyncio.wait_for(hub.say(phone, "hi"), 1)
    assert phone.ws.of("msg")[-1]["text"] == "Hello."


@pytest.mark.asyncio
async def test_what_he_adds_is_taken_in_at_the_next_step():
    hub, fake = make([resp("tool_use", text("Looking."), tool("list_reminders", {})), resp("end_turn", text("Both done."))])
    phone = await join(hub, "phone")
    going = asyncio.create_task(hub.say(phone, "any reminders"))
    await settle()
    await hub.say(phone, "and the weather")                     # returns at once: it joins the reply under way
    assert phone.ws.of("msg")[-1]["added"] and len(fake.calls) == 1
    for g in fake.gates: g.set()
    await asyncio.wait_for(going, 1)
    assert len(fake.calls) == 2 and "and the weather" in str(fake.calls[1]["messages"][-1])
    assert phone.ws.of("step")[0]["text"] == "Checking reminders"
    last = phone.ws.of("msg")[-1]
    assert last["text"] == "Looking.\n\nBoth done." and last["tail"] == "Both done."
    h = build_history(hub.mem.recent(10, chat=0), now=hub.mem.recent(1)[0]["ts"] + 9999)
    assert "any reminders" in h[0]["content"] and "and the weather" in h[0]["content"]   # neither is lost later


@pytest.mark.asyncio
async def test_something_added_as_the_answer_ends_still_gets_an_answer():
    hub, fake = make([resp("end_turn", text("First.")), resp("end_turn", text("Second."))])
    phone = await join(hub, "phone")
    going = asyncio.create_task(hub.say(phone, "one"))
    await settle()
    await hub.say(phone, "two")
    for g in fake.gates: g.set()
    await asyncio.wait_for(going, 1)
    assert len(fake.calls) == 2 and phone.ws.of("msg")[-1]["text"] == "First.\n\nSecond."


@pytest.mark.asyncio
async def test_the_room_and_other_chats_do_not_wait_for_a_long_answer():
    hub, fake = make([resp("end_turn", text("Thinking hard")), resp("end_turn", text("Half past nine."))])
    phone, voice = await join(hub, "phone"), await join(hub, "voice")
    cid = hub.mem.add_chat()
    going = asyncio.create_task(hub.say(phone, "plan my week", chat=cid))
    await settle()
    await asyncio.wait_for(hub.say(phone, "lights off", chat=cid), 1)
    assert hub.home.room.of("light")[0].on is False and phone.ws.of("msg")[-1]["quick"] is True
    fake.gates[1].set()
    await asyncio.wait_for(hub.say(voice, "what time is gym"), 1)
    assert voice.ws.of("msg")[-1]["text"] == "Half past nine." and not going.done()
    assert "mode" not in [m["t"] for m in phone.ws.sent[-1:]] or phone.ws.of("mode")[-1]["mode"] == "thinking"
    fake.gates[0].set()
    await asyncio.wait_for(going, 1)


@pytest.mark.asyncio
async def test_the_walls_chat_window_is_read_not_spoken_but_its_quick_box_still_is():
    hub, fake = make([resp("end_turn", text("**Yes.**")), resp("end_turn", text("Yes."))])
    for g in fake.gates: g.set()
    wall, voice = await join(hub, "wall"), await join(hub, "voice")
    await hub.handle(wall, {"t": "say", "text": "is it late", "chat": 0, "typed": True})
    assert not voice.ws.of("speak") and wall.ws.of("msg")[-1]["speak"] is False
    assert "markdown works" in str(fake.calls[0]["messages"][-1])
    await hub.handle(wall, {"t": "say", "text": "is it late"})
    assert voice.ws.of("speak")[-1]["text"] == "Yes." and "no markdown" in str(fake.calls[1]["messages"][-1])


@pytest.mark.asyncio
async def test_coming_back_to_a_chat_shows_the_reply_still_being_written():
    hub, fake = make([resp("end_turn", text("Half an answer"))])
    phone = await join(hub, "phone")
    cid = hub.mem.add_chat()
    going = asyncio.create_task(hub.say(phone, "long one", chat=cid))
    await settle()
    hub.drop(phone)                                            # the phone's screen locked
    again = await join(hub, "phone")
    await hub.handle(again, {"t": "chat", "op": "open", "id": cid})
    assert again.ws.of("busy")[-1]["text"] == "Half an answer"
    fake.gates[0].set()
    await asyncio.wait_for(going, 1)
    assert again.ws.of("msg")[-1]["text"] == "Half an answer"


@pytest.mark.asyncio
async def test_the_wall_cannot_stop_or_see_a_private_reply():
    hub, fake = make([resp("end_turn", text("Secret"))])
    phone, wall = await join(hub, "phone"), await join(hub, "wall")
    going = asyncio.create_task(hub.say(phone, "private thing", private=True))
    await settle()
    await hub.handle(wall, {"t": "stop", "chat": 0}); await hub.handle(wall, {"t": "chat", "op": "open", "id": 0})
    await settle()
    assert not going.done() and not wall.ws.of("busy") and not wall.ws.of("delta")
    fake.gates[0].set()
    await asyncio.wait_for(going, 1)


def test_step_labels_read_naturally():
    assert step_label("email_search", {"query": "apple arcade"}) == "Searching email: apple arcade"
    assert step_label("some_new_tool", {}) == "Some new tool"
