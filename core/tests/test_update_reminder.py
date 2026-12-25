"""Moving, rewording or re-filing a reminder in place (update_reminder)."""
import datetime as dt
import time
from types import SimpleNamespace

import pytest

from sterling.actions import fmt_due
from sterling.hub import Client
from helpers import FakeWS
from test_hub import make

aio = pytest.mark.asyncio


def change(hub, reminder, **args):
    return hub.brain._tool("update_reminder", {"reminder": reminder, **args})


@aio
async def test_moving_a_reminder_stores_the_new_date_and_time():
    hub = make()
    hub.mem.add_reminder("Buy screws", None); hub.mem.add_reminder("Call mum", time.time() + 600)
    r = await change(hub, "call mum", when="tomorrow at 9")
    due = dt.datetime.combine(dt.date.today() + dt.timedelta(days=1), dt.time(9)).timestamp()
    assert r.ok and r.changed and r.reply == "Saved: Call mum at 09:00 tomorrow."
    assert [(x["text"], x["due"]) for x in hub.mem.reminders()] == [("Call mum", due), ("Buy screws", None)]
    r = await change(hub, "2", when="in 20 minutes")      # by its number, and one that had no time
    x = next(x for x in hub.mem.reminders() if x["text"] == "Buy screws")
    assert abs(x["due"] - time.time() - 1200) < 5 and r.reply == f"Saved: Buy screws at {fmt_due(x['due'])}."


@aio
async def test_rewording_keeps_the_time():
    hub = make()
    due = time.time() + 600
    hub.mem.add_reminder("Call mum", due)
    r = await change(hub, "1", text="Call mum about Sunday.")
    assert r.ok and r.reply == f"Saved: Call mum about Sunday at {fmt_due(due)}."
    assert [(x["text"], x["due"]) for x in hub.mem.reminders()] == [("Call mum about Sunday", due)]


@aio
async def test_what_isnt_clear_changes_nothing():
    hub = make()
    hub.mem.add_reminder("Buy screws", None); hub.mem.add_reminder("Buy milk", time.time() + 600)
    before = hub.mem.reminders()
    r = await change(hub, "buy", when="tomorrow at 9", text="Buy bread")
    assert not r.ok and not r.changed and "Buy screws (no time set)" in r.reply and "Buy milk (" in r.reply
    for which, args in (("dentist", {"text": "x"}), ("5", {"text": "x"}), ("", {"text": "x"}), ("1", {}),
                        ("1", {"when": "soon", "text": "Buy bread"})):   # not even the wording, if the time can't be read
        r = await change(hub, which, **args)
        assert not r.ok and not r.changed
    assert hub.mem.reminders() == before


@aio
async def test_a_topic_keeps_it_to_his_phone_and_other_changes_leave_that_alone():
    hub = make()
    hub.mem.add_reminder("Ring them back", None)
    r = await change(hub, "ring", topic="health")
    assert r.ok and r.reply == "Saved: Ring them back. It comes up on his phone, not in the room."
    await change(hub, "ring", when="tomorrow at 9", text="Ring Alex back")
    assert [(x["text"], x["quiet"]) for x in hub.mem.reminders()] == [("Ring Alex back", 1)]
    hub.mem.add_reminder("Something else", None)
    hub.actions.asker = ("phone", True, False)            # new words from a private chat are private too
    await change(hub, "something", text="Something private")
    assert [x["text"] for x in hub.mem.reminders(include_private=False)] == ["Ring Alex back"]


@aio
async def test_a_moved_reminder_fires_once_at_the_new_time(monkeypatch):
    hub = make()
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    start = time.time()
    clock = SimpleNamespace(now=start)
    monkeypatch.setattr("sterling.memory.time", SimpleNamespace(time=lambda: clock.now))

    async def fired(at):
        clock.now = at
        await hub.tick(); await hub.tick()
        return len(phone.ws.of("reminder"))

    hub.mem.add_reminder("Charge the bike", start + 60)
    await change(hub, "bike", when="in 20 minutes")
    assert await fired(start + 120) == 0                  # the old time has gone by
    assert await fired(start + 1210) == 1
    await change(hub, "bike", text="Charge the e-bike")   # new words alone don't set it off again
    assert await fired(start + 1220) == 1
    await change(hub, "bike", when="in 40 minutes")       # already gone off: it does again, at its new time
    assert await fired(start + 1230) == 1
    assert await fired(start + 2410) == 2
    assert [m["text"] for m in phone.ws.of("reminder")] == ["Charge the bike", "Charge the e-bike"]
