"""Reading the calendar: each event comes with its real weekday, date and a label, and what's over is left out unless asked for."""
import datetime as dt

import pytest

from sterling.actions import date_agreed, fmt_cal
from sterling.brain import PERSONA, tools_for
from sterling.gmail import GmailError
from test_gmail import WORK, GoogleCal, cal_hub, connected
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


# ---------- clashes ----------
def next_saturday():
    today = dt.date.today()
    return today + dt.timedelta(days=(5 - today.weekday()) % 7 or 7)


def gev(eid, title, start, end):
    """A Google event: all day if start is a date."""
    key = "dateTime" if "T" in start else "date"
    at = lambda v: {key: dt.datetime.fromisoformat(v).astimezone().isoformat() if key == "dateTime" else v}
    return {eid: {"id": eid, "summary": title, "start": at(start), "end": at(end)}}


def clash_hub(tmp_path):
    """His Work calendar has an event on Saturday from 09:00 to 17:00."""
    hub, google = cal_hub(tmp_path)
    sat = next_saturday()
    google.events = {}
    google.cals[WORK] = gev("shift", "Shift", f"{sat}T09:00", f"{sat}T17:00")
    return hub, google, sat, sat + dt.timedelta(days=1)


@pytest.mark.asyncio
async def test_adding_over_another_event_saves_it_and_reports_the_clash(tmp_path):
    hub, google, sat, _ = clash_hub(tmp_path)
    r = await hub.actions.cal_add("Haircut", f"{sat}T10:00")
    clashes = r.reply.split("\nclashes:")[1]
    assert r.ok and google.events["new1"]["summary"] == "Haircut"
    assert clashes.startswith(f"\n- {sat:%A %d %B %Y} (") and clashes.endswith(') 09:00-17:00: Shift, in his "Work" calendar')
    assert [c[0] for c in google.calls if c[0] != "GET"] == ["POST"] and google.calls[-1][0] == "POST"   # looked first, moved nothing


@pytest.mark.asyncio
async def test_another_day_or_back_to_back_is_no_clash(tmp_path):
    hub, google, sat, sun = clash_hub(tmp_path)
    for start, end in ((f"{sun}T10:00", None), (f"{sat}T08:00", f"{sat}T09:00"), (f"{sat}T17:00", None), (f"{sun}", None)):
        r = await hub.actions.cal_add("Haircut", start, end)
        assert r.ok and r.reply.endswith("\nclashes: none"), start
        google.events = {}


@pytest.mark.asyncio
async def test_all_day_events_clash_too(tmp_path):
    hub, google, sat, sun = clash_hub(tmp_path)
    google.events = gev("trip", "Trip", f"{sun}", f"{sun + dt.timedelta(days=1)}")
    r = await hub.actions.cal_add("Haircut", f"{sun}T10:00")
    assert f"{sun:%A %d %B %Y}" in r.reply and "Trip (all day), in his main calendar" in r.reply and "Shift" not in r.reply
    r = await hub.actions.cal_add("Festival", f"{sat}")
    assert "Shift" in r.reply and "Trip" not in r.reply


@pytest.mark.asyncio
async def test_changing_an_event_reports_clashes_but_never_with_itself(tmp_path):
    hub, google, sat, sun = clash_hub(tmp_path)
    google.events = gev("cut", "Haircut", f"{sun}T10:00", f"{sun}T11:00")
    r = await hub.actions.cal_change("cut", start=f"{sun}T10:30")   # over where it was itself
    assert r.ok and r.reply.endswith("\nclashes: none")
    r = await hub.actions.cal_change("cut", start=f"{sat}T10:30")
    assert r.ok and "09:00-17:00: Shift" in r.reply.split("\nclashes:")[1]
    r = await hub.actions.cal_change("cut", title="Trim")   # its time isn't changing
    assert r.ok and "clashes" not in r.reply
    r = await hub.actions.cal_add("Gym", f"{sun}T18:00", repeat={"every": "week"})
    assert "clashes: none (Only its first date was checked" in r.reply


@pytest.mark.asyncio
async def test_a_failed_look_for_clashes_still_saves(tmp_path):
    hub, google, sat, _ = clash_hub(tmp_path)
    async def down(*a, **k):
        raise GmailError("Google didn't answer")
    hub.actions.gmail.events = down
    r = await hub.actions.cal_add("Haircut", f"{sat}T10:00")
    assert r.ok and "clashes: not checked" in r.reply and "new1" in google.events


@pytest.mark.asyncio
async def test_clashes_without_google_and_a_private_one_isnt_named(tmp_path):
    hub = make(tmp_path)
    voice, = await join(hub, "voice")
    sat = next_saturday()
    shift = ev(dt.datetime.fromisoformat(f"{sat}T09:00").astimezone().isoformat(),
               dt.datetime.fromisoformat(f"{sat}T17:00").astimezone().isoformat(), title=WORD)
    add = ("calendar_add", {"title": "Haircut", "start": f"{sat}T10:00"})
    hub.home.demo_events = [shift]
    heard = result(await say(hub, voice, "put a haircut in", add))
    assert f"09:00-17:00: {WORD}, in his main calendar" in heard
    hub.mem.mark_event_private(WORD)
    hub.home.demo_events = [shift]
    heard = result(await say(hub, voice, "put a haircut in", add))
    assert WORD not in heard and "1 private left out" in heard


def test_claude_is_told_to_mention_clashes_and_move_nothing_itself():
    from types import SimpleNamespace as NS
    tools = {t["name"]: t["description"] for t in tools_for(NS(of=lambda k: [], calendar=True, weather_entity=""), gmail=True) if "description" in t}
    for name in ("calendar_add", "calendar_change"):
        assert "'clashes'" in tools[name] and "one short sentence" in tools[name] and "don't move anything unless he says so" in tools[name]


def test_claude_is_told_to_confirm_loose_dates():
    assert "I think he meant that weekend" in PERSONA and "confirm the exact new weekday and date" in PERSONA


def test_claude_is_told_to_use_the_labels():
    from types import SimpleNamespace as NS
    assert "never work out a day yourself" in PERSONA
    find = next(t for t in tools_for(NS(of=lambda k: [], calendar=True, weather_entity="")) if t["name"] == "calendar_find")
    assert "past" in find["input_schema"]["properties"]
