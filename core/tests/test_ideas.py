import asyncio
import json
import time
import pytest
from types import SimpleNamespace as NS
from sterling.home import FakeHome, Device
from sterling.memory import Memory
from sterling.hub import Hub, Client
from sterling.ideas import COUNT, FRESH_FOR
from sterling.upgrades import Upgrades
from sterling.costs import usd
from helpers import settings, FakeWS, FakeClaude as ChatClaude, resp, text as words, tool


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


def repeats(*numbers):
    """Claude's answer to the last check: which ideas are repeats."""
    return NS(stop_reason="end_turn", content=[NS(type="text", text=json.dumps({"repeats": numbers}))], usage=NS(input_tokens=50, output_tokens=5))


RAIN = "When the forecast has rain within two hours, show a small line above the clock, and hide it again once the shower has passed over."
BINS = "On Tuesday evenings mention whether recycling or general waste goes out, taken from his calendar, and stay silent every other week."
LAMP = "Keep each colour chosen for the lamp with its time, then list them in a phone panel where tapping an entry sets that colour again."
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
async def test_ideas_and_their_check_use_deep_think_and_leave_the_button_alone(tmp_path):
    hub = make(tmp_path, reply(IDEAS), repeats())
    hub.upgrades.reject("Rain warning", "x", time.time())
    assert (await hub.ideas.generate()).ok
    assert [c["model"] for c in hub.brain.client.calls] == [hub.s.deep_model] * 2
    assert all(c["output_config"]["effort"] == hub.s.deep_effort for c in hub.brain.client.calls)
    assert hub.mem.usd_this_month() == pytest.approx(usd(hub.s.deep_model, reply([]).usage) + usd(hub.s.deep_model, repeats().usage))
    assert not hub.actions.deep() and hub.brain.model == hub.s.model and hub.snapshot()["deep"] is False


@pytest.mark.asyncio
async def test_asking_for_ideas_in_a_chat_thinks_them_up_in_deep_think(tmp_path):
    for kind, private in (("phone", False), ("phone", True), ("voice", False)):
        hub = make(tmp_path, auto=False)
        hub.brain.client = fake = ChatClaude([resp("tool_use", tool("upgrade_ideas", {"about": "the lamp"})), reply(IDEAS),
                                              resp("end_turn", words("There you are."))])
        c = Client(FakeWS(), kind); await hub.join(c)
        await hub.say(c, "any upgrade ideas?", private=private)
        first, thought, last = fake.calls
        assert [x["model"] for x in fake.calls] == [hub.s.model, hub.s.deep_model, hub.s.model]   # only the ideas
        assert "upgrade_ideas" in [t["name"] for t in first["tools"]]
        assert ("the lamp" in thought["messages"][0]["content"]) is not private    # a private chat's words stay in it
        told = last["messages"][-1]["content"][0]["content"]
        assert "3 new upgrade ideas" in told and ("Idea number 1" in told) is (kind == "phone")   # the room isn't told what they are
        assert len(hub.ideas.list()) == COUNT and not hub.mem.approvals() and not hub.actions.deep()


@pytest.mark.asyncio
async def test_nothing_new_in_a_chat_is_not_recorded_as_a_failure(tmp_path):
    hub = make(tmp_path, reply([]), RuntimeError("down"))
    hub.upgrades.reject("Rain warning", "x", time.time())
    r = await hub.brain._tool("upgrade_ideas", {})
    assert r.ok and "nothing new" in r.reply
    assert not (await hub.brain._tool("upgrade_ideas", {})).ok


@pytest.mark.asyncio
async def test_asking_for_an_idea_makes_exactly_one_approval(tmp_path):
    hub = make(tmp_path, reply(IDEAS))
    hub.actions.self_upgrades("tap")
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
    assert [t["text"] for t in phone.ws.of("toast")] == ["In your approvals", "That idea has gone."]
    await hub.handle(phone, {"t": "idea", "id": hub.ideas.list()[0]["id"], "action": "propose"})     # much the same title
    assert len(hub.mem.approvals()) == 2 and 'already a similar one: "Idea number 1"' in phone.ws.of("toast")[-1]["text"]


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
    fresh = [{**idea(t), "details": d} for t, d in (("Fresh idea one", RAIN), ("Fresh idea two", BINS))]
    hub = make(tmp_path, reply(IDEAS), reply(fresh), repeats())
    await hub.ideas.generate()
    hub.ideas.dismiss(hub.ideas.list()[0]["id"])
    await hub.ideas.generate()
    assert [i["title"] for i in hub.ideas.list()] == ["Fresh idea one", "Fresh idea two"]   # a new batch replaces the old one
    facts = hub.brain.client.calls[1]["messages"][0]["content"]
    assert '"Idea number 1" was an idea George removed' in facts and "Idea number 2 (suggested before)" in facts


@pytest.mark.asyncio
async def test_repeats_of_existing_upgrades_are_dropped(tmp_path):
    ideas = [{**idea("Rain warnings on the wall"), "details": RAIN},            # rejected, in much the same words
             {**idea("Tell George about rubbish day"), "details": BINS},        # done, in other words: Claude's check
             {**idea("Show the lamp's colour history"), "details": LAMP}]
    hub = make(tmp_path, reply(ideas), repeats(1))
    hub.upgrades.reject("Rain warning", "x", time.time())
    old = hub.upgrades.queue("Bin collection reminders", "Say which bin goes out."); old.update(status="done"); hub.upgrades.save(old)
    broken = hub.upgrades.queue("Lamp history", "x"); broken.update(status="failed", reason="tests failed"); hub.upgrades.save(broken)
    hub.actions.asker = ("phone", True, False)
    hub.actions.request_change("Secret button", "x")
    for n in range(10):                                                         # more than the inbox lists
        hub.upgrades.queue(f"Filler{n}", "x")
    r = await hub.ideas.generate()
    assert r.ok and r.reply == "1 new upgrade idea in your inbox."
    assert [i["title"] for i in hub.ideas.list()] == ["Show the lamp's colour history"]
    facts, check = (c["messages"][0]["content"] for c in hub.brain.client.calls)
    for text in (facts.split("Do not suggest")[1], check):
        assert '"Rain warning" was rejected' in text and '"Bin collection reminders" is done and live: Say which bin' in text
        assert "Lamp history" not in text and "Secret" not in text
    assert "Lamp history (failed): tests failed" in facts and "Rain warnings on the wall" not in check


@pytest.mark.asyncio
async def test_nothing_new_is_said_and_not_padded(tmp_path):
    one = [{**idea("Rain warnings on the wall"), "details": RAIN}]
    hub = make(tmp_path, reply(one), reply([]), reply([{**idea("Umbrella nudge"), "details": BINS}]), RuntimeError("down"))
    hub.upgrades.reject("Rain warning", "x", time.time())
    for _ in range(2):                                  # a repeat, then Claude having nothing to add
        r = await hub.ideas.generate()
        assert not r.ok and "nothing new" in r.reply and hub.ideas.list() == []
    now = time.time()
    assert not hub.ideas.stale(now + 2 * 3600) and hub.ideas.stale(now + FRESH_FOR + 60)
    assert not (await hub.ideas.generate()).ok and hub.ideas.list() == []       # the check failed: nothing unchecked is shown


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




# ---------- the job record: what the screens and Claude go by ----------
class Hangs:
    """A Claude that never answers."""
    messages = property(lambda self: self)
    async def create(self, **kw): await asyncio.Event().wait()


async def screens(hub):
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    return phone, wall


@pytest.mark.asyncio
@pytest.mark.parametrize("claude, why", [(FakeClaude(RuntimeError("down")), "The request to Claude failed"), (Hangs(), "It took longer than")])
async def test_a_run_that_breaks_or_hangs_clears_the_sign_and_says_why_on_both_screens(tmp_path, monkeypatch, claude, why):
    monkeypatch.setattr("sterling.ideas.TIME_LIMIT", 0.05)
    hub = make(tmp_path, auto=False)
    hub.brain.client = claude
    phone, wall = await screens(hub)
    await hub.handle(phone, {"t": "ideas"})
    for c in (phone, wall):
        assert c.ws.of("state")[-1]["ideas_job"]["state"] == "running"
    assert "thinking some up now" in hub.actions.snapshot()
    await asyncio.gather(*hub._tasks)
    for c in (phone, wall):
        s = c.ws.of("state")[-1]
        assert s["ideas_job"]["state"] == "failed" and s["ideas_job"]["error"].startswith(why) and s["ideas_busy"] is False
    assert f"failed 0 min ago: {why}" in hub.actions.snapshot()
    hub.brain.client = FakeClaude(reply(IDEAS))                 # and he can have another go
    assert (await hub.brain._tool("upgrade_ideas", {})).ok
    assert hub.ideas.job()["state"] == "finished" and hub.ideas.job()["error"] == "" and "last run finished" in hub.actions.snapshot()


@pytest.mark.asyncio
async def test_a_run_cut_off_by_a_restart_is_reset(tmp_path):
    s, db = settings(anthropic_key="x", ideas_auto=False), tmp_path / "s.db"
    start = lambda: Hub(s, FakeHome(s, [POD]), Memory(db), upgrades=Upgrades(tmp_path / "upgrades"))
    hub = start()
    assert hub.ideas.job()["state"] == "idle"
    hub.brain.client = Hangs()
    hub.think_up_ideas()
    await asyncio.sleep(0)
    assert hub.ideas.busy
    again = start()                                             # the old one never got to say it had ended
    assert not again.ideas.busy
    for c in await screens(again):
        job = c.ws.of("state")[-1]["ideas_job"]
        assert job["state"] == "failed" and "restarted" in job["error"] and job["started"]
    for t in hub._tasks:
        t.cancel()


@pytest.mark.asyncio
async def test_stopping_the_chat_that_asked_ends_the_run(tmp_path):
    hub = make(tmp_path, auto=False)
    hub.brain.client = Hangs()
    task = asyncio.create_task(hub.ideas.ask())
    await asyncio.sleep(0.01)
    assert hub.ideas.busy
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert hub.ideas.job()["state"] == "failed" and "stopped" in hub.ideas.job()["error"]


@pytest.mark.asyncio
async def test_a_screen_that_missed_the_end_is_put_right_when_it_checks(tmp_path):
    hub = make(tmp_path, reply(IDEAS), auto=False)
    for c in await screens(hub):
        seen = json.loads(json.dumps(c.ws.of("state")[-1]["ideas_job"]))
        before = len(c.ws.of("state"))
        await hub.handle(c, {"t": "ideas_job", "seen": seen})
        assert len(c.ws.of("state")) == before                  # nothing has changed: nothing sent
        await hub.handle(c, {"t": "ideas_job", "seen": {**seen, "state": "running"}})
        assert len(c.ws.of("state")) == before + 1 and c.ws.of("state")[-1]["ideas_job"]["state"] == "idle"
    await hub.tick()
    await hub.ideas.generate()                                  # asked for in a chat, say: the next tick tells the screens
    await hub.tick()
    assert c.ws.of("state")[-1]["ideas_job"]["state"] == "finished"


@pytest.mark.asyncio
async def test_the_self_check_says_how_ideas_are_going(tmp_path):
    hub = make(tmp_path, RuntimeError("down"), auto=False)
    class Host:
        available = True
        async def ask(self, op, **a):
            return {"ok": True, "services": {}, "settings": {}, "machine": dict(disk_free_gb=1, memory_free_gb=1, load=0, up_hours=1)}
    hub.actions.host = Host()
    assert "Upgrade ideas: not running." in (await hub.actions.system_status()).reply
    await hub.ideas.generate()
    assert "The last run failed 0 min ago: The request to Claude failed (RuntimeError)." in (await hub.actions.system_status()).reply


def test_both_screens_go_by_the_record_and_show_a_failure():
    web = settings().web_dir
    fmt = (web / "shared/fmt.js").read_text()
    assert "Couldn't finish thinking up ideas, try again" in fmt and 't: "ideas_job", seen:' in fmt
    for page, box in (("phone/phone.js", "phone/sheets.js"), ("wall/wall.js", "wall/dash.js")):
        src = (web / box).read_text()
        assert "checkIdeas(send" in (web / page).read_text()
        assert 'job.state === "running"' in src and "IDEAS_FAILED}" in src and "esc(job.error)" in src and "ideas_busy" not in src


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
