import asyncio
import pytest
from types import SimpleNamespace
from sterling.home import FakeHome
from sterling.memory import Memory
from sterling.hub import Hub, Client, is_night
from helpers import settings, FakeWS
import datetime as dt

def make(**kw):
    s = settings(**kw)
    return Hub(s, FakeHome(s), Memory(":memory:"))

@pytest.mark.asyncio
async def test_phone_chat_mirrors_silently_to_wall():
    hub = make()
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    await hub.say(phone, "lights to 25%")
    assert hub.home.room.of("light")[0].brightness == 25
    reply = [m for m in phone.ws.of("msg") if m["role"] == "sterling"][-1]
    assert reply["text"] == "Demo lamp at 25%." and reply["speak"] is False and "Fast lane" in reply["chips"]
    convo = wall.ws.of("convo")
    assert convo[-1] == {"t": "convo", "from": "phone", "q": "lights to 25%", "a": "Demo lamp at 25%."}
    assert not wall.ws.of("msg")  # the wall never speaks a phone chat
    assert wall.ws.of("route")[-1]["labels"] == ["Home Assistant", "Demo lamp"]

@pytest.mark.asyncio
async def test_private_mode_keeps_wall_out():
    hub = make()
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    await hub.say(phone, "pause", private=True)
    assert not wall.ws.of("convo") and not wall.ws.of("route")
    assert hub.home.room.of("media")[0].playing is False

@pytest.mark.asyncio
async def test_wall_voice_replies_are_spoken():
    hub = make()
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    await hub.say(wall, "lights off")
    assert wall.ws.of("msg")[-1]["speak"] is True

@pytest.mark.asyncio
async def test_claude_lane_in_demo_says_so():
    hub = make()
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "what should I cook tonight")
    assert "no Claude key" in phone.ws.of("msg")[-1]["text"]
    assert {"t": "mode", "mode": "thinking"} in phone.ws.sent

@pytest.mark.asyncio
async def test_heating_above_limit_needs_approval_then_runs():
    hub = make(heating_max=23.0)
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "set the heating to 26")
    rad = hub.home.room.of("heating")[0]
    assert rad.target == 20.0
    appr = hub.mem.approvals(); assert len(appr) == 1 and appr[0]["title"] == "Demo radiator to 26°"
    await hub.approve(phone, appr[0]["id"], True)
    assert rad.target == 26.0 and hub.mem.approvals() == []

@pytest.mark.asyncio
async def test_reminder_fires_once_and_notifies():
    hub = make()
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    hub.mem.add_reminder("charge the bike", 1.0)
    await hub.tick(); await hub.tick()
    assert len(phone.ws.of("reminder")) == 1
    assert hub.home.notifications == ["Reminder: charge the bike"]

@pytest.mark.asyncio
@pytest.mark.parametrize("said,what,expect", [
    ("remind me to stretch in 20 minutes", "stretch", lambda now: now + dt.timedelta(minutes=20)),
    ("remind me to call Sam at 6pm", "call sam", lambda now: (lambda t: t if t > now else t + dt.timedelta(days=1))(
        now.replace(hour=18, minute=0, second=0, microsecond=0))),
])
async def test_saved_reminder_reads_back_stored_time_everywhere(said, what, expect):
    from sterling.actions import fmt_due
    hub = make()
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    now = dt.datetime.now().astimezone()
    await hub.say(phone, said)
    rem = hub.mem.reminders()[-1]
    assert rem["text"] == what and abs(rem["due"] - expect(now).timestamp()) < 5  # stored what was asked
    when = fmt_due(rem["due"])
    assert when.startswith(dt.datetime.fromtimestamp(rem["due"]).strftime("%H:%M "))
    reply = [m for m in phone.ws.of("msg") if m["role"] == "sterling"][-1]["text"]
    assert reply == f"Saved: {what} at {when}."
    for c in (phone, wall):  # the same time text on the wall list and the phone inbox
        assert c.ws.of("state")[-1]["reminders"][-1]["when"] == when

@pytest.mark.asyncio
async def test_claude_add_reminder_tool_reads_back_parsed_time():
    from sterling.actions import fmt_due
    hub = make()
    r = await hub.brain._tool("add_reminder", {"text": "call Sam", "when": "at 6pm"})
    due = hub.mem.reminders()[-1]["due"]
    assert dt.datetime.fromtimestamp(due).strftime("%H:%M") == "18:00"
    assert r.reply == f"Saved: call Sam at {fmt_due(due)}." and r.reply.startswith("Saved: call Sam at 18:00 ")

def test_fmt_due_says_today_tomorrow_or_date():
    from sterling.actions import fmt_due
    now = dt.datetime.now().astimezone().replace(hour=12, minute=0, second=0, microsecond=0)
    assert fmt_due(now.replace(hour=18).timestamp()) == "18:00 today"
    assert fmt_due((now + dt.timedelta(days=1)).replace(hour=9).timestamp()) == "09:00 tomorrow"
    later = now + dt.timedelta(days=3)
    assert fmt_due(later.timestamp()) == f"12:00 {later:%a %d %b}"

@pytest.mark.asyncio
async def test_cold_alert_once_until_recovered():
    hub = make(alert_min_temp=15.0)
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    rad = hub.home.room.of("heating")[0]
    rad.current = 14.0
    await hub.tick(); await hub.tick()
    assert len(wall.ws.of("alert")) == 1 and wall.ws.of("alert")[0]["label"] == "Demo radiator"
    rad.current = 16.0; await hub.tick()
    rad.current = 14.0; await hub.tick()
    assert len(wall.ws.of("alert")) == 2

def test_night_window_crosses_midnight():
    assert is_night(dt.datetime(2026,1,1,23,0), "22:30", "07:00")
    assert is_night(dt.datetime(2026,1,1,3,0), "22:30", "07:00")
    assert not is_night(dt.datetime(2026,1,1,12,0), "22:30", "07:00")


@pytest.mark.asyncio
async def test_fast_lane_refuses_devices_that_are_not_connected():
    hub = make()
    lamp = hub.home.room.of("light")[0]
    hub.home.room.devices = [d for d in hub.home.room.devices if d.kind != "light"]
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "lights off")
    text = phone.ws.of("msg")[-1]["text"]
    assert "no light connected" in text and "Done" not in text
    assert lamp.on is True and hub.home.calls == []


@pytest.mark.asyncio
async def test_requests_for_unconnected_things_get_fixed_reply_and_go_in_inbox():
    hub = make()
    hub.home.room.devices = [d for d in hub.home.room.devices if d.kind != "light"]
    hub.home.room.calendar = False
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    await hub.say(phone, "lights on")
    await hub.say(phone, "what's next")
    replies = [m["text"] for m in phone.ws.of("msg") if m["role"] == "sterling"]
    assert replies == ["Sorry, I can't do that yet. There's no light connected.",
                       "Sorry, I can't do that yet. There's no calendar connected."]
    assert [c["a"] for c in wall.ws.of("convo") if "a" in c] == replies
    missed = phone.ws.of("state")[-1]["missed"]
    assert [m["text"] for m in missed] == ["what's next", "lights on"]  # newest first
    assert all(m["when"] for m in missed)
    assert hub.home.calls == [] and hub.home.notifications == []
    # connected things still work, and aren't logged
    await hub.say(phone, "pause")
    assert len(hub.mem.missed()) == 2
    # private chats stay out of the list
    await hub.say(phone, "lights off", private=True)
    assert len(hub.mem.missed()) == 2


def test_missed_list_keeps_only_newest_20():
    mem = Memory(":memory:")
    for i in range(25):
        mem.add_missed(f"request {i}")
    texts = [m["text"] for m in mem.missed()]
    assert len(texts) == 20 and texts[0] == "request 24" and texts[-1] == "request 5"


@pytest.mark.asyncio
async def test_tile_tap_acts_on_that_device_only():
    from sterling.home import Device
    hub = make()
    hub.home.room.devices = [Device("light.a", "light", "Desk lamp", on=True, brightness=50),
                             Device("light.b", "light", "Ceiling", on=True, brightness=80)]
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    await hub.handle(wall, {"t": "device", "id": "light.b", "action": "toggle"})
    assert hub.home.calls == [("light", "light.b", False, None)]
    assert wall.ws.of("msg")[-1]["text"] == "Ceiling off." and wall.ws.of("msg")[-1]["speak"] is True
    await hub.handle(wall, {"t": "device", "id": "light.gone", "action": "toggle"})
    assert "isn't connected" in wall.ws.of("msg")[-1]["text"] and len(hub.home.calls) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["phone", "wall"])
@pytest.mark.parametrize("phrase", ["what's the date", "what day is it"])
async def test_date_answers_instantly_from_server_clock(kind, phrase, monkeypatch):
    class Clock(dt.datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 11, 6, 48)
    monkeypatch.setattr("sterling.hub.dt.datetime", Clock)
    hub = make()
    c = Client(FakeWS(), kind); await hub.join(c)
    await hub.say(c, phrase)
    reply = c.ws.of("msg")[-1]
    assert reply["text"] == "It's Friday 11 December." and "Fast lane" in reply["chips"]
    assert reply["speak"] is (kind == "wall")
    assert {"t": "mode", "mode": "thinking"} not in c.ws.sent
    await hub.say(c, "what's the time")
    assert c.ws.of("msg")[-1]["text"] == "It's 06:48."


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["phone", "wall"])
async def test_play_pause_named_speaker_uses_fast_lane(kind):
    from sterling.home import Device
    hub = make()
    hub.home.room.devices = [Device("media.living", "media", "Living room", playing=True),
                             Device("media.bedroom", "media", "Bedroom HomePod", playing=False)]
    c = Client(FakeWS(), kind); await hub.join(c)
    await hub.say(c, "play  Bedroom homepod")
    reply = c.ws.of("msg")[-1]
    assert reply["text"] == "Playing on Bedroom HomePod." and "Fast lane" in reply["chips"]
    await hub.say(c, "pause bedroom HomePod")
    assert c.ws.of("msg")[-1]["text"] == "Paused Bedroom HomePod."
    assert hub.home.calls == [("music", "media.bedroom", "play"), ("music", "media.bedroom", "pause")]
    assert {"t": "mode", "mode": "thinking"} not in c.ws.sent
    await hub.say(c, "play kitchen speaker")
    assert "no Claude key" in c.ws.of("msg")[-1]["text"] and len(hub.home.calls) == 2


@pytest.mark.asyncio
async def test_music_caption_on_wall_only_when_it_worked():
    from sterling.home import Device, HomeError
    hub = make()
    hub.home.room.devices = [Device("media.bedroom", "media", "Bedroom homepod", playing=True)]
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    await hub.handle(wall, {"t": "device", "id": "media.bedroom", "action": "next"})  # tile tap
    await hub.say(wall, "pause bedroom homepod")  # fixed phrase
    await hub.say(phone, "play")  # from the phone, still captioned on the wall
    assert [m["text"] for m in wall.ws.of("music")] == [
        "Skipped track on Bedroom homepod", "Paused Bedroom homepod", "Playing Bedroom homepod"]
    assert not phone.ws.of("music")
    await hub.say(phone, "pause", private=True)  # private chats stay off the wall
    async def broken(entity, action):
        raise HomeError("down")
    hub.home.music = broken
    await hub.say(wall, "skip track")  # failed action: just the usual error reply
    assert "couldn't reach" in wall.ws.of("msg")[-1]["text"]
    hub.home.room.devices = []
    await hub.say(wall, "skip track")  # nothing connected
    await hub.handle(wall, {"t": "device", "id": "media.bedroom", "action": "next"})
    assert len(wall.ws.of("music")) == 3


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["phone", "wall"])
async def test_stop_phrases_pause_with_same_reply_and_caption(kind):
    from sterling.home import Device
    hub = make()
    hub.home.room.devices = [Device("media.bedroom", "media", "Bedroom homepod", playing=True)]
    c = Client(FakeWS(), kind); await hub.join(c)
    wall = c if kind == "wall" else Client(FakeWS(), "wall")
    if wall is not c:
        await hub.join(wall)
    replies = []
    for say in ("pause", "stop", "stop music", "play"):
        await hub.say(c, say)
        replies.append(c.ws.of("msg")[-1])
        assert "Fast lane" in replies[-1]["chips"]
    assert replies[0]["text"] == replies[1]["text"] == replies[2]["text"] == "Paused Bedroom homepod."
    assert replies[3]["text"] == "Playing on Bedroom homepod."
    assert [a for _, _, a in hub.home.calls] == ["pause", "pause", "pause", "play"]
    assert [m["text"] for m in wall.ws.of("music")] == ["Paused Bedroom homepod"] * 3 + ["Playing Bedroom homepod"]
    assert {"t": "mode", "mode": "thinking"} not in c.ws.sent


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["phone", "wall"])
async def test_volume_phrases_and_tile_buttons_reach_music_tool_with_caption(kind):
    from sterling.home import Device
    hub = make()
    hub.home.room.devices = [Device("media.bedroom", "media", "Bedroom homepod", playing=True)]
    c = Client(FakeWS(), kind); await hub.join(c)
    wall = c if kind == "wall" else Client(FakeWS(), "wall")
    if wall is not c:
        await hub.join(wall)
    await hub.say(c, "volume up")
    assert c.ws.of("msg")[-1]["text"] == "Volume up on Bedroom homepod." and "Fast lane" in c.ws.of("msg")[-1]["chips"]
    await hub.say(c, "Volume down, please")
    await hub.handle(c, {"t": "device", "id": "media.bedroom", "action": "volume_up"})  # tile button
    await hub.handle(c, {"t": "device", "id": "media.bedroom", "action": "volume_down"})
    assert hub.home.calls == [("music", "media.bedroom", a) for a in ("volume_up", "volume_down", "volume_up", "volume_down")]
    assert {"t": "mode", "mode": "thinking"} not in c.ws.sent  # no AI
    assert [m["text"] for m in wall.ws.of("music")] == [
        "Volume up on Bedroom homepod", "Volume down on Bedroom homepod"] * 2
    assert hub.home.room.of("media")[0].playing is True


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["phone", "wall"])
@pytest.mark.parametrize("phrase", ["what can you do", "What can you do in this room?", "what can you control"])
async def test_what_can_you_do_names_only_connected_things(kind, phrase):
    from sterling.home import Device
    hub = make()
    absent = [d.name for d in hub.home.room.devices if d.kind != "media"] + ["Living room"]
    hub.home.room.devices = [Device("media.bedroom", "media", "Bedroom HomePod")]
    hub.home.room.calendar = False
    c = Client(FakeWS(), kind); await hub.join(c)
    await hub.say(c, phrase)
    reply = c.ws.of("msg")[-1]
    assert reply["text"] == ("In this room I can play music on Bedroom HomePod and save reminders. "
                             "Lights, heating and calendar are not connected yet.")
    assert "Fast lane" in reply["chips"] and reply["speak"] is (kind == "wall")
    assert not any(name in reply["text"] for name in absent)
    assert {"t": "mode", "mode": "thinking"} not in c.ws.sent and hub.home.calls == []


@pytest.mark.asyncio
async def test_what_can_you_do_follows_the_live_devices():
    hub = make()
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "what can you do")
    text = phone.ws.of("msg")[-1]["text"]
    for d in hub.home.room.devices:
        assert d.name in text
    assert "not connected" not in text


@pytest.mark.asyncio
async def test_snapshot_lists_only_connected_things():
    hub = make()
    hub.home.room.devices = []; hub.home.room.calendar = False
    snap = hub.snapshot()
    assert snap["room"]["devices"] == []
    assert snap["nodes"]["tools"] == ["Claude", "Reminders", "Memory", "Claude Code"]
    assert [d["name"] for d in snap["nodes"]["devices"]] == ["Phone", "Wall screen"]
    assert "names" not in snap


def test_last_sent_label_wording():
    from sterling.actions import last_sent
    assert last_sent("pause", 1000.0, 1000.0 + 5 * 60 + 20) == "Last sent: pause, 5 min ago"
    assert last_sent("volume_up", 1000.0, 1030.0) == "Last sent: volume up, just now"


@pytest.mark.asyncio
async def test_speaker_tile_shows_last_command_sent_and_clears_after_idle_hour():
    from sterling.home import Device, HomeError
    hub = make()
    hub.home.room.devices = [Device("media.bedroom", "media", "Bedroom homepod", playing=True),
                             Device("light.desk", "light", "Desk lamp")]
    phone, wall = Client(FakeWS(), "phone"), Client(FakeWS(), "wall")
    await hub.join(phone); await hub.join(wall)
    tile = lambda c: next(d for d in c.ws.of("state")[-1]["room"]["devices"] if d["id"] == "media.bedroom")
    assert tile(phone)["last_sent"] == ""
    for say, word in (("pause", "pause"), ("play", "play"), ("skip track", "next"), ("volume up", "volume up")):
        await hub.say(phone, say)  # from chat
        assert tile(phone)["last_sent"] == tile(wall)["last_sent"] == f"Last sent: {word}, just now"
    await hub.handle(wall, {"t": "device", "id": "media.bedroom", "action": "previous"})  # tile tap
    assert tile(phone)["last_sent"] == tile(wall)["last_sent"] == "Last sent: previous, just now"
    assert all("last_sent" not in d for d in phone.ws.of("state")[-1]["room"]["devices"] if d["kind"] != "media")
    # a failed command doesn't change the label
    async def broken(entity, action):
        raise HomeError("down")
    real, hub.home.music = hub.home.music, broken
    await hub.say(phone, "pause")
    assert tile(phone)["last_sent"] == "Last sent: previous, just now"
    hub.home.music = real
    # the label ages, and the tick pushes it
    hub.actions.last_music["media.bedroom"] = ("previous", hub.actions.last_music["media.bedroom"][1] - 5 * 60)
    await hub.tick()
    assert tile(wall)["last_sent"] == "Last sent: previous, 5 min ago"
    # after an hour with no commands it clears, on both screens
    hub.actions.last_music["media.bedroom"] = ("previous", hub.actions.last_music["media.bedroom"][1] - 3600)
    await hub.tick()
    assert tile(phone)["last_sent"] == tile(wall)["last_sent"] == ""
    assert hub.actions.last_music == {}


# ---------- voice (the Jabra speakerphone service) ----------
@pytest.mark.asyncio
async def test_voice_question_shows_on_wall_and_voice_speaks_it():
    hub = make()
    wall, voice, phone = Client(FakeWS(), "wall"), Client(FakeWS(), "voice"), Client(FakeWS(), "phone")
    for c in (wall, voice, phone):
        await hub.join(c)
    await hub.say(voice, "lights off")
    assert hub.home.room.of("light")[0].on is False
    assert voice.ws.of("msg")[-1] == {"t": "msg", "role": "sterling", "text": "Demo lamp off.", "chips": ["Fast lane", "Home Assistant", "Demo lamp"], "speak": True}
    said = wall.ws.of("msg")
    assert said[0] == {"t": "msg", "role": "user", "text": "lights off"}
    assert said[-1]["text"] == "Demo lamp off." and said[-1]["speak"] is False  # the voice service speaks, not the browser
    assert wall.ws.of("route")[-1]["labels"] == ["Home Assistant", "Demo lamp"]
    assert not phone.ws.of("msg") and not phone.ws.of("convo")
    assert hub.mem.recent(2)[0]["role"] in ("user", "sterling")

@pytest.mark.asyncio
async def test_wall_typed_answer_is_spoken_by_voice_when_connected():
    hub = make()
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    await hub.say(wall, "lights off")
    assert wall.ws.of("msg")[-1]["speak"] is True  # no voice service: the browser speaks
    voice = Client(FakeWS(), "voice"); await hub.join(voice)
    await hub.say(wall, "lights on")
    assert wall.ws.of("msg")[-1]["speak"] is False
    assert voice.ws.of("speak") == [{"t": "speak", "text": "Demo lamp on."}]

@pytest.mark.asyncio
async def test_phone_chat_is_never_spoken_by_voice():
    hub = make()
    phone, voice = Client(FakeWS(), "phone"), Client(FakeWS(), "voice")
    await hub.join(phone); await hub.join(voice)
    await hub.say(phone, "lights off")
    assert not voice.ws.of("speak") and not voice.ws.of("msg")

@pytest.mark.asyncio
async def test_voice_never_proposes_upgrades():
    seen = []
    class Brain:
        available = True
        async def respond(self, text, from_george=True, **kw):
            seen.append(from_george)
            from sterling.actions import Result
            return Result("Certainly.", ["Claude"])
    s = settings()
    hub = Hub(s, FakeHome(s), Memory(":memory:"), Brain())
    voice, wall = Client(FakeWS(), "voice"), Client(FakeWS(), "wall")
    await hub.join(voice); await hub.join(wall)
    await hub.say(voice, "add a weather tile to the wall")
    await hub.say(wall, "add a weather tile to the wall")
    assert seen == [False, True]
    assert {"t": "mode", "mode": "thinking"} in wall.ws.sent

@pytest.mark.asyncio
async def test_voice_modes_reach_the_wall_and_orb_shows_voice():
    hub = make()
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    assert all(d["name"] != "Voice" for d in hub.nodes()["devices"])
    voice = Client(FakeWS(), "voice"); await hub.join(voice)
    assert any(d["name"] == "Voice" for d in wall.ws.of("state")[-1]["nodes"]["devices"])
    await hub.handle(voice, {"t": "mode", "mode": "listening"})
    await hub.handle(voice, {"t": "mode", "mode": "nonsense"})
    await hub.handle(wall, {"t": "mode", "mode": "listening"})  # only the voice service sets this
    assert [m["mode"] for m in wall.ws.of("mode")] == ["listening"]
    hub.drop(voice)
    await asyncio.sleep(0)
    assert all(d["name"] != "Voice" for d in wall.ws.of("state")[-1]["nodes"]["devices"])
