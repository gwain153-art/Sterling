"""What the full code review of 25 December 2026 found, one test for each thing that was wrong."""
import datetime as dt
import json
import shutil
import subprocess
import sys
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

import sterling.browser as browser
from sterling.actions import Actions
from sterling.brain import Brain
from sterling.fastlane import due_at
from sterling.home import Device, FakeHome, HomeError
from sterling.hub import DIM_TRIES, OFF_TRIES, Client, Hub
from sterling.main import LOCK_FOR, WRONG_PINS, Guesses, create_app
from sterling.memory import Memory
from sterling.memorypass import RETRY_MOST, MemoryPass
from sterling.privacy import looks_secret
from sterling.recall import Recall
from helpers import FakeClaude, FakeWS, resp, settings, text, tool
from test_gmail import MSGS, Google, connected, mime
from test_hub import make
from test_ideas import make as make_ideas
from test_recall import WordEmbedder, vault
from test_system import helper  # noqa: F401 (a fixture)
from test_upgrades import load_runner

NOW = dt.datetime(2026, 12, 25, 12, 0)   # a Friday
aio = pytest.mark.asyncio


# ---------- Claude ----------
@aio
async def test_the_first_message_of_a_chat_can_take_several_steps():
    s, mem = settings(anthropic_key="x"), Memory(":memory:")
    on = lambda i, v: resp("tool_use", tool("set_lights", {"on": v}, id=i))
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=FakeClaude([on("a", True), on("b", False), on("c", True), resp("end_turn", text("All done."))]))
    mem.log("phone", "user", "flash the lights")
    r = await b.respond("flash the lights")
    assert r.reply == "All done." and r.kind == "chat"


@aio
async def test_the_main_chat_is_offered_new_messages_from_other_chats(tmp_path, monkeypatch):
    import sterling.brain as brain
    monkeypatch.setattr(brain, "MIN_SCORE", 0.2)
    s, mem = settings(anthropic_key="x"), Memory(":memory:")
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=FakeClaude([]))
    b.recall = Recall(mem, WordEmbedder(), vault(tmp_path))
    mem.log("phone", "user", "my new warehouse job starts at seven", chat=mem.add_chat())
    mem.log("phone", "user", "what time does the warehouse job start")
    b.recall.sync()
    note = await b.relevant("what time does the warehouse job start")
    assert "starts at seven" in note and note.count("what time does the warehouse") == 0


# ---------- reminders ----------
@pytest.mark.parametrize("when,want", [
    ("8pm", (25, 20, 0)), ("20:00", (25, 20, 0)), ("at 6PM", (25, 18, 0)), ("Tomorrow at 9", (26, 9, 0)), ("tomorrow", (26, 9, 0)),
    ("tomorrow 9am", (26, 9, 0)), ("tonight at 9", (25, 21, 0)), ("today at 17:30", (25, 17, 30)), ("in 20 minutes", (25, 12, 20)),
    ("Sunday at 6pm", (27, 18, 0)), ("on Friday at 18:00", (25, 18, 0)), ("7:15am on Monday", (28, 7, 15)),
    ("2026-12-28T09:00", (28, 9, 0)), ("2026-12-28 18:30", (28, 18, 30)), ("2026-12-29", (29, 9, 0))])
def test_reminder_times_that_are_understood(when, want):
    d = dt.datetime.fromtimestamp(due_at(when, NOW))
    assert (d.day, d.hour, d.minute) == want


def test_a_weekday_already_past_today_means_next_week():
    d = dt.datetime.fromtimestamp(due_at("Friday at 9am", NOW))
    assert (d.month, d.day, d.hour) == (1, 1, 9)


@pytest.mark.parametrize("when", ["on 3 January at 9", "next Monday", "tonight", "Friday", "Friday at 6", "Friday 3 January at 9am", "soon", "today at 9am",
                                  "2026-12-25T09:00", "2026-13-40T09:00", "tomorrow evening", "at 25:00", "8pm on the 3rd"])
def test_a_time_not_fully_understood_is_never_guessed(when):
    assert due_at(when, NOW) is None


@aio
async def test_a_reminder_is_not_saved_without_the_time_he_gave():
    s, mem = settings(anthropic_key="x"), Memory(":memory:")
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=FakeClaude([]))
    r = await b._tool("add_reminder", {"text": "Ring the dentist", "when": "on 3 January at 9"})
    assert not r.ok and "YYYY-MM-DDTHH:MM" in r.reply and mem.reminders() == []
    assert (await b._tool("add_reminder", {"text": "Ring the dentist"})).ok and len(mem.reminders()) == 1   # no time asked for is fine


# ---------- email and approvals ----------
@aio
async def test_a_reply_shows_the_address_it_really_goes_to(tmp_path, monkeypatch):
    odd = json.loads(json.dumps(MSGS["m1"]))
    odd["payload"]["headers"].append({"name": "Reply-To", "value": "Smile Dental <someone@elsewhere.example>"})
    monkeypatch.setitem(MSGS, "m9", odd)
    g, google = connected(tmp_path)
    hub = make(); hub.actions.gmail = g
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    assert (await hub.actions.email_send("", "", "Friday works.", reply_to="m9")).ok
    a = hub.mem.approvals()[0]
    assert "someone@elsewhere.example" in a["title"] and "Careful" in a["detail"] and "hello@dentist.example" in a["detail"]
    await hub.approve(phone, a["id"], True)
    assert "someone@elsewhere.example" in mime(google.sent[0]["raw"])["To"]
    assert (await hub.actions.email_send("", "", "Friday works.", reply_to="m1")).ok
    a = hub.mem.approvals()[0]
    assert "hello@dentist.example" in a["title"] and "Careful" not in a["detail"]


@aio
async def test_an_approval_shows_all_of_what_it_does(tmp_path):
    g, _ = connected(tmp_path)
    hub = make(); hub.actions.gmail = g
    await hub.actions.email_send("dan@example.com", "Long", "x" * 9000 + "THE END")
    assert "THE END" in hub.mem.approvals()[0]["detail"]
    hub.actions.request_change("Something big", "y" * 9000)
    a = hub.mem.approvals()[1]
    assert len(a["detail"]) == 8000
    assert hub.actions.edit_upgrade(f"A{a['id']}", details="z" * 9000).ok   # reworded: still all of it
    a = hub.mem.approvals()[1]
    assert a["detail"] == hub.mem.resolve_approval(a["id"], True)["action"]["details"] == "z" * 8000


@aio
@pytest.mark.parametrize("problem,unsure", [(httpx.ConnectError("no route"), False), (httpx.ReadTimeout("slow"), True)])
async def test_an_email_that_didnt_send_goes_back_in_the_approvals(tmp_path, problem, unsure):
    class Down(Google):
        down = True

        def __call__(self, req):
            if self.down and req.url.path.endswith("/messages/send"):
                raise problem
            return super().__call__(req)
    g, google = connected(tmp_path, Down())
    hub = make(); hub.actions.gmail = g
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.actions.email_send("dan@example.com", "Pub", "8 is good.")
    aid = hub.mem.approvals()[0]["id"]
    await hub.approve(phone, aid, True)
    said = phone.ws.of("msg")[-1]["text"]
    assert "back in your approvals" in said and ("Sent folder" in said) is unsure
    assert [a["id"] for a in hub.mem.approvals()] == [aid] and google.sent == []
    google.down = False
    await hub.approve(phone, aid, True)
    assert len(google.sent) == 1 and hub.mem.approvals() == []


@aio
@pytest.mark.parametrize("answer", [httpx.ConnectError("down"), httpx.Response(200, text="<html>"), httpx.Response(502, text="<html>")])
async def test_google_being_down_is_said_plainly(tmp_path, answer):
    def broken(req):
        if isinstance(answer, Exception):
            raise answer
        return answer
    g, _ = connected(tmp_path, broken)
    hub = make(); hub.actions.gmail = g
    r = await hub.actions.email_search("is:unread")
    assert not r.ok and "Google" in r.reply


# ---------- what's paid for ----------
@aio
async def test_a_failing_memory_pass_waits_longer_each_time():
    s, mem = settings(anthropic_key="x"), Memory(":memory:")
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=FakeClaude([RuntimeError("no")] * 12))
    mp = MemoryPass(mem, b, s)
    mem._q("update messages set ts=? where id=?", (time.time() - 5000, mem.log("phone", "user", "I have a cat")))
    assert mp.due()
    waits = []
    for _ in range(8):
        await mp.run()
        assert not mp.due()
        waits.append(round(mp._retry_at - time.time()))
        assert mp.due(mp._retry_at + 1)
    assert waits[0] > 1000 and waits == sorted(waits) and waits[-1] <= RETRY_MOST


@aio
async def test_a_calendar_heads_up_comes_once_however_many_came_before():
    from test_proactive import js, make as make_proactive
    hub = make_proactive([js(say="Appointment soon.")] * 3)
    phone = Client(FakeWS(), "phone"); hub.clients.append(phone)
    hub.mem.set("events_told", json.dumps([f"Work {i:02d}|2026-12-01T09:00" for i in range(50)]))
    hub.home.room.calendar = True
    soon = (dt.datetime.now().astimezone() + dt.timedelta(minutes=10)).isoformat()

    async def events(*a, **k):
        return [{"summary": "Appointment", "start": soon, "end": soon, "all_day": False}]
    hub.home.events = events
    for _ in range(3):
        hub.proactive._cal_checked = 0
        await hub.proactive._calendar()
    assert len(hub.brain.client.calls) == 1 and len(phone.ws.of("proactive")) == 1


# ---------- secrets ----------
@pytest.mark.parametrize("t", ["The house alarm code is 7390", "Key safe code 4821", "gate code: 1234", "Safe combination 12-34-56", "4821 is the garage door code",
                               "Card 4111 1111 1111 1111", "order 12 4111 1111 1111 1111", "4111-1111-1111-1111 99"])
def test_codes_and_cards_are_never_remembered(t):
    assert looks_secret(t)


@pytest.mark.parametrize("t", ["He learned to write code in 2019", "Got error code 404 from the router", "His area code is 01747", "Started a new job at 7am in 2026",
                               "Lives at number 12 and drives 45 miles", "Works 37 hours over 4 days"])
def test_ordinary_numbers_still_are(t):
    assert not looks_secret(t)


# ---------- lights ----------
def two_lights(bad="light.a"):
    s = settings()
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    hub.night_override = False
    room = hub.home.room
    room.devices = [Device("light.a", "light", "Lamp A", on=True, brightness=80), Device("light.b", "light", "Lamp B", on=True, brightness=80)]
    real, tried = hub.home.set_light, []

    async def flaky(eid, *a, **k):
        tried.append(eid)
        if eid == bad:
            raise HomeError("no answer")
        return await real(eid, *a, **k)
    hub.home.set_light = flaky
    return hub, tried


@aio
async def test_one_dead_light_doesnt_keep_the_others_on_when_hes_out():
    hub, tried = two_lights()
    phone = Client(FakeWS(), "phone"); hub.clients.append(phone)
    hub.home.room.presence = "away"
    for t in (0, 600, 610, 620, 680):
        await hub.check_away(t)
    assert not hub.home.room.devices[1].on                 # the good one is off without waiting for the other
    for t in range(690, 1400, 10):
        await hub.check_away(t)
    assert tried.count("light.b") == 2 and tried.count("light.a") == DIM_TRIES + OFF_TRIES   # then the dead one is left alone
    said = phone.ws.of("proactive")
    assert len(said) == 1 and "Lamp B" in said[0]["text"] and "couldn't turn Lamp A off" in said[0]["text"]


@aio
async def test_one_dead_light_doesnt_keep_the_others_on_at_bedtime():
    hub, tried = two_lights()
    for d in hub.home.room.of("media"):
        d.playing = False
    night = dt.datetime(2026, 12, 18, 23, 0)
    hub.home.room.phone = {"sleep": False}; await hub.check_bed(night)
    hub.home.room.phone = {"sleep": True}; await hub.check_bed(night)
    await hub.check_bed(night + dt.timedelta(minutes=5))
    assert not hub.home.room.devices[1].on
    for i in range(1, 60):
        await hub.check_bed(night + dt.timedelta(minutes=5, seconds=10 * i))
    assert tried.count("light.a") == 1 + OFF_TRIES and hub._bed is None


@aio
@pytest.mark.parametrize("how", ["away", "bed"])
async def test_the_light_still_goes_off_if_home_assistant_is_down_for_a_few_minutes(how):
    hub, _ = two_lights()
    hub.home.room.devices = hub.home.room.devices[:1]
    lamp = hub.home.room.devices[0]
    async def back(eid, on, *a, **k): lamp.on = on
    night = dt.datetime(2026, 12, 18, 23, 0)
    if how == "away":
        hub.home.room.presence = "away"
        step = lambda sec: hub.check_away(sec)
        await step(0)
    else:
        for d in hub.home.room.of("media"):
            d.playing = False
        step = lambda sec: hub.check_bed(night + dt.timedelta(seconds=sec))
        hub.home.room.phone = {"sleep": False}; await step(0)
        hub.home.room.phone = {"sleep": True}
    for sec in range(600, 860, 10):
        await step(sec)
    assert lamp.on
    hub.home.set_light = back
    for sec in range(860, 1300, 10):
        await step(sec)
    assert not lamp.on


# ---------- who gets in ----------
def on_the_box(pin="4321"):
    app = create_app(settings(pin=pin), memory=Memory(":memory:"), background=False)
    return TestClient(app, client=("127.0.0.1", 50000), base_url="http://localhost:8000")


@pytest.mark.parametrize("headers,ok", [
    ({"host": "localhost:8000", "origin": "http://localhost:8000"}, True), ({"host": "127.0.0.1:8000", "origin": "http://127.0.0.1:8000"}, True),
    ({"host": "127.0.0.1:8000"}, True),   # the voice service: not a browser
    ({"host": "localhost:8000", "origin": "https://evil.example"}, False), ({"host": "localhost:8000", "origin": "null"}, False),
    ({"host": "localhost:8000", "origin": "http://localhost:3000"}, False),
    ({"host": "evil.example:8000", "origin": "http://evil.example:8000"}, False)])   # a name pointed at the box
def test_a_website_open_on_the_box_isnt_the_wall(headers, ok):
    for device in ("wall", "voice"):
        with on_the_box().websocket_connect(f"/ws?device={device}", headers=headers) as ws:
            assert ws.receive_json() == {"t": "auth", "ok": ok}


def test_guessing_the_pin_is_stopped():
    app = create_app(settings(pin="4321"), memory=Memory(":memory:"), background=False)
    get = lambda c, pin: c.get("/art/x", headers={"x-sterling-pin": pin}).status_code
    guesser, george = TestClient(app, client=("192.168.1.66", 1)), TestClient(app, client=("192.168.1.20", 1))
    for i in range(WRONG_PINS):
        assert get(guesser, str(1000 + i)) == 401
    assert get(guesser, "4321") == 401                    # locked out, and not told it was right
    for _ in range(50):
        assert get(george, "1111") == 401                 # an old PIN saved on his phone, tried over and over
    assert get(george, "4321") == 404                     # still gets in with the right one


def test_each_lock_out_is_longer():
    now = [0.0]
    g = Guesses(clock=lambda: now[0])
    def fill(): [g.wrong("fd00::1:%d" % i, str(i)) for i in range(WRONG_PINS)]   # one device with many addresses
    fill(); assert g.locked("fd00::9")
    now[0] = LOCK_FOR + 1; assert not g.locked("fd00::9")
    fill(); now[0] += LOCK_FOR + 1; assert g.locked("fd00::9")


# ---------- the browser ----------
@aio
async def test_a_page_cant_show_sterling_the_home_network_inside_itself(monkeypatch):
    monkeypatch.setattr(browser, "private_address", lambda host: host.startswith("192."))

    class Frame:
        def __init__(self, url, words): self.url, self.words = url, words
        async def evaluate(self, *a): return {"items": [], "text": self.words, "end": 0}
    page = SimpleNamespace(url="https://shop.example/", frames=[Frame("https://shop.example/", "Shoes"), Frame("http://192.168.1.1/status", "ROUTER"),
                                                                Frame("http://localhost:8000/wall", "DIARY"), Frame("about:srcdoc", "Advert")])
    _, words = await browser.Browser(SimpleNamespace(available=True), "")._scan(page)
    assert words == "Shoes\nAdvert"


# ---------- upgrades ----------
def test_a_timed_out_command_is_a_failure_not_a_crash(tmp_path, monkeypatch):
    r = load_runner(tmp_path, monkeypatch)
    out = r.run([sys.executable, "-c", "import sys,time; print('half done', flush=True); print('caf\\u00e9', file=sys.stderr, flush=True); time.sleep(20)"], timeout=2)
    assert out.returncode == 124 and "half done" in out.stdout and "timed out after 2s" in out.stderr


def test_unusual_file_names_dont_slip_past_the_guard(tmp_path, monkeypatch):
    r = load_runner(tmp_path, monkeypatch)
    if not shutil.which("git"):
        pytest.skip("no git here")
    g = lambda *a: r.git(*a, cwd=tmp_path)
    g("init", "-q"); (tmp_path / "deploy").mkdir(); (tmp_path / "deploy" / "café.sh").write_text("x")
    g("add", "-A")
    files = [f for f in g("diff", "--cached", "--name-only", "--no-renames", "-z", "4b825dc642cb6eb9a060e54bf8d69288fbee4904").split("\0") if f]
    assert files == ["deploy/café.sh"] and r.forbidden(files[0])


@pytest.mark.parametrize("looks,ok", [(["true 0"], True), (["true 0", "true 0", "true 1"], False), (["true 0", "false 0"], False), ([""], False)])
def test_a_voice_that_keeps_crashing_isnt_a_good_upgrade(tmp_path, monkeypatch, looks, ok):
    r = load_runner(tmp_path, monkeypatch)
    clock, left = [0.0], list(looks)

    def run(cmd, **k):
        if cmd[:2] == ["docker", "compose"]:
            return subprocess.CompletedProcess(cmd, 0, "abc\n", "")
        return subprocess.CompletedProcess(cmd, 0, (left.pop(0) if len(left) > 1 else left[0]) + "\n", "")
    monkeypatch.setattr(r, "run", run)
    monkeypatch.setattr(r, "now", lambda: clock[0])
    monkeypatch.setattr(r.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    assert r.steady(lambda t: None, ["sterling", "voice"]) is ok
    assert r.steady(lambda t: None, ["sterling"]) is True


def test_only_real_voices_can_be_chosen(helper):  # noqa: F811
    check = helper.SETTINGS["VOICE_NAME"][2]
    assert check("bf_emma") == "bf_emma" and check("bf_sarah") is None


@aio
async def test_ideas_that_came_to_nothing_arent_tried_again_at_once(tmp_path):
    ideas = make_ideas(tmp_path, [RuntimeError("down")]).ideas
    assert ideas.stale()
    assert not (await ideas.generate()).ok
    assert not ideas.stale() and ideas.stale(time.time() + 4000)
