"""The new look (order 29): his room in 3D, and the four views over it. How the pages behave is tested in a real browser
(e2e/run_look.py). This is the core's side of it: who may fetch the room, what moves a screen, what comes up beside an
answer, the controls up close, and the promises that can be read straight off the files."""
import json
import os
import re
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from sterling import config, fastlane
from sterling.brain import Turn
from sterling.home import Device, HomeAssistant
from sterling.hub import room_rev
from sterling.main import create_app
from sterling.memory import Memory
from helpers import fake_ha_handler, resp, settings, text
from test_private import WORD, join, make, say, sent, settle

REPO = Path(__file__).resolve().parents[2]
PIN = {"x-sterling-pin": "4321"}


def client(tmp_path, at="testclient", **kw):
    s = settings(**{"pin": "4321", "data_dir": tmp_path, **kw})
    return TestClient(create_app(s, memory=Memory(":memory:"), background=False), client=(at, 50000),
                      base_url="http://localhost:8000" if at == "127.0.0.1" else "http://testserver")


def furnish(tmp_path):
    """Stand-ins for the files of a room: the core only hands them out."""
    room = tmp_path / "room"
    room.mkdir(exist_ok=True)
    for name, body in (("room.json", b'{"height": 3}'), ("room.glb", b"glTF" + b"shape" * 3000), ("light_lamp.png", b"lamp"), ("light_rest.png", b"rest"), ("notes.txt", b"mine")):
        (room / name).write_bytes(body)
    return room


# ---------- the room's files ----------
def test_the_room_is_only_for_his_own_screens(tmp_path):
    furnish(tmp_path)
    away, box = client(tmp_path), client(tmp_path, at="127.0.0.1")
    for url in ("/room/room.json", "/room/room.glb", "/room/light_lamp.png", "/art/0123456789abcdef"):
        for device in ("phone", "wall", "voice", "tablet"):
            assert away.get(f"{url}?device={device}").status_code == 401
            assert away.get(f"{url}?device={device}", headers={"x-sterling-pin": "1234"}).status_code == 401
        assert away.get(f"{url}?token=4321&pin=4321").status_code == 401              # the PIN never goes in an address, which gets logged
        assert box.get(f"{url}?device=phone").status_code == 401                      # only the wall screen itself gets in without it
        assert box.get(f"{url}?device=wall", headers={"x-forwarded-for": "1.2.3.4"}).status_code == 401    # and not through a tunnel
    assert away.get("/room/room.json", headers=PIN).json() == {"height": 3}
    assert box.get("/room/room.json?device=wall").json() == {"height": 3}


def test_nothing_else_comes_out_of_that_folder(tmp_path):
    c = client(tmp_path)
    assert c.get("/room/room.json", headers=PIN).status_code == 404                   # no room yet, which is fine
    furnish(tmp_path)
    (tmp_path / "secret.json").write_text("{}")
    for name in ("notes.txt", "scan.glb", "..%2Fsecret.json", "%2e%2e/secret.json", "room.json.bak"):
        assert c.get(f"/room/{name}", headers=PIN).status_code == 404, name


def test_the_room_is_sent_small_and_only_when_it_has_changed(tmp_path):
    room, c = furnish(tmp_path), client(tmp_path)
    r = c.get("/room/room.glb", headers={**PIN, "accept-encoding": "gzip"})
    assert r.headers["content-encoding"] == "gzip" and int(r.headers["content-length"]) < 1000 and r.content == (room / "room.glb").read_bytes()
    assert "content-encoding" not in c.get("/room/light_lamp.png", headers={**PIN, "accept-encoding": "gzip"}).headers
    assert c.get("/room/room.glb", headers={**PIN, "accept-encoding": "identity"}).content == (room / "room.glb").read_bytes()
    again = {**PIN, "if-none-match": r.headers["etag"]}
    assert c.get("/room/room.glb", headers=again).status_code == 304
    (room / "room.glb").write_bytes(b"glTF moved")
    assert c.get("/room/room.glb", headers=again).content == b"glTF moved"


@pytest.mark.asyncio
async def test_the_screens_hear_when_his_room_changes(tmp_path):
    hub = make(tmp_path)
    wall, = await join(hub, "wall")
    assert wall.ws.of("state")[-1]["room_rev"] == ""                                  # no room: Sterling on a plain background
    hub.s.data_dir.mkdir(parents=True, exist_ok=True)
    room = furnish(hub.s.data_dir)
    await hub.tick(); await settle(hub)
    first = wall.ws.of("state")[-1]["room_rev"]
    assert first and first == room_rev(room)
    os.utime(room / "room.json", (1, 1))                                              # he moved the desk
    await hub.tick(); await settle(hub)
    assert wall.ws.of("state")[-1]["room_rev"] not in ("", first)


# ---------- the picture of what's playing ----------
def picture_home(picture, status=200, kind="image/jpeg", body=b"cover"):
    asked = []
    states = {"media_player.pod": {"state": "playing", "attributes": {"friendly_name": "Pod", "media_title": "Song", "entity_picture": picture}}}
    base = fake_ha_handler(states, {"bedroom": ["media_player.pod"]}, [])
    def handler(req):
        if req.url.path.startswith("/api/media_player_proxy"):
            asked.append(req)
            return httpx.Response(status, content=body, headers={"content-type": kind})
        return base(req)
    s = settings(ha_url="http://ha", ha_token="tok", area="bedroom")
    return HomeAssistant(s, httpx.AsyncClient(base_url="http://ha", headers={"Authorization": "Bearer tok"}, transport=httpx.MockTransport(handler))), states, asked


@pytest.mark.asyncio
async def test_the_cover_is_fetched_without_its_key_going_anywhere():
    home, states, asked = picture_home("/api/media_player_proxy/media_player.pod?token=SECRETKEY&cache=1")
    room = await home.refresh()
    name = room.devices[0].art
    assert re.fullmatch(r"[0-9a-f]{16}", name) and "SECRETKEY" not in json.dumps(room.to_dict())     # what the screens are sent
    assert await home.picture(name) == (b"cover", "image/jpeg") and asked[0].url.params["token"] == "SECRETKEY"
    assert await home.picture("0" * 16) is None and len(asked) == 1                   # only what's playing, by its name
    states["media_player.pod"]["state"] = "idle"
    assert (await home.refresh()).devices[0].art == "" and await home.picture(name) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [{"status": 404}, {"kind": "text/html"}, {"body": b"x" * 3_000_001}])
async def test_only_a_real_picture_is_passed_on(bad):
    home, _, _ = picture_home("/api/media_player_proxy/x?token=1", **bad)
    assert await home.picture((await home.refresh()).devices[0].art) is None


@pytest.mark.asyncio
async def test_a_cover_kept_on_another_site_is_fetched_without_home_assistants_token(monkeypatch):
    home, _, asked = picture_home("https://covers.example/a.jpg")
    seen = []
    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**kw, transport=httpx.MockTransport(
        lambda req: (seen.append(req), httpx.Response(200, content=b"cover", headers={"content-type": "image/png"}))[1])))
    assert await home.picture((await home.refresh()).devices[0].art) == (b"cover", "image/png")
    assert "authorization" not in seen[0].headers and "tok" not in str(seen[0].headers) and not asked


@pytest.mark.asyncio
@pytest.mark.parametrize("url, sends", [("http://192.0.2.1/admin", "a picture"), ("ftp://covers.example/a.jpg", "a picture"), ("https://covers.example/a.jpg", "elsewhere")])
async def test_a_stations_logo_cant_send_sterling_round_the_home_network(monkeypatch, url, sends):
    home, _, _ = picture_home(url)
    seen, real = [], httpx.AsyncClient
    reply = httpx.Response(200, content=b"cover", headers={"content-type": "image/png"}) if sends == "a picture" else httpx.Response(302, headers={"location": "http://192.0.2.1/admin"})
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(**kw, transport=httpx.MockTransport(lambda req: (seen.append(str(req.url)), reply)[1])))
    assert await home.picture((await home.refresh()).devices[0].art) is None
    assert not [u for u in seen if "192.0.2.1" in u]


@pytest.mark.asyncio
async def test_a_command_given_during_an_answer_says_so(tmp_path):
    """So the screen can leave the answer where it is. One he says out loud is its own conversation, and one on another
    screen has nothing to do with it."""
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    aside = lambda c: [m.get("aside", False) for m in c.ws.of("msg")[-2:]]
    await hub.say(wall, "lights off")
    assert aside(wall) == [False, False]
    hub.turns[0] = Turn(0, "wall", False)                                                # it's busy with a question typed at the wall
    await hub.say(wall, "lights on")
    assert aside(wall) == [True, True]
    await hub.say(voice, "lights off")
    assert aside(wall) == [False, False]
    await hub.say(phone, "lights on")
    assert aside(phone) == [False, False]


# ---------- "show me the music" ----------
@pytest.mark.parametrize("words", ["go to bed", "take me to bed", "open the window", "close the window", "put up the heating", "bring up the lights", "go to your room",
                                   "open the bedroom", "look at that", "show me", "show me my calendar"])
def test_words_that_arent_about_the_screen_go_to_claude(words):
    assert fastlane.parse(words) is None


PLACES = {"dash": "the dashboard", "calm": "the whole room", "music": "the music, on Demo speaker", "sterling": "Sterling's own controls"}


async def look_out(hub, *clients):
    for c in clients:
        await hub.handle(c, {"t": "here", "places": PLACES})


@pytest.mark.asyncio
@pytest.mark.parametrize("words, to", [("show me the music", "music"), ("dashboard", "dash"), ("back to the room", "calm"), ("go back to the room", "calm"), ("open your settings", "sterling"),
                                       ("open the music", "music"), ("bring up the dashboard please", "dash"), ("zoom in on the soundbar", "music")])
async def test_asked_out_loud_the_wall_moves_and_nothing_is_said(tmp_path, words, to):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await look_out(hub, phone, wall)
    await hub.say(voice, words)
    assert wall.ws.of("view") == [{"t": "view", "to": to}] and not phone.ws.of("view")
    assert [m["text"] for m in voice.ws.of("msg") if m["role"] == "sterling"] == [""]             # moving the screen is the reply
    assert hub.brain.client.calls == [] and hub.mem.missed() == []


@pytest.mark.asyncio
async def test_asked_on_his_phone_only_his_phone_moves(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await look_out(hub, phone, wall)
    await hub.say(phone, "show me the music")
    assert phone.ws.of("view") == [{"t": "view", "to": "music"}] and not wall.ws.of("view") and not voice.ws.of("speak")


@pytest.mark.asyncio
async def test_what_isnt_there_cant_be_shown(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    hub.brain.client.script = [resp("end_turn", text("There's no lamp on the screen, sir.")) for _ in range(2)]
    await hub.say(voice, "show me the music")                                         # this screen hasn't said it can show anything
    await look_out(hub, wall)
    await hub.say(voice, "show me the light")                                         # and it can't show that
    assert len(hub.brain.client.calls) == 2 and not wall.ws.of("view")                # so Claude answers, from what's really there
    names = lambda call: {t["name"]: t for t in call["tools"]}
    assert "show" not in names(hub.brain.client.calls[0])
    tool = names(hub.brain.client.calls[1])["show"]
    assert tool["input_schema"]["properties"]["what"]["enum"] == list(PLACES) and "the music, on Demo speaker" in tool["description"]
    r = await hub.go("light")
    assert not r.ok and "the dashboard" in r.reply


@pytest.mark.asyncio
async def test_claude_can_move_the_screen_and_need_say_nothing(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await look_out(hub, phone, wall)
    await say(hub, voice, "let me see what's playing", ("show", {"what": "music"}), reply="")
    assert wall.ws.of("view") == [{"t": "view", "to": "music"}] and voice.ws.of("msg")[-1]["text"] == ""
    # what it did is in the conversation, so the next thing he says makes sense, and nothing empty is ever sent to Claude
    heard = await say(hub, voice, "turn that up a bit")
    assert "Showed him this on the screen: the music, on Demo speaker." in heard
    for m in hub.brain.client.calls[-1]["messages"]:
        assert m["content"] and all(b.get("text", b.get("content", "x")) for b in m["content"] if isinstance(b, dict))
    await say(hub, voice, "show me and tell me", ("show", {"what": "music"}), reply="Morning Motivation, sir.")
    assert voice.ws.of("msg")[-1]["text"] == "Morning Motivation, sir."


@pytest.mark.asyncio
async def test_a_screens_list_of_places_is_kept_short(tmp_path):
    """It goes into the tool Claude is given, so one odd device name can't fill it."""
    hub = make(tmp_path)
    wall, = await join(hub, "wall")
    await hub.handle(wall, {"t": "here", "places": {f"id{i}": "x" * 500 for i in range(50)}})
    assert len(wall.places) == 20 and max(len(v) for v in wall.places.values()) == 60
    await hub.handle(wall, {"t": "here", "places": "nonsense"})
    assert wall.places == {}


# ---------- what he asked about, beside Sterling ----------
@pytest.mark.asyncio
async def test_what_comes_up_is_what_came_back(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    hub.home.demo_events = [{"summary": "Gym", "start": (day := hub.home.room.next_event_when), "end": "", "all_day": False, "location": "Leisure centre"}]
    await say(hub, voice, "what's on tomorrow", ("calendar", {"days": 3}), ("weather_forecast", {}), ("cancel_reminder", {"reminder": "no such thing"}))
    shown = wall.ws.of("shown")
    assert [m["card"]["kind"] for m in shown] == ["calendar", "weather"]              # and nothing for the one that failed
    assert shown[0]["card"]["items"] == [{"title": "Gym", "day": day, "all_day": False, "where": "Leisure centre"}]
    assert shown[1]["card"]["days"] == hub.home.demo_forecast and shown[1]["card"]["now"] == "cloudy, 8°C"
    assert not phone.ws.of("shown")
    await say(hub, voice, "play something", ("set_volume", {"percent": 20}))
    assert wall.ws.of("shown")[-1]["labels"][-1] == "Demo speaker" and wall.ws.of("shown")[-1]["card"] is None      # so the wall can turn to it


@pytest.mark.asyncio
async def test_what_a_phone_is_told_comes_up_on_that_phone(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    hub.mem.add_reminder("The bins", None)
    for private in (False, True):
        await say(hub, phone, "what are my reminders", ("list_reminders", {}), private=private)
        assert phone.ws.of("shown")[-1]["card"] == {"kind": "reminders", "items": [{"title": "The bins", "when": ""}]}
    assert not wall.ws.of("shown") and not voice.ws.of("shown")


@pytest.mark.asyncio
async def test_saying_it_once_in_the_room_isnt_leaving_it_up_there(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await say(hub, phone, "remind me", ("add_reminder", {"text": f"The {WORD}", "topic": "health"}))
    await say(hub, phone, "remind me", ("add_reminder", {"text": f"Private {WORD}"}), private=True)
    heard = await say(hub, voice, "what's the one on my phone", ("list_reminders", {"quiet": True}))
    assert f"The {WORD}" in heard                                                     # he asked, so it's said
    card = [m["card"] for m in wall.ws.of("shown") if m["card"]][-1]
    assert [i["title"] for i in card["items"]] == ["(kept to his phone)"] and WORD not in sent(wall)


# ---------- the controls up close ----------
@pytest.mark.asyncio
async def test_a_lights_own_controls(tmp_path):
    hub = make(tmp_path)
    phone, wall = await join(hub, "phone", "wall")
    lamp = hub.home.room.of("light")[0]
    for c, msg, got in ((wall, {"brightness": 40}, {"brightness": 40}), (phone, {"rgb": [255, 20, -5]}, {"rgb": [255, 20, 0]}),
                        (wall, {"kelvin": 900}, {"kelvin": 2500}), (wall, {"brightness": 0}, {"brightness": 1})):
        await hub.handle(c, {"t": "light", "id": lamp.id, "on": True, **msg})
        assert {k: getattr(lamp, k) for k in got} == got and lamp.on
    await hub.handle(wall, {"t": "light", "id": lamp.id, "on": False})
    assert lamp.on is False and not wall.ws.of("msg") and hub.mem.recent(5) == []     # a slider isn't a message
    # one that only does on and off is only asked for that
    hub.home.room.devices.append(Device("light.plain", "light", "Plain lamp", on=False, dims=False))
    await hub.handle(wall, {"t": "light", "id": "light.plain", "on": True, "brightness": 40, "rgb": [1, 2, 3], "kelvin": 3000})
    assert hub.home.calls[-1] == ("light", "light.plain", True, None)
    n = len(hub.home.calls)
    for bad in ({"id": "light.gone"}, {"id": hub.home.room.of("media")[0].id}, {}):
        await hub.handle(wall, {"t": "light", "on": True, **bad})
    assert len(hub.home.calls) == n and "isn't connected" in wall.ws.of("msg")[-1]["text"] and "chat" not in wall.ws.of("msg")[-1]


@pytest.mark.asyncio
async def test_the_music_speakers_other_buttons(tmp_path):
    hub = make(tmp_path)
    wall, phone = await join(hub, "wall", "phone")
    d = hub.home.room.of("media")[0]
    await hub.handle(wall, {"t": "music", "op": "shuffle", "on": True})
    await hub.handle(phone, {"t": "music", "op": "repeat", "to": "one"})
    assert d.shuffle is True and d.repeat == "one"
    await hub.handle(phone, {"t": "music", "op": "repeat", "to": "sideways"})
    assert d.repeat == "one"
    await hub.handle(wall, {"t": "music", "op": "like"})
    assert ("press", d.like_button) in hub.home.calls and wall.ws.of("toast")[-1]["text"] == "Saved Lo-fi beats to your favourites."
    await hub.handle(wall, {"t": "music", "op": "queue"})
    assert wall.ws.of("queue") == [{"t": "queue", "id": d.id, "kind": "queue", "now": "Lo-fi beats by Demo Band (Demo Album)", "next": "Next One by Demo Band"}] and not phone.ws.of("queue")
    d.search = False                                                                  # a plain speaker: Music Assistant doesn't know what's next
    await hub.handle(wall, {"t": "music", "op": "queue"})
    assert wall.ws.of("queue")[-1]["next"] == ""
    hub.home.room.devices.remove(d)
    n = len(hub.home.calls)
    for op in ("shuffle", "like", "queue"):
        await hub.handle(wall, {"t": "music", "op": op})
    assert len(hub.home.calls) == n


@pytest.mark.asyncio
async def test_alarms_beside_the_bed(tmp_path):
    hub = make(tmp_path)
    wall, phone = await join(hub, "wall", "phone")
    assert wall.ws.of("state")[-1]["alarms"] == []
    await hub.handle(wall, {"t": "alarm", "op": "set", "time": "06:45"})
    await hub.handle(phone, {"t": "alarm", "op": "set", "time": "07:15", "days": ["mon", "tue", "wed", "thu", "fri"]})
    await hub.handle(phone, {"t": "alarm", "op": "set", "time": "half past"})
    assert "HH:MM" in phone.ws.of("toast")[-1]["text"]
    alarms = {a["time"]: a for a in wall.ws.of("state")[-1]["alarms"]}
    assert set(alarms) == {"06:45", "07:15"} and alarms["06:45"]["days"] == "" and alarms["07:15"]["days"]
    assert sorted(a["next"] for a in alarms.values()) == [a["next"] for a in wall.ws.of("state")[-1]["alarms"]]      # soonest first
    await hub.handle(wall, {"t": "alarm", "op": "cancel", "id": alarms["06:45"]["id"]})
    assert "06:45" in wall.ws.of("toast")[-1]["text"] and [a["time"] for a in hub.actions.alarm_list()] == ["07:15"]
    await hub.handle(wall, {"t": "alarm", "op": "cancel", "id": 999})
    await hub.handle(wall, {"t": "alarm", "op": "stop"})
    assert [m["text"] for m in wall.ws.of("toast")[-2:]] == ["That alarm isn't there any more.", "No alarm is going off right now."]
    # nothing that could wake him: no alarms to set, so nothing about them on any screen
    hub.home.room.devices = [d for d in hub.home.room.devices if d.kind == "heating"]
    await hub.push_state()
    assert phone.ws.of("state")[-1]["alarms"] is None


@pytest.mark.asyncio
async def test_an_alarm_going_off_can_be_stopped_or_snoozed_on_a_screen(tmp_path):
    hub = make(tmp_path)
    wall, phone, voice = await join(hub, "wall", "phone", "voice")
    for op in ("snooze", "stop"):
        hub.actions.ringing = {"id": 1, "speaker": None, "since": time.time(), "music": ""}
        await hub.push_state()
        assert wall.ws.of("state")[-1]["ringing"] is True
        await hub.handle(wall if op == "stop" else phone, {"t": "alarm", "op": op})
        assert wall.ws.of("state")[-1]["ringing"] is False
    assert [a["snooze"] for a in hub.actions.alarm_list()] == [True]


@pytest.mark.asyncio
async def test_an_alert_stays_up_for_as_long_as_its_true(tmp_path):
    hub = make(tmp_path)
    wall, = await join(hub, "wall")
    rad = hub.home.room.of("heating")[0]
    rad.current = 11.0
    await hub.tick(); await settle(hub)
    assert [(a["device"], "11°" in a["text"]) for a in wall.ws.of("state")[-1]["alerts"]] == [(rad.id, True)]
    rad.current = 19.0
    await hub.tick(); await settle(hub); await hub.push_state()
    assert wall.ws.of("state")[-1]["alerts"] == []


@pytest.mark.asyncio
async def test_a_colour_cycle_says_so_that_the_room_can_follow_it_slowly(tmp_path):
    hub = make(tmp_path)
    lamp = hub.home.room.of("light")[0]
    assert hub.snapshot()["room"]["devices"][0]["cycling"] is False
    hub.actions.cycle = {"ids": [lamp.id]}
    assert hub.snapshot()["room"]["devices"][0]["cycling"] is True
    hub.actions.cycle = None


@pytest.mark.asyncio
async def test_the_suns_height_comes_from_home_assistant():
    states = {"light.desk": {"state": "on", "attributes": {"friendly_name": "Desk lamp"}}}
    s = settings(ha_url="http://ha", ha_token="tok", area="bedroom")
    home = HomeAssistant(s, httpx.AsyncClient(base_url="http://ha", transport=httpx.MockTransport(fake_ha_handler(states, {"bedroom": ["light.desk"]}, []))))
    assert (await home.refresh()).sun is None                                         # then the page works it out from the clock
    states["sun.sun"] = {"state": "above_horizon", "attributes": {"elevation": 12.6}}
    assert (await home.refresh()).sun == 13


# ---------- hearing him, and speaking ----------
@pytest.mark.asyncio
async def test_what_sterling_moves_with_comes_only_from_the_voice_service(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    loud = [{"t": "mode", "mode": "speaking"}, {"t": "level", "ms": 40, "v": [0, 55, 300, -4, "x", None]}, {"t": "heard", "v": 72.6}, {"t": "hush"}]
    for m in loud:
        for c in (phone, wall):
            await hub.handle(c, m)
    assert not any(wall.ws.of(m["t"]) for m in loud)
    for m in loud + [{"t": "mode", "mode": "dancing"}, {"t": "level", "ms": 9999, "v": "loud"}, {"t": "level", "v": [1] * 5000}]:
        await hub.handle(voice, m)
    assert wall.ws.of("mode") == [{"t": "mode", "mode": "speaking", "voice": True}]
    assert wall.ws.of("level")[0] == {"t": "level", "ms": 40, "v": [0, 55, 100, 0, 0, 0]} and len(wall.ws.of("level")[1]["v"]) == 3000
    assert wall.ws.of("heard") == [{"t": "heard", "v": 73}] and wall.ws.of("hush") == [{"t": "hush"}]
    assert not any(phone.ws.of(m["t"]) for m in loud)                                 # his phone doesn't act out the bedroom


@pytest.mark.asyncio
async def test_the_talk_button_or_a_typing_box_when_it_cant_hear(tmp_path):
    hub = make(tmp_path)
    phone, wall, voice = await join(hub)
    await hub.handle(wall, {"t": "listen"})
    assert len(voice.ws.of("listen")) == 1 and not wall.ws.of("deaf")
    await hub.handle(phone, {"t": "listen"})
    assert len(voice.ws.of("listen")) == 1                                            # his phone never sets the bedroom off
    hub.mem.set("jabra_muted", "1")
    await hub.handle(wall, {"t": "listen"})
    hub.mem.set("jabra_muted", "")
    hub.drop(voice); await settle(hub)
    await hub.handle(wall, {"t": "listen"})
    assert len(voice.ws.of("listen")) == 1 and len(wall.ws.of("deaf")) == 2


@pytest.mark.asyncio
async def test_a_button_doesnt_cut_short_what_sterling_is_saying(tmp_path):
    hub = make(tmp_path)
    wall, voice = await join(hub, "wall", "voice")
    await hub.handle(voice, {"t": "mode", "mode": "speaking"})
    await hub.handle(wall, {"t": "deep", "on": True})
    await hub.handle(wall, {"t": "volume", "which": "music", "percent": 12})
    assert [m["mode"] for m in wall.ws.of("mode")] == ["speaking"]
    await hub.handle(voice, {"t": "mode", "mode": "idle"})
    assert [m["mode"] for m in wall.ws.of("mode")] == ["speaking", "idle"]
    await hub.handle(voice, {"t": "mode", "mode": "speaking"})
    hub.drop(voice); await settle(hub)                                                # it went away part-way through
    assert wall.ws.of("mode")[-1]["mode"] == "idle"


# ---------- one setting puts the old screens back ----------
def test_look_picks_the_screens(tmp_path, monkeypatch):
    for value, look in (("", "new"), ("classic", "classic"), (" Classic ", "classic"), ("neon", "new")):
        monkeypatch.setenv("LOOK", value)
        assert config.load_settings().look == look
    new, old = client(tmp_path), client(tmp_path, look="classic")
    for page in ("/wall", "/phone"):
        assert "/s/classic/" not in new.get(page).text and "/s/shared/theme.css" in new.get(page).text
        assert "/s/classic/" in old.get(page).text and "/s/shared/" not in old.get(page).text


@pytest.mark.parametrize("look", ["new", "classic"])
def test_every_file_a_page_asks_for_is_there_and_comes_from_the_box(tmp_path, look):
    c, seen, todo = client(tmp_path, look=look), set(), ["/wall", "/phone"]
    while todo:
        url = todo.pop()
        if url in seen:
            continue
        seen.add(url)
        r = c.get(url)
        assert r.status_code == 200, url
        if not url.endswith((".js", ".css", "/wall", "/phone")) or "/vendor/" in url:
            continue
        for m in re.finditer(r"""(?:src|href)="([^"#]+)"|\bfrom "([^"]+)"|\bimport\("([^"]+)"\)|url\(["']?([^)"']+)|"three":"([^"]+)\"""", r.text):
            ref = next(g for g in m.groups() if g)
            if ref == "three" or "${" in ref or ref.startswith("data:") or look == "classic" and "://fonts.g" in ref:
                continue
            assert not re.match(r"(https?:)?//", ref), f"{url} asks another site for {ref}"
            ref = ref.replace("three/addons/", "/s/vendor/three/addons/", ref.startswith("three/"))      # as the page's import map says
            todo.append(str(httpx.URL(f"http://x{url}").join(ref).raw_path, "ascii"))
    assert any(u.endswith("room.js") for u in seen) == (look == "new") and len(seen) > 12


# ---------- the look ----------
NEW = ["web/shared/theme.css", "web/wall/wall.css", "web/phone/phone.css", "web/wall/index.html", "web/phone/index.html"]


def test_the_colours_he_chose():
    look = (REPO / "web/shared/look.js").read_text()
    for name, colour in {"back": "#121416", "panel": "#1C1F22", "text": "#ECEAE4", "quiet": "#9A9FA3", "alert": "#FF3B30"}.items():
        assert f'{name}: "{colour}"' in look
    assert "lightness: 0.82, chroma: 0.10, fade: 1.0" in look


@pytest.mark.parametrize("path", NEW)
def test_what_he_asked_to_be_rid_of_is_gone(path):
    """Text glow, scanlines, brackets, spaced-out capitals, monospace labels, ice blue, and anything pulsing by itself."""
    css = re.sub(r"/\*.*?\*/", "", (REPO / path).read_text(), flags=re.S)
    assert not re.search(r"text-shadow|uppercase|scanline|repeating-linear|6FE3FF|--ice|infinite", css, re.I)
    assert all(float(v) <= 0.2 and ("pair" in s or float(v) <= 0) for s, v in re.findall(r"([^{}]*)\{[^}]*letter-spacing:(-?[.\d]+)em", css)), "only the PIN's dots are spaced out"
    assert all(".md" in s for s in re.findall(r"([^{}]*)\{[^}]*monospace", css)), "only code he's shown is monospace"


def test_the_new_screens_keep_the_old_ones_promises(tmp_path):
    """The same things the old screens' tests hold them to (test_app, test_chats, test_journal), where they live now."""
    c = client(tmp_path)
    get = lambda p: c.get(f"/s/{p}").text
    slider, fmt = get("shared/slider.js"), get("shared/fmt.js")
    drag = slider[slider.index('box.addEventListener("pointerdown"'):slider.index("let keyTimer")]
    assert 'addEventListener("pointerup", up)' in drag and 'removeEventListener("pointerup", up)' in drag
    assert 'sl.addEventListener("lostpointercapture", up)' in drag and "ev.pointerId === id" in drag and "drags.get(sl)?.end(false)" in drag
    assert "DRAG_STALE_MS) drag.end(false)" in slider and "holds[which]" in slider and ".skip" not in slider
    assert "export function skipOnce" in fmt and "SKIP_LOCK_MS" in fmt and 'hasAttribute("data-which")) return' in fmt
    for page, js in (("/wall", "wall/dash.js"), ("/phone", "phone/phone.js")):
        html, src = c.get(page).text, get(js)
        assert "skip" not in html.lower() and 'data-which="music"' not in html and 'data-which="voice"' in html
        assert "isMusic(s, d)" in src and "SKIP" in src and "MUSIC_ROW" in src and 'skipOnce(() => send({t: "skip"}))' in src
        assert 'e.target.closest(".vrow")) return' in src and "patch(box," in src and "box.innerHTML" not in src
    for js in ("phone/chat.js", "wall/sheets.js"):
        src = get(js)
        assert 'op: "new"' in src and 'op: "open"' in src and 'op: "rename"' in src and "chat: shown" in src
        ask, sure = (next(x for x in src.splitlines() if f'act === "{a}"' in x) for a in ("delete", "really"))
        assert 'op: "delete"' not in ask and "asks first" in ask and 'send({t: "chat", op: "delete", id})' in sure
    wall, phone = c.get("/wall").text, c.get("/phone").text
    assert all(f'id="{i}"' in wall for i in ("chatsB", "cNew", "cList", "cIn", "jSheet", "journB", "w-wx", "fc"))
    assert all(f'id="{i}"' in phone for i in ("chatsBtn", "newChat", "chatList", "ctitle", "journal", "memory", "inbox"))
    css = get("shared/theme.css") + get("wall/wall.css")
    px = lambda sel, prop: int(re.search(r"(?:^|[},])" + re.escape(sel) + r"\{[^}]*?" + prop + r":(\d+)px", css, re.M).group(1))
    assert px(".slider", "height") >= 48 and px(".skip", "height") >= 40


# ---------- nothing of his room is in the repo ----------
SHAPES = (".glb", ".gltf", ".bin", ".blend", ".blend1", ".obj", ".mtl", ".fbx", ".stl", ".ply", ".usd", ".usda", ".usdc", ".usdz", ".dae", ".3mf", ".las", ".e57")


def room_like(path: Path) -> bool:
    """A room file by its contents, whatever it's called: the outline of a floor, or a list of measured things."""
    try:
        d = json.loads(path.read_text())
    except (ValueError, OSError, UnicodeDecodeError):
        return False
    things = d.get("items") if isinstance(d, dict) else None
    return isinstance(d, dict) and ("outline" in d or "made_from" in d or isinstance(things, dict) and any(isinstance(t, dict) and "size" in t and "pos" in t for t in things.values()))


def test_nothing_of_his_room_is_in_the_repo(tmp_path):
    """The repo may be public. His room stays in data/room, which git ignores; the tests make up one of their own."""
    files = [p for p in REPO.rglob("*") if p.is_file() and not {"data", ".git", "shots", "__pycache__", "node_modules"} & set(p.relative_to(REPO).parts)]
    assert len(files) > 100 and (REPO / "room/build.py") in files                     # it's really looking at the repo
    assert [str(p) for p in files if p.suffix.lower() in SHAPES or re.match(r"(scan|light_lamp|light_rest)\.", p.name)] == []
    assert [str(p) for p in files if p.suffix.lower() == ".json" and room_like(p)] == []
    ignored = (REPO / ".gitignore").read_text().split()
    assert "data/" in ignored and "*.glb" in ignored and "room.json" in ignored
    (tmp_path / "x.json").write_text(json.dumps({"items": {"bed": {"pos": [1, 0, 1], "size": [1, 1, 2]}}}))
    assert room_like(tmp_path / "x.json")
