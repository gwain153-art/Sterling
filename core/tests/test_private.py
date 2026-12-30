"""Who sees and hears what (audience.py). Other people may be in the room, which is the wall and the voice service, and an
ordinary phone chat is copied to the wall. A private chat, and his phone's own screens, are his alone.

- private: it came from a private chat, so it's only used there and shown on his phone.
- quiet: about money or health, or a note he has listed (VAULT_QUIET). Not offered to the room, but found if he asks there."""
import asyncio
import datetime as dt
import json
import time

import pytest

from sterling import upgrades as up
from sterling.home import FakeHome
from sterling.hub import Client, Hub
from sterling.memory import Memory
from sterling.memorypass import MemoryPass
from sterling.recall import Recall
from helpers import FakeClaude, FakeWS, resp, settings, text, tool
from test_recall import WordEmbedder

WORD = "zorbleflax"    # made up, so wherever it turns up, it came from here
MORNING = dt.datetime.now().replace(hour=8, minute=5, second=0, microsecond=0)


class Mailbox:
    """A connected Google account with one unread email and an empty calendar."""
    connected = configured = True

    def status(self):
        return "connected"

    async def search(self, query, limit=10):
        return [{"id": "m1", "from": "Rowan <rowan@example.com>", "subject": f"Your {WORD} results",
                 "date": "Mon, 14 Dec 2026 09:00:00 +0000", "unread": True}]

    async def events(self, *a, **kw):
        return []


def make(tmp_path, **kw):
    s = settings(**{"anthropic_key": "x", "ideas_auto": False, "data_dir": tmp_path / "data", **kw})
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    hub.brain.client = FakeClaude([])
    hub.night_override = False
    hub.proactive.clock = lambda: MORNING
    return hub


async def join(hub, *kinds):
    out = [Client(FakeWS(), k) for k in kinds or ("phone", "wall", "voice")]
    for c in out:
        await hub.join(c)
    return out


async def settle(hub):
    for _ in range(20):
        await asyncio.sleep(0)
    if hub._tasks:
        await asyncio.gather(*list(hub._tasks))


def sent(*clients) -> str:
    """Everything these screens or the voice service have been sent."""
    return json.dumps([c.ws.sent for c in clients], default=str)


async def say(hub, c, words, *tools, private=False, reply="Very good.", **kw) -> str:
    """George says `words`; Claude uses `tools`, then answers. Returns everything Claude was sent for it."""
    fake = hub.brain.client
    n = len(fake.calls)
    if tools:
        fake.script.append(resp("tool_use", *[tool(name, args, f"t{i}") for i, (name, args) in enumerate(tools)]))
    fake.script.append(resp("end_turn", text(reply)))
    await hub.say(c, words, private=private, **kw)
    assert not fake.script, "Claude wasn't asked"
    return json.dumps(fake.calls[n:], default=str)


def result(calls: str, n: int = 0) -> str:
    """What Claude's nth tool told it, from what say() returned."""
    return json.loads(calls)[-1]["messages"][-1]["content"][n]["content"]


def js(**out):
    return resp("end_turn", text(json.dumps(out)))


def index(hub, monkeypatch, notes=None, quiet=()) -> Recall:
    """The memory index, with a stand-in for the model that scores shared words. What's been said so far is taken as old:
    past the end of the recent history, so only memory can bring it up."""
    import sterling.brain as brain
    if last := hub.mem.last_message():
        hub.mem.set("history_from", last["id"])
    monkeypatch.setattr(brain, "MIN_SCORE", 0.2)
    monkeypatch.setattr(brain, "RECALL_TOOL_MIN", 0.2)
    r = Recall(hub.mem, WordEmbedder(), notes)
    r.quiet = quiet
    hub.recall = hub.brain.recall = r
    r.sync()
    return r


# ---------- reminders ----------
@pytest.mark.asyncio
async def test_a_private_reminder_comes_up_on_his_phone_only(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await say(hub, phone, "remind me about that thing", ("add_reminder", {"text": f"The {WORD}", "when": "in 2 minutes"}), private=True)
    assert WORD in json.dumps(phone.ws.of("state")[-1]["reminders"])
    hub.mem._q("update reminders set due=?", (time.time() - 1,))
    await hub.tick(); await settle(hub)
    assert [m["text"] for m in phone.ws.of("reminder")] == [f"The {WORD}"]
    assert [n for n in hub.home.notifications if WORD in n]
    assert WORD not in sent(wall) and WORD not in sent(voice)


@pytest.mark.asyncio
async def test_any_other_reminder_still_comes_up_in_the_room(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await say(hub, phone, "remind me about the bins", ("add_reminder", {"text": "The bins", "when": "in 2 minutes"}))
    hub.mem._q("update reminders set due=?", (time.time() - 1,))
    await hub.tick(); await settle(hub)
    for c in (phone, wall, voice):
        assert [m["text"] for m in c.ws.of("reminder")] == ["The bins"]


@pytest.mark.asyncio
@pytest.mark.parametrize("topic", ["health", "money"])
async def test_a_money_or_health_reminder_comes_up_where_he_asked_for_it(tmp_path, topic):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    call = ("add_reminder", {"text": f"The {WORD}", "when": "in 2 minutes", "topic": topic})
    await say(hub, phone, "remind me about that thing", call)          # typed on his phone: kept there
    hub.mem._q("update reminders set due=?", (time.time() - 1,))
    await hub.tick(); await settle(hub)
    assert len(phone.ws.of("reminder")) == 1 and WORD not in sent(wall, voice)
    await say(hub, voice, "remind me about that thing", call)          # asked for in the room: said in the room
    hub.mem._q("update reminders set due=? where notified=0", (time.time() - 1,))
    await hub.tick(); await settle(hub)
    assert len(phone.ws.of("reminder")) == 2 and len(voice.ws.of("reminder")) == len(wall.ws.of("reminder")) == 1


@pytest.mark.asyncio
async def test_asked_in_the_room_the_list_says_how_many_are_private_not_what_they_are(tmp_path):
    hub = make(tmp_path)
    phone, voice = await join(hub, "phone", "voice")
    await say(hub, phone, "remind me about that thing", ("add_reminder", {"text": f"The {WORD}"}), private=True)
    await say(hub, phone, "remind me about the bins", ("add_reminder", {"text": "The bins"}))
    heard = await say(hub, voice, "what are my reminders", ("list_reminders", {}))
    assert WORD not in heard and "The bins" in heard and "1 private left out" in heard
    assert "1 private left out" in hub.brain.client.calls[-1]["messages"][-3]["content"]      # what he's told unasked adds up too
    # nor can the room cancel it, or find out by asking whether there is one like it
    guess = result(await say(hub, voice, "cancel the odd one", ("cancel_reminder", {"reminder": WORD[:6]})))
    other = result(await say(hub, voice, "cancel the odd one", ("cancel_reminder", {"reminder": "qqqq"})))
    assert guess.replace(WORD[:6], "") == other.replace("qqqq", "")
    assert len(hub.mem.reminders()) == 2
    assert WORD in await say(hub, phone, "what are my reminders", ("list_reminders", {}), private=True)


@pytest.mark.asyncio
async def test_a_list_gives_a_quiet_one_its_place_and_its_words_only_when_he_asks_for_those(tmp_path):
    hub = make(tmp_path)
    phone, voice = await join(hub, "phone", "voice")
    await say(hub, phone, "remind me about that thing", ("add_reminder", {"text": f"The {WORD}", "when": "in 1 minute", "topic": "health"}))
    await say(hub, phone, "remind me about the bins", ("add_reminder", {"text": "The bins"}))
    for c in (voice, phone):                       # an ordinary phone chat shows on the wall as well
        listed = result(await say(hub, c, "what are my reminders", ("list_reminders", {})))
        assert WORD not in listed and "1. (kept to his phone)" in listed and "2. The bins" in listed
        assert f"1. The {WORD}" in await say(hub, c, "what's the one on my phone", ("list_reminders", {"quiet": True}))
    await say(hub, voice, "cancel the first one", ("cancel_reminder", {"reminder": "1"}))      # the numbers are the same ones
    assert [r["text"] for r in hub.mem.reminders()] == ["The bins"]


@pytest.mark.asyncio
async def test_what_is_plainly_about_money_or_health_is_quiet_without_anyone_saying_so(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await say(hub, phone, "a few things", ("add_reminder", {"text": f"Pay £20 to {WORD}"}),
              ("request_change", {"title": f"A {WORD} budget tile", "details": "Show the budget on the phone."}),
              ("pending_request", {"action": "save", "text": f"Book the {WORD} physio: the site was down"}),
              ("remember", {"kind": "fact", "text": f"Has {WORD} asthma.", "topic": "about"}))
    st, room = phone.ws.of("state")[-1], wall.ws.of("state")[-1]
    for k in ("reminders", "approvals", "pending"):
        assert WORD in json.dumps(st[k]) and room[k] == [], k
    assert hub.mem.facts()[0]["topic"] == "health"
    await hub.approve(phone, st["approvals"][0]["id"], True)
    j = hub.upgrades.jobs()[0]
    j.update(status="done", summary=f"The {WORD} tile is up."); up.write_json(hub.upgrades.dir / f"{j['id']}.json", j)
    await hub.tick(); await settle(hub)
    assert len(phone.ws.of("upgrade")) == 1 and not wall.ws.of("upgrade") and WORD not in sent(voice)
    assert WORD not in json.dumps(wall.ws.of("state")) and WORD not in json.dumps(hub.brain.system())
    # asked for out loud, it's said out loud
    await say(hub, voice, "a few things", ("add_reminder", {"text": f"Pay £30 to {WORD}"}))
    assert WORD in json.dumps(wall.ws.of("state")[-1]["reminders"])


@pytest.mark.asyncio
async def test_his_iphones_list_gives_up_money_and_health_only_when_asked(tmp_path):
    hub = make(tmp_path)
    phone, voice = await join(hub, "phone", "voice")
    hub.home.room.todo_entity = "todo.x"
    async def todo():
        return [{"summary": f"Pay {WORD} £20", "due": "2026-12-28", "description": f"{WORD} again"}, {"summary": "Buy milk"}]
    hub.home.todo = todo
    for c in (voice, phone):
        heard = await say(hub, c, "what's on my list", ("iphone_reminders", {}))
        assert WORD not in heard and "(kept to his phone) (due 2026-12-28)" in heard and "Buy milk" in heard
        assert f"Pay {WORD}" in await say(hub, c, "who do i owe money", ("iphone_reminders", {"quiet": True}))
    assert f"Pay {WORD}" in await say(hub, phone, "what's on my list", ("iphone_reminders", {}), private=True)


@pytest.mark.asyncio
async def test_an_upgrade_about_money_keeps_its_place_in_the_list(tmp_path):
    hub = make(tmp_path)
    hub.actions.self_upgrades("tap")
    phone, voice = await join(hub, "phone", "voice")
    for title in ("Rain on the wall", f"A {WORD} budget tile"):
        await say(hub, phone, "propose that", ("request_change", {"title": title, "details": "Add it."}))
        await hub.approve(phone, hub.mem.approvals()[0]["id"], True)
    heard = await say(hub, voice, "how are the upgrades going", ("upgrade_status", {}))
    assert WORD not in heard and '1. "(kept to his phone)" queued\n2. "Rain on the wall" queued' in result(heard)
    assert WORD in result(await say(hub, voice, "and the one on my phone", ("upgrade_status", {"quiet": True})))
    await say(hub, voice, "drop the first one", ("remove_upgrade", {"upgrade": "1", "confirm": True}))      # the numbers are the same ones
    assert WORD in json.dumps(hub.upgrades.jobs()) and len(hub.upgrades.jobs()) == 2                        # but upgrades aren't changed by voice


# ---------- conversation ----------
@pytest.mark.asyncio
async def test_a_private_exchange_is_only_there_in_a_private_chat(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await say(hub, phone, f"I'm worried about the {WORD}", private=True, reply=f"The {WORD} will keep till Monday.")
    ask = "what were we just talking about"
    assert WORD not in await say(hub, voice, ask)
    assert WORD not in await say(hub, wall, ask)
    assert WORD not in await say(hub, wall, ask, typed=True)      # typed on the wall's Chats screen
    assert WORD not in await say(hub, phone, ask)                 # an ordinary phone chat shows on the wall as well
    mine = await say(hub, phone, ask, private=True)
    assert f"worried about the {WORD}" in mine and f"The {WORD} will keep" in mine
    assert WORD not in sent(wall, voice)
    assert WORD in json.dumps(hub.history(phone, 0)) and WORD not in json.dumps(hub.history(wall, 0))


@pytest.mark.asyncio
async def test_money_talk_on_his_phone_isnt_part_of_a_spoken_conversation(tmp_path):
    """The "Hey Sterling" chat is shared by his phone and the room, and it needn't have been private to be awkward aloud."""
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await say(hub, phone, "how much is in the tin", reply=f"£40, last time you counted the {WORD}.")
    await say(hub, phone, "sort that out then", ("add_reminder", {"text": f"Count the {WORD} savings"}))     # only what it did says so
    await say(hub, phone, "is it cold out", reply="Bitterly.")
    ask = "what were we just talking about"
    for c in (voice, wall):
        heard = await say(hub, c, ask)
        assert WORD not in heard and "in the tin" not in heard and "Bitterly." in heard
        assert "kept back here" in hub.brain.client.calls[-1]["messages"][-1]["content"]                    # so it can offer to look
        assert WORD in result(await say(hub, c, "how much was it", ("recall", {"query": "counted", "quiet": True})))
    # he can carry on with it where he typed it, or with the chat open in front of him
    assert WORD in await say(hub, phone, ask) and WORD in await say(hub, wall, ask, typed=True)
    # and what he does ask for out loud is part of the conversation
    await say(hub, voice, "what do i owe rowan", reply="£15, sir.")
    assert "15, sir." in await say(hub, voice, "and what was that again")


@pytest.mark.asyncio
async def test_what_sterling_says_unprompted_stays_in_the_conversation(tmp_path):
    """So that "less of that" still means something, whatever he typed on his phone just before."""
    hub = make(tmp_path)
    phone, voice = await join(hub, "phone", "voice")
    await say(hub, phone, "is it cold out", reply="Bitterly.")
    await say(hub, phone, "how much is in the tin", reply=f"£40, last time you counted the {WORD}.")
    hub.mem.log("sterling", "sterling", "The gym is in ten minutes.", kind="proactive")
    heard = await say(hub, voice, "less of that")
    assert "The gym is in ten minutes." in heard and WORD not in heard


@pytest.mark.asyncio
async def test_after_a_private_exchange_sterling_can_tell_him_where_it_went(tmp_path):
    """Back in an ordinary phone chat he may refer to it. Sterling knows there is something, and nothing in the room does."""
    hub = make(tmp_path)
    phone, voice = await join(hub, "phone", "voice")
    note = lambda: hub.brain.client.calls[-1]["messages"][-1]["content"]
    await say(hub, phone, "how are you today")
    before = note()
    await say(hub, phone, f"about the {WORD}", private=True)
    assert "private chat" in note()
    await say(hub, phone, "so what do you think")
    assert "private messages" in note() and "private messages" not in before
    await say(hub, voice, "so what do you think")
    assert "private messages" not in note()


@pytest.mark.asyncio
async def test_a_chat_that_began_private_stays_private_whatever_the_switch_says(tmp_path):
    hub = make(tmp_path)
    phone, wall = await join(hub, "phone", "wall")
    await hub.handle(phone, {"t": "chat", "op": "new", "private": True})
    cid = phone.ws.of("history")[-1]["chat"]
    await say(hub, phone, f"about the {WORD}", chat=cid, private=True)
    await say(hub, phone, f"more about the {WORD}", chat=cid, private=False)
    assert all(m["private"] for m in hub.mem.recent(10, chat=cid))
    assert WORD not in sent(wall)


@pytest.mark.asyncio
async def test_an_ordinary_phone_chat_still_shows_on_the_wall(tmp_path):
    hub = make(tmp_path)
    phone, wall = await join(hub, "phone", "wall")
    await say(hub, phone, "is it cold out", reply="Bitterly.")
    assert wall.ws.of("convo")[-1] == {"t": "convo", "from": "phone", "q": "is it cold out", "a": "Bitterly."}


# ---------- memory ----------
@pytest.mark.asyncio
async def test_private_chats_are_only_remembered_in_a_private_chat(tmp_path, monkeypatch):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    cid = hub.mem.add_chat(private=True)        # another chat, so only memory can bring it up
    await say(hub, phone, f"the tuesday appointment is about the {WORD}", chat=cid, private=True, reply=f"The {WORD}, noted.")
    index(hub, monkeypatch)
    ask, look = "what is the tuesday appointment about", ("recall", {"query": "tuesday appointment", "quiet": True})
    for c in (voice, wall, phone):
        assert WORD not in await say(hub, c, ask, look)
    assert WORD in await say(hub, phone, ask, private=True)                                     # matched by itself
    assert WORD in await say(hub, phone, "anything else i should know", look, private=True)     # and by the tool
    # "and that?" is searched for together with what he said before it, so that has to be left out as well
    await say(hub, phone, f"tell me about the {WORD}", private=True)
    seen = []
    monkeypatch.setattr(hub.recall.e, "embed_query", lambda q, was=hub.recall.e.embed_query: (seen.append(q), was(q))[1])
    await say(hub, voice, "and that?")
    assert seen and WORD not in " ".join(seen)


@pytest.mark.asyncio
async def test_the_recall_tool_never_says_whether_a_private_chat_matched(tmp_path, monkeypatch):
    hub = make(tmp_path)
    phone, voice = await join(hub, "phone", "voice")
    cid = hub.mem.add_chat(private=True)
    await say(hub, phone, f"the tuesday appointment is about the {WORD}", chat=cid, private=True)
    index(hub, monkeypatch)
    for quiet in ({}, {"quiet": True}):
        hit = result(await say(hub, voice, "look that up", ("recall", {"query": "tuesday appointment", **quiet})))
        miss = result(await say(hub, voice, "look that up", ("recall", {"query": "xylophone qqqq", **quiet})))
        assert hit == miss and "rivate chat" in hit      # it says where private chats are, the same every time


@pytest.mark.asyncio
async def test_the_same_words_said_openly_are_still_remembered(tmp_path, monkeypatch):
    hub = make(tmp_path)
    phone, voice = await join(hub, "phone", "voice")
    for private in (True, False):
        await say(hub, phone, "the spare key is under the green pot", chat=hub.mem.add_chat(private=private), private=private)
    index(hub, monkeypatch)
    assert "green pot" in await say(hub, voice, "where is the spare key")


@pytest.mark.asyncio
@pytest.mark.parametrize("topic", ["plans", "people"])    # one matched to what he says, one that's normally in every prompt
async def test_a_fact_saved_in_a_private_chat_is_private(tmp_path, monkeypatch, topic):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    index(hub, monkeypatch)
    await say(hub, phone, "keep this to yourself", ("remember", {"kind": "fact", "text": f"Rowan's party is the {WORD}.", "topic": topic}), private=True)
    hub.mem._q("delete from messages")          # so only the fact can bring it up
    ask, look = "what is rowan's party", ("recall", {"query": "rowan's party"})
    for c in (voice, wall, phone):
        assert WORD not in await say(hub, c, ask, look)
    assert WORD in await say(hub, phone, ask, private=True)
    # the room can't change it, forget it, or learn that it's there by saving it again
    await say(hub, voice, "about rowan's party", ("remember", {"kind": "fact", "text": f"Rowan's party is the {WORD}.", "topic": topic}))
    assert "Already in memory" not in json.dumps(hub.brain.client.calls[-1], default=str)
    await say(hub, wall, "forget that", ("forget", {"kind": "fact", "id": 1}), ("update_memory", {"kind": "fact", "id": 1, "text": "Nothing."}))
    assert WORD in hub.mem.facts()[0]["text"] + hub.mem.facts()[1]["text"] and len(hub.mem.facts()) == 2
    assert WORD in json.dumps(phone.ws.of("memory")[-1])      # his phone's Memory screen lists everything


@pytest.mark.asyncio
async def test_he_can_open_a_private_fact_up_and_close_it_again(tmp_path):
    hub = make(tmp_path)
    phone, voice = await join(hub, "phone", "voice")
    await say(hub, phone, "remember this", ("remember", {"kind": "fact", "text": "Rowan's party is on Friday.", "topic": "people"}), private=True)
    assert "Rowan's party" not in await say(hub, voice, "hello there")      # not "Friday": the turn note says what day it is
    await say(hub, phone, "that one's not private", ("update_memory", {"kind": "fact", "id": 1, "private": False}), private=True)
    assert "Rowan's party is on Friday." in await say(hub, voice, "hello there")
    await say(hub, phone, "keep it quiet after all", ("update_memory", {"kind": "fact", "id": 1, "private": True}))
    assert "Rowan's party" not in json.dumps(hub.brain.system())
    # something new about it, said privately, is private too
    hub.mem.add_fact("Rides a green bike.", "about")
    await say(hub, phone, "it's sold", ("update_memory", {"kind": "fact", "id": 2, "text": f"Sold the bike for a {WORD}."}), private=True)
    assert WORD not in json.dumps(hub.brain.system()) and hub.mem.facts()[0]["text"].startswith("Sold")


@pytest.mark.asyncio
async def test_kept_private_from_an_ordinary_chat_it_isnt_repeated_in_that_chats_record(tmp_path):
    hub = make(tmp_path)
    phone, voice = await join(hub, "phone", "voice")
    hub.mem.add_fact(f"Has a {WORD}.", "about")
    await say(hub, phone, "keep the first one private", ("update_memory", {"kind": "fact", "id": 1, "private": True}),
              ("remember", {"kind": "fact", "text": f"Another {WORD}.", "topic": "about", "private": True}))
    assert [f["private"] for f in hub.mem.facts()] == [1, 1]
    assert WORD not in await say(hub, voice, "what did you just do")


@pytest.mark.asyncio
async def test_a_standing_rule_applies_everywhere_wherever_he_gave_it(tmp_path):
    hub = make(tmp_path)
    phone, voice = await join(hub, "phone", "voice")
    await say(hub, phone, "from now on call me captain", ("remember", {"kind": "rule", "text": "Call him captain."}), private=True)
    assert "Call him captain." in await say(hub, voice, "hello there")


# ---------- the background memory pass ----------
@pytest.mark.asyncio
async def test_private_lines_are_filed_on_their_own_and_never_summarised(tmp_path):
    hub = make(tmp_path)
    mem = hub.mem
    for i in range(60):
        private = i % 3 == 0
        for role in ("user", "sterling"):
            mid = mem.log("phone", role, f"{WORD if private else 'gardening'} {i} " + "words " * 60, private=private)
            mem._q("update messages set ts=? where id=?", (time.time() - 5000 + i, mid))
    openly = {"add_facts": [{"text": "Has an allotment.", "topic": "home"}], "update_facts": [], "add_rules": [], "letdowns": [],
              "summary": "They talked about gardening. He has £300 in savings. It rained."}      # it was asked to leave money out
    privately = {"add_facts": [{"text": f"Has a {WORD}.", "topic": "about"}], "update_facts": [], "add_rules": [],
                 "letdowns": [{"request": f"the {WORD}", "what": f"It lost the {WORD}."}], "summary": f"All about the {WORD}."}
    # whichever order it asks in, the lines it was sent decide which reply is the right one
    answer = lambda kw: js(**(privately if WORD in json.dumps(kw["messages"]) else openly))
    hub.brain.client = fake = FakeClaude([answer, answer])
    await MemoryPass(mem, hub.brain, hub.s).run()
    asked = [json.dumps(c["messages"]) for c in fake.calls]
    assert len(asked) == 2 and sum(WORD in a for a in asked) == 1 and sum("gardening" in a for a in asked) == 1
    assert mem.get("summary") == "They talked about gardening. It rained."
    assert int(mem.get("history_from")) > 0 and mem.get("facts_cursor") == str(mem.last_message()["id"])
    assert {f["text"]: bool(f["private"]) for f in mem.facts()} == {"Has an allotment.": False, f"Has a {WORD}.": True}
    assert WORD not in json.dumps(mem.failures())


@pytest.mark.asyncio
async def test_private_messages_leave_the_history_even_when_there_is_nothing_to_summarise(tmp_path):
    hub = make(tmp_path)
    for i in range(40):
        for role in ("user", "sterling"):
            mid = hub.mem.log("phone", role, f"{WORD} {i} " + "words " * 60, private=True)
            hub.mem._q("update messages set ts=? where id=?", (time.time() - 5000 + i, mid))
    hub.brain.client = fake = FakeClaude([js(add_facts=[], update_facts=[], add_rules=[], letdowns=[], summary=f"The {WORD}.")])
    mp = MemoryPass(hub.mem, hub.brain, hub.s)
    await mp.run()
    assert len(fake.calls) == 1 and not (hub.mem.get("summary") or "")
    assert int(hub.mem.get("history_from") or 0) > 0 and not mp.due()


@pytest.mark.asyncio
async def test_nothing_is_filed_until_both_halves_came_back(tmp_path):
    hub = make(tmp_path)
    for private in (False, True):
        mid = hub.mem.log("phone", "user", "something worth keeping", private=private)
        hub.mem._q("update messages set ts=? where id=?", (time.time() - 5000, mid))
    good = js(add_facts=[{"text": "Keeps bees.", "topic": "home"}], update_facts=[], add_rules=[], letdowns=[], summary="")
    hub.brain.client = FakeClaude([good, RuntimeError("no network")])
    mp = MemoryPass(hub.mem, hub.brain, hub.s)
    await mp.run()
    assert hub.mem.facts() == [] and not mp.due() and mp.due(time.time() + 3600)   # all of it is tried again, after a wait


# ---------- money, health and quiet notes ----------
@pytest.mark.asyncio
async def test_quiet_things_wait_to_be_asked_for_in_the_room(tmp_path, monkeypatch):
    notes = tmp_path / "notes"
    (notes / "areas" / "Finance").mkdir(parents=True)
    (notes / "areas" / "Finance" / "jar.md").write_text(f"---\ntitle: Holiday fund\n---\nThe holiday fund is in the {WORD} jar.\n")
    (notes / "areas" / "garden.md").write_text("---\ntitle: Garden\n---\nThe holiday cottage has a garden.\n")
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    index(hub, monkeypatch, notes, quiet=("finance",))
    ask, look = "how is the holiday fund", {"query": "holiday fund jar"}
    for c in (voice, wall, phone):
        heard = await say(hub, c, ask, ("recall", look))
        assert WORD not in heard and "holiday cottage" in heard                                       # the ordinary note is offered
        assert "There's more" in heard                                                               # and it says there's another
        assert WORD in await say(hub, c, ask, ("recall", {**look, "quiet": True}))                   # which he gets when he asks
    assert WORD in await say(hub, phone, ask, private=True)                                          # matched by itself


@pytest.mark.asyncio
@pytest.mark.parametrize("topic", ["health", "money"])
@pytest.mark.parametrize("indexed", [True, False])
async def test_a_money_or_health_fact_waits_to_be_asked_for(tmp_path, monkeypatch, topic, indexed):
    from sterling.brain import TOPICS
    assert topic in TOPICS
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    hub.mem.add_fact(f"Keeps the {WORD} in the blue tin.", topic)
    if indexed:
        index(hub, monkeypatch)
    ask, look = "what is in the blue tin", {"query": "blue tin"}
    for c in (voice, wall, phone):
        heard = await say(hub, c, ask, ("recall", look))
        assert WORD not in heard and "There's more" in heard
        assert WORD not in await say(hub, c, "what is in the garden", ("recall", {"query": "garden shed", "quiet": True}))
        assert WORD in await say(hub, c, ask, ("recall", {**look, "quiet": True}))
    assert WORD in await say(hub, phone, ask, private=True)       # with or without the index


@pytest.mark.asyncio
async def test_old_chats_and_notes_plainly_about_money_wait_to_be_asked_for_too(tmp_path, monkeypatch):
    """Nobody filed these under anything, so it goes by the words."""
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "kite.md").write_text(f"---\ntitle: Kite\n---\nThe kite is {WORD}. Savings so far cover the string.\n")
    hub = make(tmp_path)
    phone, voice = await join(hub, "phone", "voice")
    await say(hub, phone, f"the kite will cost £40 from {WORD}", chat=hub.mem.add_chat())
    index(hub, monkeypatch, tmp_path / "notes")
    assert WORD not in await say(hub, voice, "tell me about the kite", ("recall", {"query": "kite cost"}))
    found = await say(hub, voice, "tell me about the kite", ("recall", {"query": "kite cost", "quiet": True}))
    assert "Savings so far" in found and f"from {WORD}" in found


@pytest.mark.asyncio
async def test_a_journal_entry_plainly_about_health_waits_too(tmp_path, monkeypatch):
    hub = make(tmp_path)
    phone, voice = await join(hub, "phone", "voice")
    hub.mem.add_journal("Tuesday", f"The kite needs a {WORD}. Blood test after lunch.", "")
    hub.mem.add_journal("Wednesday", "The kite flew.", "")
    index(hub, monkeypatch)
    heard = await say(hub, voice, "tell me about the kite", ("recall", {"query": "kite"}))
    assert WORD not in heard and "The kite flew." in heard and "There's more" in heard
    assert WORD in await say(hub, voice, "tell me about the kite", ("recall", {"query": "kite", "quiet": True}))
    assert WORD in await say(hub, voice, "what did i write on tuesday", ("journal", {"query": "kite"}))      # he asked for the journal itself


def test_changing_what_is_quiet_costs_no_new_vectors(tmp_path):
    (tmp_path / "money.md").write_text("The jar is on the shelf.\n")
    (tmp_path / "garden.md").write_text("The shed is by the hedge.\n")
    mem = Memory(":memory:")
    r = Recall(mem, WordEmbedder(), tmp_path)
    r.sync()
    WordEmbedder.calls = 0
    r.quiet = ("money",)
    r.sync()
    assert WordEmbedder.calls == 0
    assert [h.text for h in r.search("where is the jar", min_score=0.1, include_quiet=False)] == []
    assert len(r.search("where is the jar", min_score=0.1)) == 1
    assert len(r.search("where is the shed", min_score=0.1, include_quiet=False)) == 1


def test_an_index_from_before_the_marks_is_shut_until_it_has_been_checked(tmp_path):
    mem = Memory(":memory:")
    mem.log("phone", "user", "the shed key is on the hook", private=True)
    r = Recall(mem, WordEmbedder(), None)
    r.sync()
    with mem.lock:                                # the table as it was
        mem.db.executescript("create table old as select key,kind,ref,title,text,hash,vec,updated from recall; drop table recall;"
                             "alter table old rename to recall; create unique index k on recall(key);")
    r = Recall(mem, WordEmbedder(), None)
    r._load()                                     # nothing has looked at the marks yet
    assert r.search("shed key", min_score=0.1, include_private=False) == []
    WordEmbedder.calls = 0
    r.sync()
    assert WordEmbedder.calls == 0                # same words, same vectors
    assert r.search("shed key", min_score=0.1, include_private=False) == [] and r.search("shed key", min_score=0.1)


# ---------- approvals and what comes of them ----------
@pytest.mark.asyncio
async def test_a_private_approval_is_on_his_phone_only(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await say(hub, phone, "propose that", ("request_change", {"title": f"A {WORD} button", "details": f"Add a {WORD} button."}), private=True)
    aid = phone.ws.of("state")[-1]["approvals"][0]["id"]
    assert WORD in json.dumps(phone.ws.of("state")[-1]["approvals"])
    assert wall.ws.of("state")[-1]["approvals"] == [] and WORD not in sent(wall, voice)
    await hub.approve(wall, aid, True)                      # it isn't on the wall, so it can't be tapped there
    assert hub.upgrades.jobs() == [] and len(hub.mem.approvals()) == 1
    routes = len(wall.ws.of("route"))
    await hub.approve(phone, aid, True)
    assert hub.upgrades.jobs()[0]["title"] == f"A {WORD} button"
    assert WORD in phone.ws.of("msg")[-1]["text"] and hub.mem.recent(1)[0]["private"]
    assert WORD not in sent(wall, voice) and len(wall.ws.of("route")) == routes


@pytest.mark.asyncio
@pytest.mark.parametrize("ask, kind", [(("set_heating", {"temperature": 29}), "heating"), (("system_setting", {"setting": "HEATING_MAX", "value": "24"}), "setting")])
async def test_every_kind_of_approval_carries_the_mark(tmp_path, ask, kind):
    hub = make(tmp_path)
    phone, wall = await join(hub, "phone", "wall")
    await say(hub, phone, "go on then", ask, private=True)
    assert len(phone.ws.of("state")[-1]["approvals"]) == 1 and wall.ws.of("state")[-1]["approvals"] == []
    await say(hub, phone, "go on then", ask)
    assert len(wall.ws.of("state")[-1]["approvals"]) == 1


@pytest.mark.asyncio
async def test_an_email_asked_for_privately_waits_on_his_phone(tmp_path):
    hub = make(tmp_path)
    hub.actions.gmail = Mailbox()
    phone, wall, voice = await join(hub)
    await say(hub, phone, "write to rowan", ("email_send", {"to": "rowan@example.com", "subject": WORD, "body": f"The {WORD}."}), private=True)
    assert WORD in json.dumps(phone.ws.of("state")[-1]["approvals"]) and WORD not in sent(wall, voice)
    assert "his phone's Inbox, and not on the wall" in json.dumps(hub.brain.client.calls[-1]["messages"][-1], default=str)


@pytest.mark.asyncio
async def test_an_upgrade_asked_for_privately_is_heard_about_on_his_phone(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await say(hub, phone, "propose that", ("request_change", {"title": f"A {WORD} button", "details": f"Add a {WORD} button."}), private=True)
    await hub.approve(phone, hub.mem.approvals()[0]["id"], True)
    assert WORD in json.dumps(phone.ws.of("state")[-1]["upgrades"]) and WORD not in json.dumps(wall.ws.of("state")[-1]["upgrades"])
    j = hub.upgrades.jobs()[0]
    j.update(status="done", summary=f"The {WORD} button works."); up.write_json(hub.upgrades.dir / f"{j['id']}.json", j)
    await hub.tick(); await settle(hub)
    assert len(phone.ws.of("upgrade")) == 1 and not wall.ws.of("upgrade") and WORD not in sent(wall, voice)
    for c in (voice, wall, phone):
        assert WORD not in await say(hub, c, "how are the upgrades going", ("upgrade_status", {}))
    assert WORD in await say(hub, phone, "how are the upgrades going", ("upgrade_status", {}), private=True)
    assert WORD not in hub.ideas.facts()


@pytest.mark.asyncio
async def test_a_private_chat_doesnt_rub_off_on_the_next_thing_he_taps(tmp_path):
    """The Inbox isn't a private chat: an idea he asks for there is an ordinary approval, whatever he typed before it."""
    hub = make(tmp_path)
    hub.actions.self_upgrades("tap")
    phone, wall = await join(hub, "phone", "wall")
    hub.mem.replace_ideas([{"title": "Rain on the wall", "why": "So he sees it.", "details": "Show the rain on the wall."}])
    await say(hub, phone, f"about the {WORD}", private=True)
    await hub.handle(phone, {"t": "idea", "id": 1, "action": "propose"})
    assert [a["title"] for a in wall.ws.of("state")[-1]["approvals"]] == ["Upgrade: Rain on the wall"]


@pytest.mark.asyncio
async def test_something_unfinished_from_a_private_chat_stays_there(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await say(hub, phone, "never mind then", ("pending_request", {"action": "save", "text": f"Order the {WORD}: the site was down"}), private=True)
    assert WORD in json.dumps(phone.ws.of("state")[-1]["pending"]) and WORD not in sent(wall, voice)
    for c in (voice, wall, phone):
        heard = await say(hub, c, "what's outstanding", ("pending_request", {"action": "list"}), ("pending_request", {"action": "clear", "which": "1"}))
        assert WORD not in heard
    assert len(hub.mem.pending()) == 1
    assert WORD in await say(hub, phone, "what's outstanding", private=True)


@pytest.mark.asyncio
async def test_what_failed_in_a_private_chat_is_noted_by_the_tool_alone(tmp_path):
    hub = make(tmp_path)
    phone, = await join(hub, "phone")
    await say(hub, phone, f"cancel the {WORD}", ("cancel_reminder", {"reminder": WORD}), private=True)
    fault, = hub.mem.failures()
    assert WORD not in json.dumps(fault) and "cancel_reminder" in fault["what"]
    await say(hub, phone, "cancel the bins", ("cancel_reminder", {"reminder": "bins"}))
    assert "bins" in hub.mem.failures()[0]["what"] and hub.mem.failures()[0]["request"] == "cancel the bins"


@pytest.mark.asyncio
async def test_music_that_fails_after_a_private_request_is_not_named_in_the_record(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    hub.home.stalled.add(hub.home.room.of("media")[0].id)
    hub.actions._sleep = lambda s: asyncio.sleep(0)
    await say(hub, phone, "put that on", ("play_music", {"query": WORD, "media_type": "album"}), private=True)
    await hub._music_late(f"{WORD} was accepted, but it isn't playing.", ("phone", True, False))
    assert hub.mem.failures() and WORD not in json.dumps(hub.mem.failures())


# ---------- the calendar ----------
@pytest.mark.asyncio
async def test_a_calendar_entry_from_a_private_chat_stays_off_the_wall(tmp_path):
    hub = make(tmp_path, proactive=True)
    hub.mem.set("briefing_date", MORNING.date().isoformat())
    phone, wall, voice = await join(hub)
    soon = dt.datetime.now() + dt.timedelta(minutes=10)
    hub.home.demo_events = [{"summary": "Gym", "start": (soon + dt.timedelta(hours=2)).astimezone().isoformat(), "end": "", "all_day": False}]
    await say(hub, phone, "put that in", ("calendar_add", {"title": f"The {WORD}", "start": soon.strftime("%Y-%m-%dT%H:%M")}), private=True)
    await hub.refresh_feeds(); await settle(hub)
    assert [e["summary"] for e in wall.ws.of("state")[-1]["agenda"]] == ["Gym"]
    hub.home.room.next_event, hub.home.room.next_event_when = f"The {WORD}", soon.astimezone().isoformat()
    await hub.push_state()
    assert WORD in json.dumps(phone.ws.of("state")[-1]["room"]) and WORD not in sent(wall, voice)
    day = {"start": soon.strftime("%Y-%m-%d"), "days": 2}
    for c in (voice, wall, phone):
        heard = await say(hub, c, "what's on", ("calendar", day), ("calendar_find", day))
        assert WORD not in heard and "Gym" in heard and "1 private" in heard and "a private one, left out" in heard
        assert WORD not in await say(hub, c, "is there anything like that", ("calendar_find", {**day, "query": WORD[:6]}))
    assert WORD in await say(hub, phone, "what's on", ("calendar", day), private=True)
    # the nudge before it starts goes to his phone, and nowhere else
    hub.brain.client.script = [js(say=f"The {WORD} is in ten minutes.")]
    await hub.proactive.tick()
    assert WORD in phone.ws.of("proactive")[-1]["text"] and any(WORD in n for n in hub.home.notifications)
    assert WORD not in sent(wall, voice)


@pytest.mark.asyncio
async def test_an_entry_plainly_about_health_only_says_he_is_busy(tmp_path):
    """Nobody marks these, so it goes by the title. The room can still see that the time is taken."""
    hub = make(tmp_path, proactive=True)
    hub.mem.set("briefing_date", MORNING.date().isoformat())
    phone, wall, voice = await join(hub)
    soon = (dt.datetime.now() + dt.timedelta(minutes=10)).astimezone()
    title = f"Hospital appointment, {WORD}"
    hub.home.demo_events = [{"summary": title, "start": soon.isoformat(), "end": "", "all_day": False},
                            {"summary": "Gym", "start": (soon + dt.timedelta(hours=2)).isoformat(), "end": "", "all_day": False}]
    hub.home.room.next_event, hub.home.room.next_event_when = title, soon.isoformat()
    await hub.refresh_feeds(); await hub.push_state()
    assert [e["summary"] for e in wall.ws.of("state")[-1]["agenda"]] == ["", "Gym"]      # the wall writes "Busy" for one with no title
    assert [e["summary"] for e in phone.ws.of("state")[-1]["agenda"]] == [title, "Gym"]
    day = {"start": soon.strftime("%Y-%m-%d"), "days": 2}
    for c in (voice, wall, phone):
        heard = await say(hub, c, "what's on", ("calendar", day), ("calendar_find", day))
        assert WORD not in heard and "Gym" in heard and "Next calendar event: (kept to his phone)" in heard and heard.count(": (kept to his phone)") >= 3
        assert WORD in await say(hub, c, "when is the hospital", ("calendar_find", {**day, "query": "hospital"}))
        assert WORD in await say(hub, c, "anything about my health", ("calendar_find", {**day, "quiet": True}))
    hub.brain.client.script = [js(say=f"The {WORD} is in ten minutes.")]
    await hub.proactive.tick()
    assert WORD in phone.ws.of("proactive")[-1]["text"] and any(WORD in n for n in hub.home.notifications)
    assert WORD not in sent(wall, voice)


@pytest.mark.asyncio
async def test_the_wall_doesnt_claim_an_empty_diary_when_only_private_entries_are_left(tmp_path):
    hub = make(tmp_path)
    phone, wall = await join(hub, "phone", "wall")
    soon = dt.datetime.now() + dt.timedelta(hours=2)
    hub.home.demo_events = []
    await hub.refresh_feeds()
    assert wall.ws.of("state")[-1]["calendar_on"] is True             # really empty: it may say so
    await say(hub, phone, "put that in", ("calendar_add", {"title": f"The {WORD}", "start": soon.strftime("%Y-%m-%dT%H:%M")}), private=True)
    await hub.refresh_feeds(); await settle(hub)
    st = wall.ws.of("state")[-1]
    assert st["agenda"] == [] and st["calendar_on"] is False          # the panel goes, rather than say "nothing"
    assert phone.ws.of("state")[-1]["calendar_on"] is True


# ---------- what the room is told ----------
@pytest.mark.asyncio
async def test_the_wall_shows_who_wrote_and_his_phone_what_about(tmp_path):
    hub = make(tmp_path)
    hub.actions.gmail = Mailbox()
    phone, wall, voice = await join(hub)
    await hub.refresh_feeds()
    assert wall.ws.of("state")[-1]["mail"]["items"][0]["from"] == "Rowan" and WORD not in sent(wall, voice)
    assert phone.ws.of("state")[-1]["mail"]["items"][0]["subject"] == f"Your {WORD} results"


@pytest.mark.asyncio
async def test_a_briefing_is_fit_for_company(tmp_path):
    """It's read out in his room: no private or quiet facts, no private reminders, and an email is who it's from."""
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    noon = MORNING.replace(hour=12)
    hub.home.demo_events = [{"summary": "Gym", "start": noon.astimezone().isoformat(), "end": "", "all_day": False}]
    await say(hub, phone, "keep this to yourself", ("remember", {"kind": "fact", "text": f"Private {WORD} fact.", "topic": "people"}),
              ("add_reminder", {"text": f"Private {WORD} reminder"}), ("add_reminder", {"text": f"Private {WORD} at noon", "when": "in 1 minute"}),
              ("calendar_add", {"title": f"Private {WORD} event", "start": noon.strftime("%Y-%m-%dT%H:%M")}), private=True)
    hub.mem.add_fact(f"Health {WORD} fact.", "health")
    hub.mem.add_fact(f"Money {WORD} fact.", "money")
    hub.mem.add_fact("Likes brisk walks.", "preferences")
    hub.mem.add_reminder("The bins", None)
    hub.actions.gmail = Mailbox()
    hub.brain.client.script = [js(briefing="Good morning.", later=[])]
    await hub.proactive._brief("opened the phone app"); await settle(hub)
    asked = json.dumps(hub.brain.client.calls[-1], default=str)
    assert WORD not in asked
    assert "Likes brisk walks." in asked and "The bins" in asked and "Rowan" in asked and "Gym" in asked
    assert "1 private" in asked        # so it doesn't call the diary empty when it isn't


@pytest.mark.asyncio
async def test_alerts_still_reach_everyone(tmp_path):
    hub = make(tmp_path)
    clients = await join(hub)
    hub.home.room.of("heating")[0].current = 12.0
    await hub.tick(); await settle(hub)
    assert all(len(c.ws.of("alert")) == 1 for c in clients)


@pytest.mark.asyncio
async def test_the_sweep(tmp_path, monkeypatch):
    """One made-up word goes into everything a private chat can leave behind. Then the day goes on around it, and the
    word may turn up nowhere in the room: not on the wall, not said aloud, and not in anything Claude is sent for either."""
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    index(hub, monkeypatch)
    soon = dt.datetime.now() + dt.timedelta(minutes=10)
    hub.home.demo_events = []
    await say(hub, phone, f"something about the {WORD} and my tuesday appointment",
              ("remember", {"kind": "fact", "text": f"The tuesday appointment is a {WORD}.", "topic": "about"}),
              ("add_reminder", {"text": f"Tuesday {WORD}", "when": "in 2 minutes"}),
              ("add_reminder", {"text": f"Undated {WORD}"}),
              ("request_change", {"title": f"Tuesday {WORD} tile", "details": f"A tile for the {WORD}."}),
              ("request_change", {"title": f"Second {WORD} tile", "details": f"Another for the {WORD}."}),
              ("pending_request", {"action": "save", "text": f"The {WORD} booking failed"}),
              ("calendar_add", {"title": f"Tuesday {WORD}", "start": soon.strftime("%Y-%m-%dT%H:%M")}),
              ("cancel_reminder", {"reminder": f"no such {WORD}"}),
              ("plan", {"name": f"Before the {WORD}", "at": soon.strftime("%Y-%m-%dT%H:%M"), "task": f"Tell him to leave for the {WORD}."}),
              private=True, reply=f"All the {WORD} business is done.")
    hub.actions.gmail = Mailbox()          # now with an email about it as well
    await hub.approve(phone, hub.mem.approvals()[0]["id"], True)
    j = hub.upgrades.jobs()[0]
    j.update(status="done", summary=f"The {WORD} tile is up."); up.write_json(hub.upgrades.dir / f"{j['id']}.json", j)
    hub.mem._q("update reminders set due=? where due is not null", (time.time() - 1,))
    hub.recall.sync()
    await hub.tick(); await settle(hub)
    await hub.refresh_feeds()

    n = len(hub.brain.client.calls)
    hub.brain.client.script = [js(briefing="Good morning.", later=[])]
    await hub.proactive._brief("opened the phone app"); await settle(hub)
    nosy = [("recall", {"query": "tuesday appointment"}), ("list_reminders", {}), ("pending_request", {"action": "list"}),
            ("calendar", {"days": 7}), ("list_plans", {}), ("upgrade_status", {})]
    for c in (voice, wall, phone):
        await say(hub, c, "what's happening with my tuesday appointment", *nosy)
        await say(hub, c, "and what were we talking about")
    assert WORD not in json.dumps(hub.brain.client.calls[n:], default=str)
    assert WORD not in hub.ideas.facts()
    for c in (wall, voice):
        for m in c.ws.sent:
            assert WORD not in json.dumps(m, default=str), m["t"]
    # and all of it is still there for him
    mine = await say(hub, phone, "what's happening with my tuesday appointment", *nosy[:5], private=True)
    for kept in (f"Before the {WORD}", f"The tuesday appointment is a {WORD}", f"Undated {WORD}", f"The {WORD} booking failed", f"Tuesday {WORD}"):
        assert kept in mine


# ---------- private mode: the switch on his phone, for when someone else is there ----------
class Letters(Mailbox):
    async def search(self, query, limit=10):
        return [{**m, "from": f"{WORD} Ltd <x@example.com>"} for m in await super().search(query, limit)]

    async def events(self, *a, **kw):
        return self.diary


@pytest.mark.asyncio
async def test_private_mode_leaves_nothing_about_him_on_the_wall(tmp_path):
    """The sweep again, but this time the word goes into ordinary things, which the wall may normally show. It does, until
    he flicks the switch: from then on it's nowhere in anything the wall is sent. Asked out loud, Sterling still answers."""
    hub = make(tmp_path)
    hub.actions.self_upgrades("tap")
    phone, wall, voice = await join(hub)
    hub.actions.gmail = Letters()
    soon = (dt.datetime.now() + dt.timedelta(minutes=10)).astimezone()
    hub.home.demo_events = hub.actions.gmail.diary = [{"id": "e1", "summary": f"Lunch with {WORD}", "start": soon.isoformat(), "end": "", "all_day": False}]
    room = hub.home.room
    room.next_event, room.next_event_when, room.next_alarm, room.presence = f"Lunch with {WORD}", soon.isoformat(), soon.isoformat(), "home"
    room.phone = {"battery": 50, "charging": False, "focus": WORD, "sleep": False}
    await say(hub, phone, f"a few things about {WORD}", ("add_reminder", {"text": f"Ring {WORD}", "when": "in 2 minutes"}),
              ("request_change", {"title": f"A {WORD} button", "details": f"Add a {WORD} button."}),
              ("request_change", {"title": f"Another {WORD} button", "details": f"Add another {WORD} button.", "anyway": True}),
              ("pending_request", {"action": "save", "text": f"Book {WORD}: the site was down"}))
    await hub.approve(phone, hub.mem.approvals()[0]["id"], True)
    hub.mem.add_missed(f"put {WORD} on")
    cid = hub.mem.add_chat(); hub.mem.rename_chat(cid, f"About {WORD}"); hub.mem.log("phone", "user", f"hello {WORD}", chat=cid)
    entry = hub.mem.add_journal("Tuesday", f"Met {WORD}.", "")
    await hub.handle(phone, {"t": "journal", "op": "start"}); await hub.handle(phone, {"t": "journal", "op": "add", "text": f"Then {WORD} came."})
    hub.actions.set_alarm("07:00")
    lamp = room.of("light")[0]
    lamp.on, hub.actions.away_note = False, lambda: {"text": f"Off: he's at {WORD}", "ids": [lamp.id]}
    await hub.refresh_feeds(); await hub.push_state(); await hub.push_chats()
    await hub.handle(wall, {"t": "chat", "op": "open", "id": cid})
    st = wall.ws.of("state")[-1]
    assert WORD in st["room"]["devices"][0]["note"]
    for k in ("room", "agenda", "reminders", "approvals", "missed", "pending", "upgrades", "mail", "journal"):
        assert WORD in json.dumps(st[k]), k                 # it's all there to begin with, or this would prove nothing
    assert WORD in json.dumps(wall.ws.of("chats")[-1]) and WORD in json.dumps(wall.ws.of("history")[-1])

    n, spoken = len(wall.ws.sent), len(voice.ws.sent)
    await hub.handle(phone, {"t": "private", "on": True})
    since = lambda *kinds: [m for m in wall.ws.sent[n:] if not kinds or m["t"] in kinds]
    st = since("state")[-1]
    assert st["private"] is True and st["alarms"] is None and st["room"]["phone"] == {} and st["room"]["presence"] == st["room"]["next_alarm"] == ""
    assert st["room"]["devices"] and st["forecast"] == hub.home.demo_forecast      # the room, its controls and the weather stay
    assert since("history")[-1]["messages"] == [] and since("chats")[-1]["chats"] == []         # and what was open there has gone

    # the day goes on
    hub.mem._q("update reminders set due=?", (time.time() - 1,))
    j = hub.upgrades.jobs()[0]
    j.update(status="done", summary=f"The {WORD} button is up."); up.write_json(hub.upgrades.dir / f"{j['id']}.json", j)
    await hub.tick(); await settle(hub); await hub.refresh_feeds()
    hub.brain.client.script = [js(briefing=f"Good morning. Lunch with {WORD} soon.", later=[])]
    await hub.proactive._brief("opened the phone app"); await settle(hub)
    ask = ("calendar", {"days": 2}), ("list_reminders", {}), ("weather_forecast", {})
    heard = await say(hub, voice, f"what's on, and what about {WORD}", *ask, reply=f"Lunch with {WORD}, sir.")
    await say(hub, wall, f"and tomorrow, with {WORD}", *ask, reply=f"Nothing with {WORD}.")
    before = len(wall.ws.sent)
    await say(hub, phone, f"thanks for the {WORD}", *ask, reply=f"{WORD} it is.")
    assert {m["t"] for m in wall.ws.sent[before:]} <= {"state", "chats"}               # it isn't even told he's asking his phone something
    for m in ({"t": "chat", "op": "open", "id": cid}, {"t": "chat", "op": "rename", "id": cid, "title": "Mine"}, {"t": "journal", "op": "list"},
              {"t": "journal", "op": "open", "id": entry}, {"t": "journal", "op": "discard"}, {"t": "approve", "id": hub.mem.approvals()[0]["id"], "ok": True}):
        await hub.handle(wall, m)
    late = Client(FakeWS(), "wall"); await hub.join(late)                             # the wall's page is opened again
    for m in since() + late.ws.sent:
        assert WORD not in json.dumps(m, default=str), m["t"]
    assert len(hub.mem.approvals()) == 1 and hub.journal.active and f"About {WORD}" in json.dumps(hub.chats_state(phone))
    assert [m["card"]["kind"] for m in since("shown") if m["card"]] == ["weather", "weather"]     # beside an answer: only what isn't about him

    # asked out loud it answers out loud, and what it says unasked goes to his phone
    said = voice.ws.sent[spoken:]
    assert WORD in heard and f"Lunch with {WORD}, sir." in json.dumps(said) and {"t": "speak", "text": f"Nothing with {WORD}."} in said
    assert "Good morning" not in json.dumps(said) and not [m for m in said if m["t"] in ("reminder", "proactive")]
    assert f"Good morning. Lunch with {WORD} soon." in json.dumps(phone.ws.of("proactive")) and any("Good morning" in x for x in hub.home.notifications)
    assert WORD in json.dumps(phone.ws.of("state")[-1]["agenda"]) and phone.ws.of("reminder") and phone.ws.of("upgrade")

    # and when they've gone, it all comes back
    await hub.handle(phone, {"t": "private", "on": False})
    st = wall.ws.of("state")[-1]
    assert st["private"] is False and all(WORD in json.dumps(st[k]) for k in ("agenda", "approvals", "missed", "pending", "mail", "journal")) and st["alarms"]
    assert WORD in json.dumps(wall.ws.of("chats")[-1])


@pytest.mark.asyncio
async def test_only_his_phone_switches_private_mode_and_it_lasts(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    for c in (wall, voice):
        await hub.handle(c, {"t": "private", "on": True})
    assert not hub.private_on
    await hub.handle(phone, {"t": "private", "on": True})
    for c in (wall, voice):
        await hub.handle(c, {"t": "private", "on": False})
    assert hub.private_on and Hub(hub.s, FakeHome(hub.s), hub.mem).private_on          # Sterling restarting mustn't turn it off
    assert "Private mode is on" in json.dumps([m async for m in refused(hub, wall)])


async def refused(hub, c):
    await hub.handle(c, {"t": "chat", "op": "new"})
    for m in c.ws.of("toast"):
        yield m


@pytest.mark.asyncio
async def test_in_private_mode_an_alarm_can_still_be_stopped_at_the_wall(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await hub.handle(phone, {"t": "private", "on": True})
    hub.actions.set_alarm("07:00")
    hub.actions._sleep = lambda s: asyncio.sleep(0)
    await hub.check_alarms(dt.datetime.fromisoformat(hub.actions.alarm_list()[0]["next"]))
    await hub.push_state()
    assert wall.ws.of("reminder")[-1]["ring"] is True and wall.ws.of("state")[-1]["ringing"] is True
    await hub.handle(wall, {"t": "alarm", "op": "stop"})
    assert wall.ws.of("state")[-1]["ringing"] is False


@pytest.mark.asyncio
async def test_with_no_voice_service_the_wall_can_say_it_without_showing_it(tmp_path):
    hub = make(tmp_path)
    phone, wall = await join(hub, "phone", "wall")
    await hub.handle(phone, {"t": "private", "on": True})
    await say(hub, wall, f"what about the {WORD}", reply=f"The {WORD} is fine.")
    q, a = wall.ws.of("msg")[-2:]
    assert q["text"] == "" and q["unseen"] and a["unseen"] and a["speak"] and a["text"] == f"The {WORD} is fine."   # the browser says it aloud
    assert not wall.ws.of("delta")
    await hub.handle(wall, {"t": "device", "id": "light.gone", "action": "toggle"})
    assert "isn't connected" in wall.ws.of("msg")[-1]["text"]                          # why a button didn't work isn't about him


# ---------- what was there before the marks ----------
def test_first_start_marks_what_is_already_there(tmp_path, caplog):
    db = tmp_path / "s.db"
    mem = Memory(db)
    hour_ago, long_ago = time.time() - 3600, time.time() - 9 * 3600
    m = mem.log("phone", "user", WORD, private=True)
    mem._q("update messages set ts=? where id=?", (hour_ago, m))
    for label, t in ((f"{WORD} fact", hour_ago + 600), ("ordinary fact", long_ago)):
        mem._q("update facts set created=?, updated=? where id=?", (t, t, mem.add_fact(label, "home")))
    fid = mem.add_fact("Is saving £10 a week for a kite.", "plans")
    mem._q("update facts set topic='plans', created=?, updated=? where id=?", (long_ago, long_ago, fid))
    for label, t in ((f"{WORD} reminder", hour_ago + 60), ("ordinary reminder", hour_ago + 600)):
        mem._q("update reminders set ts=? where id=?", (t, mem.add_reminder(label, None)))
    mem.set("history_from", m); mem.set("summary", f"They spoke of the {WORD}.")
    mem.set("audience_marked", "")
    mem.db.close()

    with caplog.at_level("INFO"):
        mem = Memory(db)
    assert {f["text"]: bool(f["private"]) for f in mem.facts()} == {f"{WORD} fact": True, "ordinary fact": False, "Is saving £10 a week for a kite.": False}
    assert {r["text"]: bool(r["private"]) for r in mem.reminders()} == {f"{WORD} reminder": True, "ordinary reminder": False}
    assert [f["topic"] for f in mem.facts() if "kite" in f["text"]] == ["money"]
    assert mem.get("summary") == "" and len(mem.recent(5)) == 1            # the chat itself is untouched
    assert WORD not in caplog.text and "kite" not in caplog.text and "facts 1, reminders 1" in caplog.text
    # once only: what he opens up later stays open
    mem.update_item("facts", 1, f"{WORD} fact", private=False)
    mem.set("summary", "A new one.")
    mem.db.close()
    mem = Memory(db)
    assert not mem.facts(include_private=False)[0]["private"] and mem.get("summary") == "A new one."


def test_a_summary_with_nothing_private_in_it_is_kept(tmp_path):
    db = tmp_path / "s.db"
    mem = Memory(db)
    m = mem.log("phone", "user", "about the garden")
    mem.log("phone", "user", WORD, private=True)          # after the summary ends, so it isn't in it
    mem.set("history_from", m); mem.set("summary", "They spoke of the garden."); mem.set("audience_marked", "")
    mem.db.close()
    assert Memory(db).get("summary") == "They spoke of the garden."


def test_a_database_from_before_the_marks_opens(tmp_path):
    import sqlite3
    db = tmp_path / "s.db"
    con = sqlite3.connect(db)
    con.executescript("""
        create table facts(id integer primary key, text text, topic text default '', created real, updated real, source text default '');
        create table reminders(id integer primary key, ts real, text text, due real, notified integer default 0, done integer default 0);
        create table approvals(id integer primary key, ts real, title text, detail text, action text, status text default 'waiting');
        create table pending(id integer primary key, ts real, text text, done integer default 0);
        insert into facts(text, topic, created, updated) values('Has a cat.', 'home', 1, 1);
        insert into reminders(ts, text) values(1, 'The bins');
        insert into approvals(ts, title, detail, action) values(1, 'A tile', 'A tile.', '{}');
        insert into pending(ts, text) values(1, 'The song');""")
    con.commit(); con.close()
    mem = Memory(db)
    for rows in (mem.facts(include_private=False), mem.reminders(include_private=False), mem.approvals(include_private=False),
                 mem.pending(include_private=False)):
        assert len(rows) == 1 and not rows[0]["private"]


# ---------- the rules themselves ----------
def test_anything_that_isnt_his_own_device_counts_as_the_room():
    from sterling.audience import in_room, shows_in_room
    assert not in_room("phone")
    for kind in ("wall", "voice", "", "tablet", None):
        assert in_room(kind) and shows_in_room(kind, True)
    assert shows_in_room("phone", False) and not shows_in_room("phone", True)


@pytest.mark.parametrize("kind, private, offered_to, asked_for", [
    ("phone", True, (True, True), (True, True)),           # a private chat: everything
    ("phone", False, (False, False), (False, True)),       # any other is copied to the wall, so it counts as the room
    ("wall", False, (False, False), (False, True)),
    ("voice", False, (False, False), (False, True)),
    ("", False, (False, False), (False, True)),            # nobody in particular: the room
])
def test_what_an_answer_is_given_and_what_it_may_look_up(kind, private, offered_to, asked_for):
    from sterling.audience import ALOUD, asked, offered, screen
    view = lambda p, q: {"include_private": p, "include_quiet": q}
    assert offered(kind, private) == view(*offered_to) and asked(kind, private) == view(*asked_for)
    assert screen(kind) == view(kind == "phone", kind == "phone") and ALOUD == view(False, False)


@pytest.mark.parametrize("topic, words", [
    ("health", ["Doctor's appointment", "GP", "see my GP", "hospital appointment at 3", "Blood test", "pick up the prescription", "started therapy"]),
    ("money", ["Pay Rowan £20", "it cost $5", "payday", "put it in the ISA", "a lifetime isa", "the credit card bill", "my savings"]),
    ("", ["Dentist", "MotoGP on Sunday", "Isa's birthday", "Bank holiday", "Work", "the doctor who film", "20 minutes", "", None]),
])
def test_words_that_are_plainly_about_money_or_health(topic, words):
    from sterling.audience import quiet_topic
    assert {w: quiet_topic(w) for w in words} == dict.fromkeys(words, topic)


def test_a_note_is_quiet_by_any_word_in_its_path():
    from sterling.audience import quiet_note
    words = ("finance", "people")
    assert quiet_note("40-resources/finance/jar.md", words) and quiet_note("areas/My-FINANCE-plan.md", words)
    assert quiet_note("30-people/rowan.md", words) and not quiet_note("areas/garden.md", words)
    assert not quiet_note("areas/garden.md", ()) and not quiet_note("areas/garden.md", ("", " "))


def test_the_list_of_quiet_words_is_a_setting(monkeypatch):
    from sterling.config import load_settings
    monkeypatch.delenv("VAULT_QUIET", raising=False)
    assert load_settings().vault_quiet == ()
    monkeypatch.setenv("VAULT_QUIET", " Finance, people ,,")
    assert load_settings().vault_quiet == ("finance", "people")
