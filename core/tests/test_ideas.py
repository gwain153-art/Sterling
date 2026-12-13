import json
import time
import pytest
from types import SimpleNamespace as NS
from sterling.home import FakeHome, Device
from sterling.memory import Memory
from sterling.hub import Hub, Client
from sterling.ideas import COUNT, FRESH_FOR
from sterling.suggest import suggestions
from sterling.upgrades import Upgrades
from helpers import settings, FakeWS


class FakeClaude:
    def __init__(self, *replies): self.replies, self.calls = list(replies), []
    @property
    def messages(self): return self
    async def create(self, **kw):
        self.calls.append(kw)
        r = self.replies.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def reply(ideas, stop="end_turn"):
    text = json.dumps({"ideas": ideas})
    return NS(stop_reason=stop, content=[NS(type="text", text=text)], usage=NS(input_tokens=500, output_tokens=200))


def idea(title):
    return {"title": title, "why": f"It would make {title.lower()} quicker for George every day.",
            "details": f"Build {title.lower()} in the core and show it on the phone and the wall screen. "
                       "Add a tool for Claude and a test that asks for it and checks the reply."}


IDEAS = [idea(f"Idea number {n}") for n in range(1, 4)]
JUNK = [{"title": "Accept", "why": "x", "details": "x"}]
POD = Device("media_player.pod", "media", "Bedroom homepod", playing=False)


def make(tmp_path, *replies, key="x", devices=None, auto=True):
    s = settings(anthropic_key=key, ideas_auto=auto)
    hub = Hub(s, FakeHome(s, devices if devices is not None else [POD]), Memory(":memory:"),
              upgrades=Upgrades(tmp_path / "upgrades"))
    if key:
        hub.brain.client = FakeClaude(*replies)
    return hub


@pytest.mark.asyncio
async def test_generate_stores_ideas_from_facts_only(tmp_path):
    hub = make(tmp_path, reply(IDEAS))
    hub.mem.log("phone", "user", "dim the lamp")
    hub.mem.log("sterling", "sterling", "There's no light connected, so I can't do that.")
    hub.mem.log("phone", "user", "my secret thing", private=True)
    r = await hub.ideas.generate()
    assert r.ok and [i["title"] for i in hub.ideas.list()] == ["Idea number 1", "Idea number 2", "Idea number 3"]
    call = hub.brain.client.calls[0]
    assert call["output_config"]["format"]["type"] == "json_schema"
    facts = call["messages"][0]["content"]
    assert "Bedroom homepod (media)" in facts
    assert '"dim the lamp" -> Sterling' in facts       # what Sterling couldn't do is the main hint
    assert "my secret thing" not in facts              # private chats stay out
    assert "set_lights" not in facts and "request_change" not in facts  # only tools for connected devices
    assert hub.mem.tokens_this_month() == 700


@pytest.mark.asyncio
async def test_asking_for_an_idea_makes_exactly_one_approval(tmp_path):
    hub = make(tmp_path, reply(IDEAS))
    await hub.ideas.generate()
    first = hub.ideas.list()[0]
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.handle(phone, {"t": "idea", "id": first["id"], "action": "propose"})
    aps = hub.mem.approvals()
    assert len(aps) == 1 and aps[0]["title"] == "Upgrade: Idea number 1" and aps[0]["detail"] == first["details"]
    assert [i["title"] for i in hub.ideas.list()] == ["Idea number 2", "Idea number 3"]
    assert not list((tmp_path / "upgrades").glob("*.json"))   # nothing queued until the approval is approved
    await hub.handle(phone, {"t": "idea", "id": first["id"], "action": "propose"})
    assert len(hub.mem.approvals()) == 1                         # can't be proposed twice
    assert phone.ws.of("toast")[-1]["text"] == "That idea has gone."


@pytest.mark.asyncio
async def test_wall_cannot_touch_ideas(tmp_path):
    hub = make(tmp_path, reply(IDEAS))
    await hub.ideas.generate()
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    await hub.handle(wall, {"t": "idea", "id": hub.ideas.list()[0]["id"], "action": "propose"})
    await hub.handle(wall, {"t": "ideas"})
    assert not hub.mem.approvals() and len(hub.ideas.list()) == COUNT and len(hub.brain.client.calls) == 1


@pytest.mark.asyncio
async def test_dismissed_and_old_ideas_are_not_suggested_again(tmp_path):
    hub = make(tmp_path, reply(IDEAS), reply([idea("Fresh idea one"), idea("Fresh idea two")]))
    await hub.ideas.generate()
    hub.ideas.dismiss(hub.ideas.list()[0]["id"])
    await hub.ideas.generate()
    assert [i["title"] for i in hub.ideas.list()] == ["Fresh idea one", "Fresh idea two"]   # a new batch replaces the old one
    facts = hub.brain.client.calls[1]["messages"][0]["content"]
    assert "Idea number 1 (suggested before)" in facts and "Idea number 2 (suggested before)" in facts


@pytest.mark.asyncio
async def test_failures_leave_no_ideas_and_say_so(tmp_path):
    hub = make(tmp_path, reply(IDEAS, stop="max_tokens"), reply([]),   # two bad attempts
               RuntimeError("down"))
    for _ in range(2):
        r = await hub.ideas.generate()
        assert not r.ok and "couldn't" in r.reply
    assert hub.ideas.list() == [] and hub.ideas.busy is False and not hub.brain.client.replies


@pytest.mark.asyncio
async def test_junk_ideas_are_thrown_away_then_retried(tmp_path):
    hub = make(tmp_path, reply(JUNK + [idea("Only one good idea")]), reply(IDEAS))
    r = await hub.ideas.generate()
    assert r.ok and len(hub.brain.client.calls) == 2           # first answer had one good idea, so it retried
    titles = [i["title"] for i in hub.ideas.list()]
    assert titles == ["Idea number 1", "Idea number 2", "Idea number 3"] and "Accept" not in titles
    bad = make(tmp_path, reply(JUNK), reply(JUNK + JUNK))
    assert not (await bad.ideas.generate()).ok and bad.ideas.list() == []


@pytest.mark.asyncio
async def test_token_cap_and_no_claude(tmp_path):
    hub = make(tmp_path, reply(IDEAS))
    hub.mem.add_tokens(10**9)
    assert "limit" in (await hub.ideas.generate()).reply and not hub.brain.client.calls
    off = make(tmp_path, key="")
    assert not off.ideas.available and off.ideas.list() == [] and not off.ideas.stale()
    assert off.snapshot()["ideas_on"] is False


@pytest.mark.asyncio
async def test_phone_join_suggests_ideas_when_stale(tmp_path):
    hub = make(tmp_path, reply(IDEAS))
    phone = Client(FakeWS(), "phone")
    await hub.join(phone)
    assert phone.ws.of("state")[0]["ideas_busy"] is True
    for t in list(hub._tasks):
        await t
    assert len(hub.ideas.list()) == COUNT and phone.ws.of("state")[-1]["ideas_busy"] is False
    assert not hub.ideas.stale()
    assert hub.ideas.stale(now=time.time() + FRESH_FOR + 1)
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    assert len(hub.brain.client.calls) == 1   # the wall never triggers it


@pytest.mark.asyncio
async def test_ideas_are_not_thought_up_by_themselves_when_switched_off(tmp_path):
    hub = make(tmp_path, auto=False)
    phone = Client(FakeWS(), "phone")
    await hub.join(phone)
    assert phone.ws.of("state")[0]["ideas_busy"] is False and hub.brain.client.calls == []


def test_ideas_chip_only_without_approvals():
    room = NS(online=False, calendar=False, of=lambda k: [])
    import datetime as dt
    now = dt.datetime(2026, 12, 11, 10)
    labels = [c["label"] for c in suggestions(room, now, [], [], [], True, ideas=2)]
    assert "2 upgrade ideas" in labels
    labels = [c["label"] for c in suggestions(room, now, [], [{"id": 1, "title": "x"}], [], True, ideas=2)]
    assert "2 upgrade ideas" not in labels


def test_ideas_for_canned_answers_are_thrown_away():
    from sterling.ideas import good
    detail = "Build it in the core and show it on the phone and the wall screen, with a test that checks the reply carefully."
    assert good("Weather on the wall", "So you can see the rain coming before heading out.", detail)
    for bad in ("Add a fixed phrase for the weather", "Canned answer for the weather", "Answer the date without calling Claude"):
        assert not good(bad, "So you can see the rain coming before heading out.", detail)


def test_fast_lane_examples_really_work():
    from sterling.fastlane import EXAMPLES, parse
    for kind, phrases in EXAMPLES.items():
        for p in phrases:
            got = parse(p)
            assert got is not None and got.name == kind, p


@pytest.mark.asyncio
async def test_facts_cover_what_already_works_for_connected_things_only(tmp_path):
    hub = make(tmp_path)
    hub.mem.log("phone", "user", "play")
    facts = hub.ideas.facts()
    assert "play/pause" in facts and "Bedroom" in facts
    assert "Fixed phrases" not in facts and '"pause"' not in facts   # never feeds it fixed phrases to copy
    assert "Wall screen:" in facts and "went live" in facts and "min ago" in facts
