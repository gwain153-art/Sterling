"""The Chats tab: separate conversations, like the Claude app, that all share Sterling's long-term memory.
Spoken "Hey Sterling" conversations carry on in the default chat (0), which holds everything from before chats."""
import re
import sqlite3
from types import SimpleNamespace as NS

import pytest
from fastapi.testclient import TestClient

from sterling.actions import Actions
from sterling.brain import Brain
from sterling.home import FakeHome
from sterling.hub import Client, Hub
from sterling.main import create_app
from sterling.memory import DEFAULT_CHAT, Memory
from sterling.memorypass import MemoryPass
from helpers import FakeClaude, FakeWS, resp, settings, text, tool


def test_memory_keeps_each_chat_apart():
    mem = Memory(":memory:")
    mem.log("voice", "user", "lights off")
    cid = mem.add_chat()
    assert [c["title"] for c in mem.chats()] == ["Hey Sterling", "New chat"]
    mem.log("phone", "user", "Help me plan a weekend in Lisbon with my sister in March please", chat=cid)
    mem.log("sterling", "sterling", "Gladly.", chat=cid)
    assert [m["text"] for m in mem.recent(10, chat=DEFAULT_CHAT)] == ["lights off"]
    assert [m["text"] for m in mem.recent(10, chat=cid)][-1] == "Gladly."
    title = mem.chats()[1]["title"]   # named after his first message
    assert title.startswith("Help me plan a weekend") and title.endswith("…") and len(title) <= 49
    assert mem.rename_chat(cid, "  Lisbon  ") and mem.chats()[1]["title"] == "Lisbon"
    mem.log("phone", "user", "another thing", chat=cid)
    assert mem.chats()[1]["title"] == "Lisbon"   # a new message doesn't undo the rename
    assert not mem.rename_chat(DEFAULT_CHAT, "x") and not mem.delete_chat(DEFAULT_CHAT)
    assert mem.delete_chat(cid) and not mem.has_chat(cid) and mem.recent(10, chat=cid) == []
    assert [m["text"] for m in mem.recent(10)] == ["lights off"]


def test_most_recent_chat_first_and_private_ones_kept_off_the_wall():
    mem = Memory(":memory:")
    a, b = mem.add_chat(), mem.add_chat()
    mem.log("phone", "user", "secret plans", private=True, chat=b)
    mem.log("phone", "user", "used last", chat=a)
    mem._q("update chats set updated=? where id=?", (1.0, b))
    assert [c["id"] for c in mem.chats()] == [DEFAULT_CHAT, a, b]
    assert [c["id"] for c in mem.chats(include_private=False)] == [DEFAULT_CHAT, a]


def test_old_messages_move_into_the_default_chat(tmp_path):
    db = tmp_path / "sterling.db"
    con = sqlite3.connect(db)
    con.execute("create table messages(id integer primary key, ts real, device text, role text, text text, private integer default 0)")
    con.execute("insert into messages(ts,device,role,text) values(1,'phone','user','from before chats')")
    con.commit(); con.close()
    assert [m["text"] for m in Memory(db).recent(5, chat=DEFAULT_CHAT)] == ["from before chats"]


@pytest.mark.asyncio
async def test_each_chat_has_its_own_history_but_shares_memory():
    s = settings(anthropic_key="x"); mem = Memory(":memory:")
    mem.add_fact("Has a sister called Ana.", "people")
    fake = FakeClaude([
        resp("tool_use", tool("remember", {"kind": "fact", "text": "Is going to Lisbon in March.", "topic": "plans"})),
        resp("end_turn", text("Noted.")),
        resp("end_turn", text("Lisbon, in March.")),
    ])
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=fake)
    mem.log("voice", "user", "tell me a joke about penguins")
    mem.log("sterling", "sterling", "Why don't penguins fly? They're not that kind of bird.")
    cid = mem.add_chat()
    mem.log("phone", "user", "I'm going to Lisbon in March", chat=cid)
    await b.respond("I'm going to Lisbon in March", chat=cid)
    first = fake.calls[0]
    assert "Lisbon" in str(first["messages"]) and "penguins" not in str(first["messages"])   # only this chat
    assert "Has a sister called Ana." in str(first["system"])                                # with the shared memory
    mem.log("sterling", "sterling", "Noted.", chat=cid)
    mem.log("voice", "user", "where am I going in March")
    await b.respond("where am I going in March")
    back = fake.calls[2]
    assert "Is going to Lisbon in March." in str(back["system"])   # learned in one chat, known in another
    assert "I'm going to Lisbon" not in str(back["messages"]) and "penguins" in str(back["messages"])


def test_memory_pass_files_facts_from_every_chat_but_only_summarises_the_default_one():
    mem = Memory(":memory:")
    mp = MemoryPass(mem, NS(available=True), settings())
    cid = mem.add_chat()
    for i in range(40):
        mem.log("phone", "user", f"long message {i} " + "word " * 200, chat=cid)
    assert mp._overflow() == ([], None)        # another chat never moves the default chat's summary
    assert len(mp._since_cursor()) == 40       # but what he says there is still read for facts


def make():
    s = settings()
    return Hub(s, FakeHome(s), Memory(":memory:"))


@pytest.mark.asyncio
async def test_phone_starts_a_chat_and_talks_in_it():
    hub = make()
    hub.brain.client = FakeClaude([resp("end_turn", text("Lisbon is lovely in spring."))])
    hub.think_up_ideas = lambda *x: None
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    assert phone.ws.of("history")[-1]["chat"] == DEFAULT_CHAT
    assert wall.ws.of("chats")[-1]["chats"][0]["title"] == "Hey Sterling"
    await hub.handle(phone, {"t": "chat", "op": "new"})
    new = phone.ws.of("history")[-1]
    cid = new["chat"]
    assert cid != DEFAULT_CHAT and new["messages"] == []
    await hub.handle(phone, {"t": "say", "text": "Is Lisbon nice in April", "chat": cid})
    assert phone.ws.of("msg")[-1]["text"] == "Lisbon is lovely in spring." and phone.ws.of("msg")[-1]["chat"] == cid
    assert [m["text"] for m in hub.mem.recent(5, chat=cid)] == ["Is Lisbon nice in April", "Lisbon is lovely in spring."]
    assert hub.mem.recent(5, chat=DEFAULT_CHAT) == []
    listed = wall.ws.of("chats")[-1]["chats"]
    assert listed[1]["id"] == cid and listed[1]["title"] == "Is Lisbon nice in April" and listed[1]["when"]
    await hub.handle(phone, {"t": "chat", "op": "open", "id": cid})
    assert [m["text"] for m in phone.ws.of("history")[-1]["messages"]] == ["Is Lisbon nice in April", "Lisbon is lovely in spring."]


@pytest.mark.asyncio
async def test_hey_sterling_carries_on_in_the_default_chat():
    hub = make()
    cid = hub.mem.add_chat()
    voice = Client(FakeWS(), "voice"); await hub.join(voice)
    await hub.handle(voice, {"t": "say", "text": "lights off", "chat": cid})
    assert [m["text"] for m in hub.mem.recent(5, chat=DEFAULT_CHAT)] == ["lights off", "Demo lamp off."]
    assert hub.mem.recent(5, chat=cid) == []


@pytest.mark.asyncio
async def test_rename_delete_and_a_deleted_chat_takes_no_messages():
    hub = make()
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    cid = hub.mem.add_chat()
    await hub.handle(phone, {"t": "chat", "op": "rename", "id": cid, "title": "Holiday"})
    assert phone.ws.of("chats")[-1]["chats"][1]["title"] == "Holiday"
    await hub.handle(phone, {"t": "chat", "op": "delete", "id": DEFAULT_CHAT})
    assert hub.mem.has_chat(DEFAULT_CHAT) and "can't be deleted" in phone.ws.of("toast")[-1]["text"]
    await hub.handle(phone, {"t": "chat", "op": "delete", "id": cid})
    assert [c["id"] for c in phone.ws.of("chats")[-1]["chats"]] == [DEFAULT_CHAT]
    assert "stays in my memory" in phone.ws.of("toast")[-1]["text"]
    await hub.handle(phone, {"t": "say", "text": "lights off", "chat": cid})
    assert "deleted" in phone.ws.of("toast")[-1]["text"] and hub.mem.recent(5) == []


@pytest.mark.asyncio
async def test_the_wall_never_sees_private_phone_chats():
    hub = make()
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    cid = hub.mem.add_chat(private=True)
    hub.mem.log("phone", "user", "secret", private=True, chat=cid)
    await hub.handle(wall, {"t": "chat", "op": "open", "id": cid})
    assert wall.ws.of("history")[-1] == {"t": "history", "chat": DEFAULT_CHAT, "messages": []}
    await hub.handle(wall, {"t": "chat", "op": "delete", "id": cid})
    assert hub.mem.has_chat(cid)
    await hub.push_chats()
    assert [c["id"] for c in wall.ws.of("chats")[-1]["chats"]] == [DEFAULT_CHAT]


def test_chats_tab_on_phone_and_wall_in_the_same_colours_as_the_rest():
    c = TestClient(create_app(settings(pin="", look="classic"), memory=Memory(":memory:"), background=False))
    phone, wall = c.get("/phone").text, c.get("/wall").text
    assert 'id="chatsBtn"' in phone and 'id="newChat"' in phone and 'id="chatList"' in phone and 'id="ctitle"' in phone
    assert 'id="chatsB"' in wall and 'id="cNew"' in wall and 'id="cList"' in wall and 'id="cIn"' in wall
    for js in (c.get("/s/classic/phone/phone.js").text, c.get("/s/classic/wall/wall.js").text):
        assert 'op: "new"' in js and 'op: "open"' in js and 'op: "rename"' in js and "chat: shown" in js
        ask = next(line for line in js.splitlines() if 'act === "delete"' in line)
        assert 'op: "delete"' not in ask and "asks first" in ask                  # Delete only asks...
        sure = next(line for line in js.splitlines() if 'act === "really"' in line)
        assert 'link.send({t: "chat", op: "delete", id})' in sure                  # ...the second tap deletes
    pcss, wcss = c.get("/s/classic/phone/phone.css").text, c.get("/s/classic/wall/wall.css").text
    for part in (pcss[pcss.index("/* chats"):], wcss[wcss.index("/* chats"):wcss.index("/* upgrades Sterling")]):
        part = re.sub(r"/\*.*?\*/", "", part, flags=re.S)
        assert "--ice" in part and "#fff" not in part and "#000;" not in part and "--red" not in part   # red stays for alerts
