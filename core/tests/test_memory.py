"""Long-term memory: facts, standing rules, the background pass and the phone's Memory screen."""
import json
import time

import pytest

from sterling.actions import Actions
from sterling.brain import Brain
from sterling.home import FakeHome
from sterling.hub import Client, Hub
from sterling.memory import Memory
from sterling.memorypass import MemoryPass
from sterling.privacy import looks_secret
from helpers import FakeClaude, FakeWS, resp, settings, text, tool


def brain_with(script, mem=None, **kw):
    s = settings(anthropic_key="x", **kw)
    mem = mem or Memory(":memory:")
    return Brain(Actions(FakeHome(s), mem, s), mem, s, client=FakeClaude(script)), mem


async def ask(b, mem, said):
    mem.log("phone", "user", said)
    return await b.respond(said)


@pytest.mark.asyncio
async def test_remember_saves_facts_and_rules_and_rules_lead_the_prompt():
    b, mem = brain_with([
        resp("tool_use", tool("remember", {"kind": "fact", "text": "Works as a paramedic.", "topic": "work"}, "a"),
             tool("remember", {"kind": "rule", "text": "Call him George, never sir."}, "b")),
        resp("end_turn", text("Noted.")),
        resp("end_turn", text("Right you are, George.")),
    ])
    r = await ask(b, mem, "I'm a paramedic. From now on call me George, never sir")
    assert r.reply == "Noted." and "Memory" in r.route
    assert [f["text"] for f in mem.facts()] == ["Works as a paramedic."]
    assert [x["text"] for x in mem.rules()] == ["Call him George, never sir."]
    await ask(b, mem, "morning")
    system = b.client.calls[2]["system"]
    assert "R1: Call him George, never sir." in system[0]["text"] and "override everything" in system[0]["text"]
    assert "F1 [work]: Works as a paramedic." in system[2]["text"]
    assert system[2]["cache_control"] == {"type": "ephemeral"}  # rules, persona and memory are cached together


@pytest.mark.asyncio
async def test_a_standing_instruction_gets_a_nudge_to_save_it():
    b, mem = brain_with([resp("end_turn", text("Understood.")), resp("end_turn", text("Done."))])
    await ask(b, mem, "Stop telling me about the weather")
    assert "standing instruction" in b.client.calls[0]["messages"][-1]["content"]
    await ask(b, mem, "lamp to 20 percent")
    assert "standing instruction" not in b.client.calls[1]["messages"][-1]["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("secret", ["His bank card is 4111 1111 1111 1111", "Wifi password is hunter2", "PIN is 4821",
                                    "Sort code 20-00-00"])
async def test_secrets_are_never_saved(secret):
    b, mem = brain_with([resp("tool_use", tool("remember", {"kind": "fact", "text": secret})), resp("end_turn", text("I won't keep that."))])
    await ask(b, mem, "remember this")
    assert mem.facts() == []
    assert b.client.calls[1]["messages"][-1]["content"][0]["is_error"] is True


def test_privacy_guard():
    assert not looks_secret("Works nights on Tuesdays and likes his tea strong.")
    assert not looks_secret("His sister Anna lives in Leeds; birthday 14 March.")
    assert looks_secret("api key sk-ant-abc123def456ghi")


@pytest.mark.asyncio
async def test_update_forget_and_search():
    b, mem = brain_with([
        resp("tool_use", tool("update_memory", {"kind": "fact", "id": 1, "text": "Works days now."})),
        resp("end_turn", text("Updated.")),
        resp("tool_use", tool("forget", {"kind": "fact", "id": 1})),
        resp("end_turn", text("Forgotten.")),
        resp("tool_use", tool("recall", {"query": "dentist"})),
        resp("end_turn", text("Tuesday.")),
    ])
    mem.add_fact("Works nights.", "work")
    await ask(b, mem, "I've moved to days")
    assert mem.facts()[0]["text"] == "Works days now."
    await ask(b, mem, "forget my job")
    assert mem.facts() == []
    mem.log("phone", "user", "my dentist is on tuesday")
    await ask(b, mem, "when did I say the dentist was?")
    assert "my dentist is on tuesday" in b.client.calls[5]["messages"][-1]["content"][0]["content"]


def test_memory_survives_a_restart(tmp_path):
    db = tmp_path / "sterling.db"
    m = Memory(db); m.add_fact("Has a cat called Biscuit.", "home"); m.add_rule("Never play music before 8am.")
    m2 = Memory(db)
    assert m2.facts()[0]["text"] == "Has a cat called Biscuit." and m2.rules()[0]["text"] == "Never play music before 8am."


# ---------- background pass ----------
def pass_with(out: dict, mem: Memory, **kw):
    s = settings(anthropic_key="x", **kw)
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=FakeClaude([resp("end_turn", text(json.dumps(out)))]))
    return MemoryPass(mem, b, s), b.client


def old(mem, role, said, ago):
    mid = mem.log("phone" if role == "user" else "sterling", role, said)
    mem._q("update messages set ts=? where id=?", (time.time() - ago, mid))
    return mid


@pytest.mark.asyncio
async def test_background_pass_files_missed_facts_without_duplicates():
    mem = Memory(":memory:")
    mem.add_fact("Lives in Croydon.", "home")
    old(mem, "user", "I moved to Brixton last week, and my sister Anna visits on Saturday", 1200)
    last = old(mem, "sterling", "Lovely.", 1190)
    mp, fake = pass_with({"add_facts": [{"text": "Has a sister, Anna, visiting Saturday.", "topic": "people"},
                                        {"text": "lives in croydon", "topic": "home"},          # duplicate
                                        {"text": "Bank card 4111 1111 1111 1111", "topic": "other"}],  # secret
                          "update_facts": [{"id": 1, "text": "Lives in Brixton."}],
                          "add_rules": [], "summary": ""}, mem)
    assert mp.due()
    await mp.run()
    assert sorted(f["text"] for f in mem.facts()) == ["Has a sister, Anna, visiting Saturday.", "Lives in Brixton."]
    assert mem.get("facts_cursor") == str(last)
    sent = fake.calls[0]["messages"][0]["content"]
    assert "F1 [home]: Lives in Croydon." in sent and "George: I moved to Brixton" in sent
    assert fake.calls[0]["model"] == "claude-sonnet-5-5"
    assert not mp.due()  # nothing new since


@pytest.mark.asyncio
async def test_background_pass_waits_for_quiet():
    mem = Memory(":memory:")
    mem.log("phone", "user", "I like my tea strong")
    mp, _ = pass_with({}, mem)
    assert not mp.due()


@pytest.mark.asyncio
async def test_long_chat_is_folded_into_a_summary():
    mem = Memory(":memory:")
    for i in range(60):
        old(mem, "user", f"message {i} " + "words " * 60, 4000 - i)
        old(mem, "sterling", "reply " + "words " * 60, 3999 - i)
    mp, fake = pass_with({"add_facts": [], "update_facts": [], "add_rules": [], "summary": "They talked about many things."}, mem)
    await mp.run()
    assert mem.get("summary") == "They talked about many things."
    cut = int(mem.get("history_from"))
    assert 0 < cut < mem.last_message()["id"]
    assert "Leaving the recent history" in fake.calls[0]["messages"][0]["content"]
    b, _ = brain_with([resp("end_turn", text("Hi."))], mem=mem)
    await ask(b, mem, "hello")
    call = b.client.calls[0]
    assert "They talked about many things." in call["system"][2]["text"]
    assert "message 0 " not in json.dumps(call["messages"])


# ---------- phone Memory screen ----------
@pytest.mark.asyncio
async def test_phone_can_see_add_edit_and_delete_memory_but_the_wall_cannot():
    s = settings()
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    assert phone.ws.of("memory")[-1] == {"t": "memory", "facts": [], "rules": []}
    await hub.handle(phone, {"t": "mem", "op": "add", "kind": "rule", "text": "No music before 8."})
    await hub.handle(phone, {"t": "mem", "op": "add", "kind": "fact", "text": "Starts work at 9."})
    rid, fid = hub.mem.rules()[0]["id"], hub.mem.facts()[0]["id"]
    await hub.handle(phone, {"t": "mem", "op": "edit", "kind": "fact", "id": fid, "text": "Starts work at 8."})
    await hub.handle(phone, {"t": "mem", "op": "delete", "kind": "rule", "id": rid})
    await hub.handle(phone, {"t": "mem", "op": "add", "kind": "fact", "text": "password is swordfish"})
    await hub.handle(wall, {"t": "mem", "op": "add", "kind": "fact", "text": "From the wall"})
    last = phone.ws.of("memory")[-1]
    assert last["rules"] == [] and [f["text"] for f in last["facts"]] == ["Starts work at 8."]
    assert "never stored" in phone.ws.of("toast")[-1]["text"]
    assert not wall.ws.of("memory")


@pytest.mark.asyncio
async def test_claude_saving_a_fact_refreshes_the_phone_screen():
    s = settings(anthropic_key="x")
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    hub.think_up_ideas = lambda *x: None   # it would use up the scripted replies
    hub.brain.client = FakeClaude([resp("tool_use", tool("remember", {"kind": "fact", "text": "Allergic to cats."})),
                                   resp("end_turn", text("Noted."))])
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "I'm allergic to cats")
    assert phone.ws.of("memory")[-1]["facts"][0]["text"] == "Allergic to cats."
