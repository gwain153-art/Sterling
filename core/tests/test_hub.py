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
async def test_weather_panels_get_home_assistants_forecast_and_keep_it_if_a_refresh_fails():
    hub = make()
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    await hub.refresh_feeds()
    st = wall.ws.of("state")[-1]
    assert st["room"]["weather"] == "cloudy, 8°C"
    assert st["forecast"] == hub.home.demo_forecast and st["forecast"][0]["condition"] == "rainy"
    async def broken():
        raise RuntimeError("HA timed out")
    hub.home.forecast = broken
    await hub.refresh_feeds()
    assert hub.snapshot()["forecast"] == st["forecast"]   # the last good forecast stays up
    hub.home.room.weather_entity = ""                       # no weather in Home Assistant: no panel
    assert hub.snapshot()["forecast"] == []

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
async def test_commands_for_missing_devices_go_to_claude_and_into_the_inbox():
    hub = make()
    lamp = hub.home.room.of("light")[0]
    hub.home.room.devices = [d for d in hub.home.room.devices if d.kind != "light"]
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "lights off")
    text = phone.ws.of("msg")[-1]["text"]
    assert "no Claude key" in text                  # Claude's lane, not a canned "can't do that yet"
    assert lamp.on is True and hub.home.calls == []
    assert [m["text"] for m in phone.ws.of("state")[-1]["missed"]] == ["lights off"]
    await hub.say(phone, "lights off", private=True)  # private chats stay out of the inbox
    await hub.say(phone, "pause")                     # connected things still work, and aren't logged
    assert len(hub.mem.missed()) == 1


@pytest.mark.asyncio
async def test_bare_stop_only_pauses_when_something_is_playing():
    hub = make()
    pod = hub.home.room.of("media")[0]
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    pod.playing = False
    await hub.say(phone, "stop")
    assert hub.home.calls == [] and "no Claude key" in phone.ws.of("msg")[-1]["text"]
    pod.playing = True
    await hub.say(phone, "stop")
    assert pod.playing is False and "Fast lane" in phone.ws.of("msg")[-1]["chips"]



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
    assert not wall.ws.of("msg") and hub.mem.recent(5) == []  # a tap isn't a message: no chat, no phrase
    await hub.handle(wall, {"t": "device", "id": "light.gone", "action": "toggle"})
    assert "isn't connected" in wall.ws.of("msg")[-1]["text"] and len(hub.home.calls) == 1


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
    for say in ("pause", "play", "stop", "stop music", "play"):
        await hub.say(c, say)
        replies.append(c.ws.of("msg")[-1])
        assert "Fast lane" in replies[-1]["chips"]
    assert replies[0]["text"] == replies[2]["text"] == replies[3]["text"] == "Paused Bedroom homepod."
    assert replies[1]["text"] == replies[4]["text"] == "Playing on Bedroom homepod."
    assert [a for _, _, a in hub.home.calls] == ["pause", "play", "pause", "pause", "play"]
    assert [m["text"] for m in wall.ws.of("music")] == ["Paused Bedroom homepod", "Playing Bedroom homepod"] + ["Paused Bedroom homepod"] * 2 + ["Playing Bedroom homepod"]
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
    assert voice.ws.of("msg")[-1] == {"t": "msg", "role": "sterling", "text": "Demo lamp off.", "chips": ["Fast lane", "Home Assistant", "Demo lamp"], "speak": True, "chat": 0, "typed": False, "quick": True}
    said = wall.ws.of("msg")
    assert said[0] == {"t": "msg", "role": "user", "text": "lights off", "chat": 0, "typed": False}   # the default Hey Sterling chat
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


@pytest.mark.asyncio
async def test_mute_and_unmute_the_jabra_mic():
    hub = make()
    wall, phone = Client(FakeWS(), "wall"), Client(FakeWS(), "phone")
    await hub.join(wall); await hub.join(phone)
    assert wall.ws.of("state")[-1]["jabra"] == {"on": False, "muted": False}  # no voice service: no button
    await hub.say(phone, "mute jabra")
    assert "isn't connected" in phone.ws.of("msg")[-1]["text"] and not hub.actions.jabra_muted()
    voice = Client(FakeWS(), "voice"); await hub.join(voice)
    assert voice.ws.of("mic") == [{"t": "mic", "muted": False}]
    await hub.say(voice, "Mute the Jabra mic.")   # by voice, through the fast lane
    assert voice.ws.of("mic")[-1] == {"t": "mic", "muted": True} and hub.actions.jabra_muted()
    assert voice.ws.of("msg")[-1]["text"].startswith("Jabra mic muted.") and voice.ws.of("msg")[-1]["speak"] is True
    assert wall.ws.of("state")[-1]["jabra"] == {"on": True, "muted": True}
    hub.drop(voice)   # the voice service restarts: the mute is sent again
    voice = Client(FakeWS(), "voice"); await hub.join(voice)
    assert voice.ws.of("mic") == [{"t": "mic", "muted": True}]
    await hub.handle(wall, {"t": "jabra", "muted": False})   # the wall's button
    assert voice.ws.of("mic")[-1] == {"t": "mic", "muted": False} and not hub.actions.jabra_muted()
    assert wall.ws.of("state")[-1]["jabra"] == {"on": True, "muted": False}
    await hub.handle(voice, {"t": "jabra", "muted": True})   # only the screens have the button
    assert not hub.actions.jabra_muted()


@pytest.mark.asyncio
async def test_voice_volume_is_separate_from_the_music_and_lasts_through_restarts():
    hub = make()
    wall, phone = Client(FakeWS(), "wall"), Client(FakeWS(), "phone")
    await hub.join(wall); await hub.join(phone)
    speaker = hub.actions.music_speaker()
    assert wall.ws.of("state")[-1]["volume"] == {"music": speaker.id, "voice": 100}
    music_before = speaker.volume
    await hub.say(phone, "voice volume 40")             # by chat, through the fast lane, no voice service yet
    assert phone.ws.of("msg")[-1]["text"] == "Voice volume 40%." and hub.actions.voice_volume() == 40
    assert speaker.volume == music_before and not any(c[0] == "set_volume" for c in hub.home.calls)
    voice = Client(FakeWS(), "voice"); await hub.join(voice)   # the voice service (re)starts: it gets the level
    assert voice.ws.of("voice_volume") == [{"t": "voice_volume", "percent": 40}]
    await hub.say(voice, "Set your voice volume to 25%.")
    assert voice.ws.of("voice_volume")[-1] == {"t": "voice_volume", "percent": 25}
    await hub.handle(wall, {"t": "volume", "which": "voice", "percent": 70})   # the wall's voice slider
    assert voice.ws.of("voice_volume")[-1]["percent"] == 70 and wall.ws.of("state")[-1]["volume"]["voice"] == 70
    assert wall.ws.of("msg")[-1]["speak"] is False and not voice.ws.of("speak")   # a slider is never spoken
    await hub.handle(phone, {"t": "volume", "which": "music", "percent": 35})  # the music slider: the speaker only
    assert ("set_volume", speaker.id, 35) in hub.home.calls and hub.actions.voice_volume() == 70
    await hub.handle(voice, {"t": "volume", "which": "voice", "percent": 5})   # only the screens have sliders
    assert hub.actions.voice_volume() == 70
    assert "voice volume: 70%" in hub.actions.snapshot()


def test_voice_volume_phrases():
    from sterling.fastlane import Intent, parse
    for said in ("voice volume 40", "Sterling's voice volume to 40%", "set your voice volume to 40 percent"):
        assert parse(said) == Intent("voice_volume", {"percent": 40}), said
    assert parse("volume 40") is None and parse("voice volume up") is None


def test_jabra_tool_only_when_the_voice_service_is_connected():
    from sterling.brain import tools_for
    hub = make()
    assert "mute_jabra" not in [t["name"] for t in tools_for(hub.home.room)]
    assert {"mute_jabra", "set_voice_volume"} <= {t["name"] for t in tools_for(hub.home.room, jabra=True)}
    assert "Jabra" not in hub.actions.snapshot()
    hub.clients.append(Client(FakeWS(), "voice"))
    assert "Jabra speakerphone mic: on." in hub.actions.snapshot()


@pytest.mark.asyncio
async def test_tile_buttons_are_never_spoken():
    """Pressing volume (or any tile) shows the result on screen; Sterling doesn't say it out loud."""
    from sterling.home import Device
    hub = make()
    hub.home.room.devices = [Device("media.bedroom", "media", "Soundbar", playing=True, volume=0.5)]
    wall, voice = Client(FakeWS(), "wall"), Client(FakeWS(), "voice")
    await hub.join(wall)
    await hub.handle(wall, {"t": "device", "id": "media.bedroom", "action": "volume_up"})
    assert not wall.ws.of("msg")  # nothing to speak, nothing in the chat
    await hub.join(voice)
    await hub.handle(wall, {"t": "device", "id": "media.bedroom", "action": "volume_down"})
    assert not wall.ws.of("msg") and not voice.ws.of("speak") and not voice.ws.of("msg")
    assert wall.ws.of("music")[-1]["text"] == "Volume down on Soundbar"  # the wall still shows it
    await hub.say(wall, "lights off")  # typed or spoken requests are still answered aloud
    assert voice.ws.of("speak")


@pytest.mark.asyncio
async def test_music_slider_shows_new_volume_at_once():
    """The slider mustn't jump back: the state sent after a volume change already carries the new level."""
    from sterling.home import Device
    hub = make()
    hub.home.room.devices = [Device("media.sb", "media", "Soundbar", playing=False, volume=66)]
    async def slow_ha(entity, percent):  # Home Assistant takes the call but reports the new level later
        hub.home.calls.append(("set_volume", entity, percent))
    hub.home.set_volume = slow_ha
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    await hub.handle(wall, {"t": "volume", "which": "music", "percent": 40})
    assert ("set_volume", "media.sb", 40) in hub.home.calls
    sb = [d for d in wall.ws.of("state")[-1]["room"]["devices"] if d["id"] == "media.sb"][0]
    assert sb["volume"] == 40 and not wall.ws.of("msg") and hub.mem.recent(5) == []  # no "Soundbar volume 40%" phrase


@pytest.mark.asyncio
async def test_skip_button_skips_the_soundbar_like_saying_next():
    from sterling.home import Device
    hub = make()
    hub.home.room.devices = [Device("media.tv", "media", "TV", playing=True, volume=20),
                             Device("media.sb", "media", "Soundbar", playing=True, volume=50)]
    wall, phone, voice = Client(FakeWS(), "wall"), Client(FakeWS(), "phone"), Client(FakeWS(), "voice")
    await hub.join(wall); await hub.join(phone); await hub.join(voice)
    await hub.handle(wall, {"t": "skip"})
    assert hub.home.calls.count(("music", "media.sb", "next")) == 1
    assert not any(c[:2] == ("music", "media.tv") for c in hub.home.calls)   # only the Soundbar
    assert not wall.ws.of("msg") and not voice.ws.of("speak") and hub.mem.recent(5) == []  # a button, not a message
    assert hub.actions.last_music["media.sb"][0] == "next"   # the same action as the music next command
    hub._skip_until = 0   # a second or two later
    await hub.handle(phone, {"t": "skip"})
    assert hub.home.calls.count(("music", "media.sb", "next")) == 2
    hub._skip_until = 0
    await hub.handle(voice, {"t": "skip"})   # only the screens have the button
    assert hub.home.calls.count(("music", "media.sb", "next")) == 2


@pytest.mark.asyncio
async def test_skip_button_skips_once_per_press_ignoring_repeats():
    import asyncio
    from sterling.home import Device
    hub = make()
    hub.home.room.devices = [Device("media.sb", "media", "Soundbar", playing=True, volume=50)]
    wall, phone = Client(FakeWS(), "wall"), Client(FakeWS(), "phone")
    await hub.join(wall); await hub.join(phone)
    nexts = lambda: hub.home.calls.count(("music", "media.sb", "next"))
    await hub.handle(wall, {"t": "skip"})
    await hub.handle(wall, {"t": "skip"})    # double-fired touch and click
    await hub.handle(phone, {"t": "skip"})   # or a tap queued on the phone, straight after
    assert nexts() == 1
    hub._skip_until = 0                      # the lock has passed: the next press skips again
    gate, music = asyncio.Event(), hub.home.music
    async def slow_music(*a, **k):
        await gate.wait()
        return await music(*a, **k)
    hub.home.music = slow_music
    first = asyncio.create_task(hub.handle(wall, {"t": "skip"}))
    await asyncio.sleep(0)
    await hub.handle(wall, {"t": "skip"})    # pressed again while the slow skip is still being sent
    gate.set(); await first
    assert nexts() == 2


@pytest.mark.asyncio
async def test_a_tap_that_fails_says_so_on_that_screen():
    from sterling.home import Device, HomeError
    hub = make()
    hub.home.room.devices = [Device("light.a", "light", "Desk lamp", on=True, brightness=50)]
    async def down(*a, **k):
        raise HomeError("down")
    hub.home.set_light = down
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.handle(phone, {"t": "device", "id": "light.a", "action": "toggle"})
    m = phone.ws.of("msg")[-1]
    assert m["role"] == "sterling" and m["speak"] is False and "couldn't" in m["text"]
    assert hub.mem.recent(5) == []


def test_music_failures_dont_blame_home_assistant():
    from sterling.actions import music_failure
    assert "limiting requests" in music_failure("media_player.media_play: ReadTimeout")
    assert "Spotify is busy or still reconnecting" in music_failure("music_assistant.play_media -> 500 Internal")
    assert "Home Assistant" not in music_failure("ReadTimeout") + music_failure("-> 500") + music_failure("down")


@pytest.mark.asyncio
async def test_a_crash_looping_or_stopped_service_is_reported_once():
    # Tailscale restarted about 5,700 times over six days and its status always read "Up 34 seconds".
    hub = make()
    told = []
    async def notify(text): told.append(text)
    hub._notify = notify
    answers = iter([
        {"ok": True, "services": {"voice": "Up 2 days", "remote access (tailscale)": "Up 10 seconds"}, "restarts": {"voice": 0, "remote access (tailscale)": 100}},
        {"ok": True, "services": {"voice": "Up 2 days", "remote access (tailscale)": "Up 5 seconds"}, "restarts": {"voice": 0, "remote access (tailscale)": 110}},
        {"ok": True, "services": {"voice": "Exited (1) 1 minute ago", "remote access (tailscale)": "Up 3 seconds"}, "restarts": {"voice": 0, "remote access (tailscale)": 121}},
        {"ok": True, "services": {"voice": "Up 1 minute", "remote access (tailscale)": "Up 9 minutes"}, "restarts": {"voice": 0, "remote access (tailscale)": 121}},
    ])
    class Host:
        available = True
        async def ask(self, op, **a): return next(answers)
    hub.actions.host = Host()
    for t in (1000, 1300):           # the second is too soon after the first: no look at all
        await hub.check_health(now=t)
    assert told == []                # the first look only learns the counts
    await hub.check_health(now=1700)
    assert len(told) == 1 and "tailscale) keeps restarting (10 times" in told[0]
    await hub.check_health(now=2400)   # still looping: not told again; the voice service has stopped: told
    assert len(told) == 2 and "voice isn't running (Exited (1)" in told[1]
    await hub.check_health(now=3100)   # both healthy again
    assert len(told) == 2 and hub._unhealthy == set()
