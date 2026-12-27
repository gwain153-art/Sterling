"""The work journal: start it by voice or on a screen, talk, end it, and it's saved tidied, with the transcript."""
import asyncio
import datetime as dt
import json
import time

import pytest
from fastapi.testclient import TestClient

from sterling.fastlane import parse
from sterling.home import FakeHome
from sterling.hub import Client, Hub
from sterling.journal import Journal, plain_title
from sterling.main import create_app
from sterling.memory import Memory
from helpers import FakeClaude, FakeWS, resp, settings, text


def make(mem=None):
    s = settings()
    return Hub(s, FakeHome(s), mem or Memory(":memory:"))


async def joined(hub, kind):
    c = Client(FakeWS(), kind)
    await hub.join(c)
    return c


@pytest.mark.parametrize("said,action", [
    ("start my work journal", "start"), ("Hey Sterling, start my work journal.", "start"), ("start journal", "start"),
    ("begin a journal entry", "start"), ("end journal", "end"), ("Sterling, end my journal", "end"),
    ("finish the work journal", "end"), ("stop journalling", "end"),
])
def test_the_phrases(said, action):
    i = parse(said)
    assert i.name == "journal" and i.args == {"action": action}


@pytest.mark.parametrize("said", ["what did I put in my journal yesterday", "is journal a word", "start the music"])
def test_other_talk_goes_elsewhere(said):
    i = parse(said)
    assert i is None or i.name != "journal"


@pytest.mark.asyncio
async def test_by_voice_everything_is_written_down_then_saved():
    hub = make()
    voice = await joined(hub, "voice")
    await hub.say(voice, "Hey Sterling, start my work journal")
    assert voice.ws.of("journal")[-1] == {"t": "journal", "on": True}   # the Jabra writes down everything now
    assert "Go ahead" in voice.ws.of("msg")[-1]["text"] and voice.ws.of("msg")[-1]["speak"]
    replies = len(voice.ws.of("msg"))
    await hub.say(voice, "Um, so handover went fine today.")
    await hub.say(voice, "Two new starters on the ward, both on nights.")
    assert len(voice.ws.of("msg")) == replies                            # written down, not answered
    assert hub.snapshot()["journal"]["lines"] == ["Um, so handover went fine today.", "Two new starters on the ward, both on nights."]
    assert not [m for m in hub.mem.recent(50) if "handover" in m["text"]]   # not in the chat either
    await hub.say(voice, "end journal")
    assert voice.ws.of("journal")[-1] == {"t": "journal", "on": False}
    assert voice.ws.of("msg")[-1]["text"].startswith("Saved to your work journal") and voice.ws.of("msg")[-1]["speak"]
    [e] = hub.mem.journal()
    assert e["transcript"] == "Um, so handover went fine today.\nTwo new starters on the ward, both on nights."
    assert e["notes"] == e["transcript"] and e["title"] == "Um so handover went fine today"   # no Claude: kept as said
    assert not hub.journal.active and hub.mem.get("journal_open") == ""


@pytest.mark.asyncio
async def test_claude_tidies_it_into_plain_notes_with_a_title():
    hub = make()
    out = {"title": "Handover and new starters", "notes": "Handover went fine today.\n- Two new starters on the ward, both on nights."}
    hub.brain.client = fake = FakeClaude([resp("end_turn", text(json.dumps(out)))])
    phone = await joined(hub, "phone")
    before = time.time()
    await hub.handle(phone, {"t": "journal", "op": "start"})
    assert hub.journal.active and not hub.journal.jabra                  # the phone types or dictates its own
    await hub.handle(phone, {"t": "journal", "op": "add", "text": "um so handover went fine today"})
    await hub.handle(phone, {"t": "journal", "op": "add", "text": "two new starters on the ward both on nights"})
    await hub.handle(phone, {"t": "journal", "op": "end"})
    [e] = hub.mem.journal()
    assert (e["title"], e["notes"]) == (out["title"], out["notes"])
    assert e["transcript"] == "um so handover went fine today\ntwo new starters on the ward both on nights"
    assert before - 1 <= e["ts"] <= time.time()                           # when he started it
    sys = fake.calls[0]["system"]
    assert "own plain wording" in sys and "No AI-sounding phrasing" in sys and "Don't add anything he didn't say" in sys
    assert "two new starters" in fake.calls[0]["messages"][0]["content"]
    assert phone.ws.of("journal_saved")[-1]["id"] == e["id"]
    assert phone.ws.of("toast")[-1]["text"] == 'Saved to your work journal: "Handover and new starters".'


@pytest.mark.asyncio
async def test_claude_failing_still_saves_what_he_said():
    hub = make()
    hub.brain.client = FakeClaude([RuntimeError("network down")])
    hub.journal.start()
    hub.journal.add("Fixed the rota for January.")
    r, jid = await hub.journal.end()
    assert jid and hub.mem.journal_entry(jid)["notes"] == "Fixed the rota for January."
    assert hub.mem.journal_entry(jid)["title"] == "Fixed the rota for January"


@pytest.mark.asyncio
async def test_nothing_said_saves_nothing_and_discard_throws_it_away():
    hub = make()
    phone = await joined(hub, "phone")
    await hub.handle(phone, {"t": "journal", "op": "end"})
    assert "no journal entry open" in phone.ws.of("toast")[-1]["text"]
    await hub.handle(phone, {"t": "journal", "op": "add", "text": "hello"})
    assert phone.ws.of("toast")[-1]["text"] == "Start a journal entry first."
    await hub.handle(phone, {"t": "journal", "op": "start"})
    await hub.handle(phone, {"t": "journal", "op": "end"})
    assert "nothing was saved" in phone.ws.of("toast")[-1]["text"] and hub.mem.journal() == []
    await hub.handle(phone, {"t": "journal", "op": "start"})
    await hub.handle(phone, {"t": "journal", "op": "add", "text": "never mind"})
    await hub.handle(phone, {"t": "journal", "op": "discard"})
    assert not hub.journal.active and hub.mem.journal() == []


@pytest.mark.asyncio
async def test_the_wall_button_uses_the_jabra_and_typed_chat_commands_work():
    hub = make()
    wall, voice = await joined(hub, "wall"), await joined(hub, "voice")
    await hub.handle(wall, {"t": "journal", "op": "start"})
    assert hub.journal.jabra and voice.ws.of("journal")[-1]["on"] is True
    await hub.say(voice, "Ordered the new gloves.")
    phone = await joined(hub, "phone")
    await hub.say(phone, "end journal")                                   # typed in chat on the phone
    assert hub.mem.journal()[0]["transcript"] == "Ordered the new gloves."
    assert voice.ws.of("journal")[-1]["on"] is False
    await hub.say(phone, "start my work journal")
    assert hub.journal.active and not hub.journal.jabra                   # from the phone: the Jabra isn't used


@pytest.mark.asyncio
async def test_past_entries_newest_first_searched_by_word_and_date_and_opened():
    hub = make()
    mem = hub.mem
    old = dt.datetime(2026, 12, 1, 18, 30).timestamp()
    a = mem.add_journal("Rota problems", "The January rota has gaps on Fridays.", "the january rota has gaps on fridays", ts=old)
    b = mem.add_journal("Handover", "Handover was quick.", "handover was quick", ts=old + 86400 * 3)
    phone = await joined(hub, "phone")
    await hub.handle(phone, {"t": "journal", "op": "list"})
    got = phone.ws.of("journal_list")[-1]["entries"]
    assert [e["id"] for e in got] == [b, a] and got[1]["when"] == "Tue 01 Dec 2026, 18:30"
    await hub.handle(phone, {"t": "journal", "op": "list", "q": "fridays rota"})
    assert [e["id"] for e in phone.ws.of("journal_list")[-1]["entries"]] == [a]
    await hub.handle(phone, {"t": "journal", "op": "list", "day": "2026-12-04"})
    assert [e["id"] for e in phone.ws.of("journal_list")[-1]["entries"]] == [b]
    await hub.handle(phone, {"t": "journal", "op": "list", "day": "2026-12"})
    assert len(phone.ws.of("journal_list")[-1]["entries"]) == 2
    await hub.handle(phone, {"t": "journal", "op": "open", "id": a})
    e = phone.ws.of("journal_entry")[-1]["entry"]
    assert (e["title"], e["notes"], e["transcript"]) == ("Rota problems", "The January rota has gaps on Fridays.", "the january rota has gaps on fridays")
    await hub.handle(phone, {"t": "journal", "op": "open", "id": 999})
    assert phone.ws.of("toast")[-1]["text"] == "That entry isn't there any more."


@pytest.mark.asyncio
async def test_entries_and_an_open_entry_survive_a_restart(tmp_path):
    path = tmp_path / "sterling.db"
    hub = make(Memory(path))
    hub.journal.start(jabra=True)
    hub.journal.add("Halfway through my notes")
    hub2 = make(Memory(path))                                             # Sterling restarted mid-entry
    assert hub2.journal.active and hub2.journal.jabra and hub2.journal.lines == ["Halfway through my notes"]
    voice = await joined(hub2, "voice")
    assert voice.ws.of("journal")[-1]["on"] is True                       # the Jabra carries on writing it down
    await hub2.journal.end()
    assert [e["title"] for e in make(Memory(path)).mem.journal()] == ["Halfway through my notes"]


@pytest.mark.asyncio
async def test_sterling_can_be_asked_about_past_entries():
    hub = make()
    hub.mem.add_journal("Rota problems", "The January rota has gaps on Fridays.", "x", ts=dt.datetime(2026, 12, 1, 9).timestamp())
    r = await hub.brain._tool("journal", {"date": "2026-12-01"})
    assert "Rota problems" in r.reply and "gaps on Fridays" in r.reply
    assert (await hub.brain._tool("journal", {"query": "fridays"})).reply == r.reply
    assert (await hub.brain._tool("journal", {"date": "2026-11-30"})).reply == "No work journal entries match that."
    assert not (await hub.brain._tool("journal", {"date": "last tuesday"})).ok
    rec = await hub.brain._tool("recall", {"query": "rota"})
    assert "Work journal entries" in rec.reply and "Rota problems" in rec.reply


def two_entries(hub):
    day = dt.datetime(2026, 12, 1, 18, 30).timestamp()
    a = hub.mem.add_journal("Rota problems", "The rotor has gaps on Fridays.\nAsked Jon about it.", "the rotor has gaps", ts=day)
    return a, hub.mem.add_journal("Handover", "Handover was quick. Jon was late and Jon's notes were missing.", "handover was quick", ts=day + 86400 * 3)


@pytest.mark.asyncio
async def test_a_word_is_corrected_and_every_journal_view_is_told():
    hub = make()
    a, _ = two_entries(hub)
    wall, phone = await joined(hub, "wall"), await joined(hub, "phone")
    r = await hub.brain._tool("journal_edit", {"action": "correct", "date": "2026-12-01", "wrong": "rotor", "right": "rota"})
    e = hub.mem.journal_entry(a)
    assert e["notes"] == "The rota has gaps on Fridays.\nAsked Jon about it." and e["transcript"] == "the rotor has gaps"
    assert r.ok and r.changed and r.reply.endswith(f"It now says, exactly:\n{e['title']}\n{e['notes']}")
    assert r.actions == [{"r": 'Corrected "rotor" to "rota" in the journal entry of Tue 01 Dec 2026, 18:30.', "ok": True}]
    assert hub.mem.last_journal_edit(a)["notes"].startswith("The rotor has gaps")     # the original is kept
    for _ in range(5):
        await asyncio.sleep(0)
    for c in (wall, phone):
        assert c.ws.of("journal_saved")[-1]["id"] == a
        await hub.handle(c, {"t": "journal", "op": "open", "id": a})
        assert c.ws.of("journal_entry")[-1]["entry"]["notes"] == e["notes"]
        await hub.handle(c, {"t": "journal", "op": "list"})
        assert c.ws.of("journal_list")[-1]["entries"][1]["preview"].startswith("The rota has gaps")


@pytest.mark.asyncio
async def test_a_phrase_there_twice_or_not_at_all_changes_nothing_unless_he_means_them_all():
    hub = make()
    _, b = two_entries(hub)
    before = hub.mem.journal_entry(b)
    fix = {"action": "correct", "query": "handover", "wrong": "jon", "right": "John"}
    r = await hub.brain._tool("journal_edit", fix)
    assert not r.ok and "2 times" in r.reply and hub.mem.journal_entry(b) == before
    r = await hub.brain._tool("journal_edit", {**fix, "wrong": "Jo"})                 # whole words only
    assert not r.ok and "isn't in" in r.reply and hub.mem.journal_entry(b) == before
    assert (await hub.brain._tool("journal_edit", {**fix, "every": True})).ok
    assert hub.mem.journal_entry(b)["notes"] == "Handover was quick. John was late and John's notes were missing."


@pytest.mark.asyncio
async def test_a_line_is_added_to_the_end():
    hub = make()
    a, _ = two_entries(hub)
    r = await hub.brain._tool("journal_edit", {"action": "add", "query": "fridays", "line": "Sorted it on Monday."})
    notes = "The rotor has gaps on Fridays.\nAsked Jon about it.\nSorted it on Monday."
    assert r.ok and hub.mem.journal_entry(a)["notes"] == notes and r.reply.endswith(notes)
    assert not (await hub.brain._tool("journal_edit", {"action": "add", "query": "fridays"})).ok


@pytest.mark.asyncio
async def test_an_unclear_entry_or_none_changes_nothing():
    hub = make()
    a, b = two_entries(hub)
    before = hub.mem.journal()
    add = {"action": "add", "line": "One more thing."}
    r = await hub.brain._tool("journal_edit", {**add, "date": "2026-12", "query": "jon"})
    assert not r.ok and "Which one?" in r.reply
    assert f'entry {a}, Tue 01 Dec 2026, 18:30, "Rota problems"' in r.reply and f'entry {b}, Fri 04 Dec 2026, 18:30, "Handover"' in r.reply
    for args in ({"query": "penguins"}, {"date": "2026-11-30"}, {"entry": 999}, {"date": "last tuesday"}, {}):
        assert not (await hub.brain._tool("journal_edit", {**add, **args})).ok
    assert hub.mem.journal() == before and hub.mem.last_journal_edit() is None
    assert (await hub.brain._tool("journal_edit", {**add, "entry": b})).ok           # he's said which
    assert hub.mem.journal_entry(b)["notes"].endswith("\nOne more thing.")


@pytest.mark.asyncio
async def test_the_last_change_is_undone_then_the_one_before():
    hub = make()
    a, b = two_entries(hub)
    undo = {"action": "undo"}
    assert "no journal change to undo" in (await hub.brain._tool("journal_edit", undo)).reply
    before = hub.mem.journal()
    await hub.brain._tool("journal_edit", {"action": "correct", "entry": a, "wrong": "rota problems", "right": "rota gaps"})
    assert hub.mem.journal_entry(a)["title"] == "Rota gaps"                          # the title too, with its capital
    await hub.brain._tool("journal_edit", {"action": "add", "entry": a, "line": "Extra."})
    r = await hub.brain._tool("journal_edit", undo)
    assert r.ok and "Extra." not in r.reply and hub.mem.journal_entry(a)["title"] == "Rota gaps"
    assert not (await hub.brain._tool("journal_edit", {**undo, "entry": b})).ok      # that one was never changed
    assert (await hub.brain._tool("journal_edit", {**undo, "date": "2026-12-01"})).ok
    assert hub.mem.journal() == before and not (await hub.brain._tool("journal_edit", undo)).ok


def test_the_screens_refresh_an_entry_that_is_open():
    c = TestClient(create_app(settings(pin=""), memory=Memory(":memory:"), background=False))
    for js in ("wall/sheets.js", "classic/wall/wall.js"):
        src = c.get(f"/s/{js}").text
        assert "${jShown.id}|${jShown.title}|${jShown.notes}" in src                 # new words are drawn, not taken for the same entry
        assert 'if (jShown) ' in src and "it may have been changed since" in src
    assert "m.id === reading" in c.get("/s/phone/sheets.js").text and "sheets.saved(m)" in c.get("/s/phone/phone.js").text
    assert "m.id === jReading" in c.get("/s/classic/phone/phone.js").text


def test_the_recall_index_holds_journal_entries():
    from test_recall import WordEmbedder
    from sterling.recall import Recall, format_hits
    mem = Memory(":memory:")
    jid = mem.add_journal("Rota problems", "The January rota has gaps on Fridays.", "x")
    r = Recall(mem, WordEmbedder())
    r.sync()
    hits = r.search("january rota gaps", min_score=0.2)
    assert hits[0].kind == "journal" and hits[0].ref == f"{jid}#0"
    assert 'His work journal, "Rota problems' in format_hits(hits)


def test_plain_title_and_the_open_entry_kept_in_memory():
    assert plain_title("um, so the handover went really well today, thanks") == "Um so the handover went really well"
    assert plain_title("") == "Journal entry"
    mem = Memory(":memory:")
    j = Journal(mem, None, settings())
    assert j.start().ok and j.add("one") and not j.add("   ")
    assert json.loads(mem.get("journal_open"))["lines"] == ["one"]


def test_both_screens_have_the_section_in_the_same_hud_as_the_rest():
    # It was built in black and white; George asked for it to match the rest of the screens (21 Dec 2026).
    c = TestClient(create_app(settings(pin="", look="classic"), memory=Memory(":memory:"), background=False))
    phone, wall = c.get("/phone").text, c.get("/wall").text
    assert 'id="journal"' in phone and "Work journal" in phone and "mono" not in phone
    assert 'id="jSheet"' in wall and "JOURNAL" in wall
    for css in (c.get("/s/classic/phone/phone.css").text, c.get("/s/classic/wall/wall.css").text):
        j = css[css.index("/* work journal"):]
        j = j[:j.index("\n\n")] if "\n\n" in j else j
        assert "the same ice-blue HUD" in j and "#fff" not in j and "255,255,255" not in j and "#bdbdbd" not in j
