"""Reading the calendar: each event comes with its real weekday, date and a label, and what's over is left out unless asked for."""
import datetime as dt

import pytest

from sterling.actions import fmt_cal
from sterling.brain import PERSONA, tools_for
from test_gmail import cal_hub
from test_private import WORD, join, make, say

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


def test_claude_is_told_to_use_the_labels():
    from types import SimpleNamespace as NS
    assert "never work out a day yourself" in PERSONA
    find = next(t for t in tools_for(NS(of=lambda k: [], calendar=True, weather_entity="")) if t["name"] == "calendar_find")
    assert "past" in find["input_schema"]["properties"]
