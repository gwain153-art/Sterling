"""Reading the calendar: each event comes with its real weekday, date and a label, and what's over is left out unless asked for."""
import datetime as dt

import pytest

from sterling.actions import date_agreed, fmt_cal
from sterling.brain import PERSONA, tools_for
from test_gmail import GoogleCal, cal_hub, connected
from test_private import WORD, join, make, result, say

NOW = dt.datetime(2026, 12, 25, 12, 0).astimezone()


def ev(start, end="", all_day=False, title="Gym", **kw):
    return {"summary": title, "start": start, "end": end, "all_day": all_day, **kw}


@pytest.mark.parametrize("event, says", [
    (ev("2026-12-26T09:00", "2026-12-26T10:00"), "Saturday 26 December 2026 (tomorrow) 09:00-10:00: Gym"),
    (ev("2026-12-25T18:00", "2026-12-25T19:00"), "Friday 25 December 2026 (today) 18:00-19:00: Gym"),
    (ev("2026-12-25T11:30", "2026-12-25T12:30"), "Friday 25 December 2026 (today) 11:30-12:30: Gym"),
    (ev("2026-12-25T09:00", "2026-12-25T10:00"), "Friday 25 December 2026 (today, past) 09:00-10:00: Gym"),
    (ev("2026-12-24T09:00", "2026-12-24T10:00"), "Thursday 24 December 2026 (yesterday, past) 09:00-10:00: Gym"),
    (ev("2026-12-22T09:00", "2026-12-22T10:00"), "Tuesday 22 December 2026 (3 days ago, past) 09:00-10:00: Gym"),
    (ev("2027-01-01T09:00"), "Friday 01 January 2027 (in 7 days) 09:00: Gym"),
    (ev("2026-12-25", "2026-12-26", True), "Friday 25 December 2026 (today): Gym (all day)"),
    (ev("2026-12-24", "2026-12-25", True), "Thursday 24 December 2026 (yesterday, past): Gym (all day)"),
    (ev("2026-12-23", "2026-12-27", True), "Wednesday 23 December 2026 (started 2 days ago, still on)-Saturday 26 December 2026: Gym (all day)"),
])
def test_an_event_says_which_day_it_is(event, says):
    assert fmt_cal(event, NOW) == says


def around(now):
    """One that's over, and one tomorrow at noon."""
    noon = (now + dt.timedelta(days=1)).replace(hour=12, minute=0, second=0, microsecond=0)
    old = noon - dt.timedelta(days=4)
    hour = dt.timedelta(hours=1)
    return old, noon, [ev(old.isoformat(), (old + hour).isoformat(), title="Dentist", uid="u1"), ev(noon.isoformat(), (noon + hour).isoformat(), uid="u2")]


@pytest.mark.asyncio
@pytest.mark.parametrize("tool", ["calendar_find", "calendar"])
async def test_whats_on_tomorrow_leaves_out_what_is_over(tmp_path, tool):
    hub = make(tmp_path)
    voice, = await join(hub, "voice")
    old, noon, hub.home.demo_events = around(dt.datetime.now().astimezone())
    wide = {"start": f"{old:%Y-%m-%d}", "days": 7}
    heard = await say(hub, voice, "what's on tomorrow", (tool, wide))
    assert f"{noon:%A %d %B %Y} (tomorrow) 12:00-13:00: Gym" in heard
    assert "Dentist" not in heard and "1 already over, left out" in heard
    heard = await say(hub, voice, "and what was on before", (tool, {**wide, "past": True}))
    assert f"{old:%A %d %B %Y} (3 days ago, past) 12:00-13:00: Dentist" in heard


@pytest.mark.asyncio
async def test_google_events_are_labelled_too(tmp_path):
    hub, google = cal_hub(tmp_path)
    old, noon, evs = around(dt.datetime.now().astimezone())
    google.events = {e["uid"]: {"id": e["uid"], "summary": e["summary"], "start": {"dateTime": e["start"]}, "end": {"dateTime": e["end"]}} for e in evs}
    r = await hub.actions.cal_find("", f"{old:%Y-%m-%d}", 7)
    assert f"[u2] {noon:%A %d %B %Y} (tomorrow)" in r.reply and "Dentist" not in r.reply
    assert [i["title"] for i in r.card["items"]] == ["Gym"]                  # and the screen shows the same
    assert "(3 days ago, past)" in (await hub.actions.cal_find("dentist", f"{old:%Y-%m-%d}", 7, past=True)).reply


@pytest.mark.asyncio
async def test_a_private_entry_that_is_over_isnt_given_away(tmp_path):
    hub = make(tmp_path)
    voice, = await join(hub, "voice")
    old, _, evs = around(dt.datetime.now().astimezone())
    hub.home.demo_events = [{**evs[0], "summary": WORD}]
    hub.mem.mark_event_private(WORD)
    ask = {"start": f"{old:%Y-%m-%d}", "days": 7}
    for args in (ask, {**ask, "query": WORD[:6]}):
        heard = await say(hub, voice, "what's on", ("calendar_find", args))
        assert WORD not in heard and "already over" not in heard


@pytest.mark.asyncio
async def test_a_loose_date_moves_nothing_until_the_full_one_is_agreed(tmp_path):
    hub = make(tmp_path)
    hub.actions.gmail, google = connected(tmp_path, GoogleCal())
    phone, = await join(hub, "phone")
    before = {"id": "trip", "summary": "Dad visiting", "start": {"date": "2027-03-06"}, "end": {"date": "2027-03-07"}}
    google.events = {"trip": before}
    change = ("calendar_change", {"id": "trip", "start": "2027-03-06", "end": "2027-03-07"})

    async def changes(words, reply):
        heard = result(await say(hub, phone, words, change, reply=reply))
        return heard, google.events["trip"] != before

    heard, moved = await changes("actually the whole weekend", "Which weekend?")
    assert not moved and "Nothing has been changed" in heard and "still Saturday 06 March 2027" in heard
    heard, moved = await changes("i think he meant that weekend", "So Saturday 6 March to Sunday 7 March?")
    assert not moved and "Nothing has been changed" in heard
    assert not [c for c in google.calls if c[0] in ("PATCH", "POST", "DELETE")]
    heard, moved = await changes("yes that's right, both days", "Done.")
    assert moved and google.events["trip"]["end"] == {"date": "2027-03-08"}
    assert "Saturday 06 March 2027" in heard and "Sunday 07 March 2027" in heard      # the final dates, to read out


@pytest.mark.asyncio
async def test_claude_is_given_calendar_change_and_it_edits_in_place(tmp_path):
    hub = make(tmp_path)
    hub.actions.gmail, google = connected(tmp_path, GoogleCal())
    phone, = await join(hub, "phone")
    google.events = {"trip": {"id": "trip", "summary": "Dad visiting", "start": {"date": "2027-03-06"}, "end": {"date": "2027-03-07"}}}
    heard = result(await say(hub, phone, "make it Saturday 13 to Sunday 14 March and call it Mum and Dad visiting",
                             ("calendar_change", {"id": "trip", "title": "Mum and Dad visiting", "start": "2027-03-13", "end": "2027-03-14"})))
    names = [t.get("name") for t in hub.brain.client.calls[-1]["tools"]]
    assert {"calendar_find", "calendar_change"} <= set(names)
    assert google.events == {"trip": {"id": "trip", "summary": "Mum and Dad visiting",
                                      "start": {"date": "2027-03-13"}, "end": {"date": "2027-03-15"}}}   # Google's end is the day after
    assert [c[0] for c in google.calls if c[0] != "GET"] == ["PATCH"]      # nothing deleted or added
    assert "Saturday 13 March 2027" in heard and "Sunday 14 March 2027" in heard and "Mum and Dad visiting" in heard


def test_calendar_find_only_mentions_changing_when_it_can():
    from types import SimpleNamespace as NS
    room = NS(of=lambda k: [], calendar=True, weather_entity="")
    find = lambda **k: next(t for t in tools_for(room, **k) if t["name"] == "calendar_find")["description"]
    assert "calendar_change" in find(gmail=True) and "calendar_change" not in find()


def test_upgrade_ideas_know_events_can_be_changed(tmp_path):
    hub = make(tmp_path)
    assert "- calendar_change:" not in hub.ideas.facts()
    hub.actions.gmail, _ = connected(tmp_path, GoogleCal())
    assert "- calendar_change:" in hub.ideas.facts()


SAT, SUN = dt.date(2027, 3, 6), dt.date(2027, 3, 7)


@pytest.mark.parametrize("said, reply, before, agreed", [
    ("move it to saturday", "", "", True),
    ("push it back a week", "", "", True),
    ("the whole weekend, 6th to 7th of March", "", "", True),
    ("3pm", "What time?", "move it to saturday", True),
    ("yes, that weekend", "Saturday 6 to Sunday 7 March?", "", True),
    ("yes", "Saturday the sixth to Sunday the seventh of March?", "", True),
    ("yes", "Saturday the twenty-sixth to Sunday the twenty-seventh of March?", "", False),   # other days
    ("yes", "The whole weekend?", "the whole weekend", False),
    ("maybe saturday", "", "", False),
    ("next week instead", "It's on Saturday.", "when is it on saturday", False),
    ("i think he meant that weekend", "Saturday 6 to Sunday 7 March?", "", False),
    ("", "", "", False),
])
def test_when_a_date_is_agreed(said, reply, before, agreed):
    assert date_agreed((SAT, SUN), said, reply, before) is agreed


@pytest.mark.asyncio
async def test_a_new_time_on_the_same_day_needs_no_date(tmp_path):
    hub, google = cal_hub(tmp_path)
    r = await hub.actions.cal_change("e1", start="2026-12-14T11:00", said=("make it 11", "", ""))
    assert r.ok and "Monday 14 December 2026" in r.reply
    r = await hub.actions.cal_change("e1", start="2026-12-15T11:00", said=("make it later", "", ""))
    assert not r.ok and google.events["e1"]["start"]["dateTime"] == "2026-12-14T11:00:00"


def test_claude_is_told_to_confirm_loose_dates():
    assert "I think he meant that weekend" in PERSONA and "confirm the exact new weekday and date" in PERSONA


def test_claude_is_told_to_use_the_labels():
    from types import SimpleNamespace as NS
    assert "never work out a day yourself" in PERSONA
    find = next(t for t in tools_for(NS(of=lambda k: [], calendar=True, weather_entity="")) if t["name"] == "calendar_find")
    assert "past" in find["input_schema"]["properties"]
