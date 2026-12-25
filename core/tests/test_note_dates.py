"""Dates in memory and George's notes: each is placed against the house clock, so a stale one is never given as coming up."""
import datetime as dt

import pytest

from sterling.brain import PERSONA, memory_block
from sterling.proactive import WRITER
from sterling.recall import Hit, format_hits, with_dates
from helpers import resp, text, tool
from test_proactive import js, make, settle
from test_recall import brain_with_recall

NOW = dt.datetime(2026, 12, 25, 12, 0).astimezone()


def note(body):
    return format_hits([Hit("vault", "party.md#0", "Party", body, 0.9)], now=NOW)


def test_a_past_dated_note_is_marked_past():
    assert "[by the house clock: Tuesday 22 December 2026: 3 days ago, past]" in note("Christmas do, Tuesday 22 December 2026.")


def test_an_undated_note_is_given_no_date():
    assert note("Christmas do at the Red Lion.") == '- His note "Party":\n  Christmas do at the Red Lion.'
    assert "missing or unclear, say so or leave it out; never assume it's today or tonight" in PERSONA


def test_a_future_dated_note_is_still_ahead():
    assert "[by the house clock: 31 December 2026: in 6 days]" in note("New Year's do, 31 December 2026.")


@pytest.mark.parametrize("words, label", [
    ("2026-12-22", "3 days ago, past"),
    ("2026-12-22T19:00", "3 days ago, past"),
    ("22/12/2026", "3 days ago, past"),
    ("Tue 22nd of Dec", "3 days ago, past"),              # no year, but only this year's 22nd is a Tuesday
    ("Thursday 25 December", "365 days ago, past"),       # last year's Christmas, not today
    ("December 26, 2026", "tomorrow"),
    ("25 December 2026", "today"),
    ("25 December", "unclear"),                           # no year: never taken to be today
    ("Monday 25 December 2026", "unclear"),               # a Friday
])
def test_dates_as_he_writes_them(words, label):
    out = with_dates(f"The do is on {words}", NOW)
    assert "by the house clock" in out and label in out.split("by the house clock")[1]


@pytest.mark.parametrize("words", ["tonight", "Tomorrow", "next week", "this Friday", "next weekend"])
def test_time_relative_words_have_expired(words):
    assert f'"{words.lower()}": said when it was written, expired' in with_dates(f"Christmas do {words}.", NOW)


@pytest.mark.parametrize("words", ["Bins go out on Sunday nights.", "Got 22 marks in December 2026.", "Is 17.", "31 February 2026x"])
def test_what_is_no_date_is_left_alone(words):
    assert "past" not in with_dates(words, NOW) and "expired" not in with_dates(words, NOW)


def test_facts_and_the_summary_are_labelled_too():
    out = memory_block([{"id": 1, "topic": "plans", "text": "Christmas do on 22 December 2026."}], "Going out tonight.", NOW)
    assert "22 December 2026: 3 days ago, past" in out and '"tonight": said when it was written, expired' in out


@pytest.mark.asyncio
async def test_the_recall_tool_labels_notes_and_past_messages(tmp_path, monkeypatch):
    import sterling.brain as brain
    monkeypatch.setattr(brain, "RECALL_TOOL_MIN", 0.2)
    b, mem = brain_with_recall(tmp_path, [resp("tool_use", tool("recall", {"query": "christmas do"})), resp("end_turn", text("It's been."))])
    old = dt.datetime.now().astimezone() - dt.timedelta(days=3)
    (tmp_path / "party.md").write_text(f"Christmas do, {old:%A %d %B %Y}.")
    mem.log("phone", "user", "christmas do tonight")
    b.recall.sync()
    await b.respond("when is the christmas do")
    out = b.client.calls[1]["messages"][-1]["content"][0]["content"]
    assert f"{old:%A %d %B %Y}: 3 days ago, past" in out and '"tonight": said when it was written, expired' in out


@pytest.mark.asyncio
async def test_the_briefing_is_told_a_plan_is_past():
    hub = make([js(briefing="Morning, George.", later=[])])
    old = hub.proactive.clock() - dt.timedelta(days=3)
    hub.mem.add_fact(f"Christmas do on {old:%A %d %B %Y}.", "plans")
    hub.proactive.seen("phone")
    await settle(hub)
    assert "3 days ago, past" in hub.brain.client.calls[0]["system"][2]["text"]


def test_claude_is_told_to_check():
    assert "only if it's still in the future" in PERSONA and "has expired unless the calendar" in PERSONA
    assert "Before you say anything is on today or tonight, check his calendar" in PERSONA
    assert "only if the calendar you're given has it" in WRITER
