"""The "Sophie's here" scene: the bedroom light goes red and George's playlist "X." plays on the Soundbar."""
import pytest
from fastapi.testclient import TestClient
from sterling.fastlane import parse
from sterling.home import Device, FakeHome
from sterling.hub import Client, Hub
from sterling.main import create_app
from sterling.memory import Memory
from helpers import FakeWS, settings

RED = ("light", "light.bed", True, 40, {"rgb": [255, 0, 0]})
PLAY = ("play_music", "media.sb", "library://playlist/9", "playlist", False)
MINE = [("Malcolm X", 7), ("X", 8), ("X.", 9)]


def make(playlists=MINE, colour=True):
    s = settings()
    home = FakeHome(s, [Device("light.desk", "light", "Desk lamp", colour=True),
                        Device("light.bed", "light", "Bedroom light", colour=colour),
                        Device("media.tv", "media", "TV", playing=True, search=True, ma_entry="E"),
                        Device("media.sb", "media", "Soundbar", search=True, ma_entry="E")])

    async def library(*_, **__):
        return {"items": [{"name": n, "uri": f"library://playlist/{i}"} for n, i in playlists]}
    home.music_library = library
    return Hub(s, home, Memory(":memory:"))


def sent(hub):
    return [c for c in hub.home.calls if c[0] in ("light", "play_music")]


@pytest.mark.parametrize("text", ["Sophie's here", "Sophie’s here!", "Hey Sterling, Sophie is here", "sophies here", "Sofie's here."])
def test_the_phrase(text):
    assert parse(text).name == "sophie"


@pytest.mark.parametrize("text", ["Is Sophie here", "Sophie's here at 8", "remind me when Sophie's here"])
def test_other_talk_of_sophie_goes_to_claude(text):
    assert parse(text) is None


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["wall", "phone"])
async def test_button_sets_the_scene_on_the_right_devices(kind):
    hub = make()
    c = Client(FakeWS(), kind)
    await hub.join(c)
    await hub.handle(c, {"t": "sophie"})
    assert sent(hub) == [RED, PLAY]   # not the desk lamp, the TV or a playlist with a similar name
    assert not c.ws.of("msg") and hub.mem.recent(5) == []   # a button, not a message


@pytest.mark.asyncio
@pytest.mark.parametrize("kind", ["voice", "phone"])
async def test_voice_and_chat(kind):
    hub = make()
    c = Client(FakeWS(), kind)
    await hub.join(c)
    await hub.say(c, "Sophie's here")
    assert sent(hub) == [RED, PLAY]
    assert "Playing X. on Soundbar." in c.ws.of("msg")[-1]["text"]


@pytest.mark.asyncio
async def test_without_his_playlist_nothing_else_plays_and_he_is_told():
    hub = make([("Malcolm X", 7)])
    c = Client(FakeWS(), "phone")
    await hub.join(c)
    await hub.handle(c, {"t": "sophie"})
    assert sent(hub) == [RED]
    assert 'couldn\'t find your playlist "X."' in c.ws.of("msg")[-1]["text"]


@pytest.mark.asyncio
async def test_music_still_plays_if_the_light_cannot_go_red():
    hub = make(colour=False)
    r = await hub.actions.sophie()
    assert not r.ok and "can't do colours" in r.reply and sent(hub) == [PLAY]


def test_button_is_on_both_screens_in_black_and_white():
    c = TestClient(create_app(settings(pin=""), memory=Memory(":memory:"), background=False))
    for app in ("wall", "phone"):
        assert 'id="sophie"' in c.get(f"/{app}").text
        assert 'link.send({t: "sophie"})' in c.get(f"/s/{app}/{app}.js").text
        css = c.get(f"/s/{app}/{app}.css").text
        assert "color:#fff;background:#000;border:1px solid #fff" in css[css.index(".scene{"):].split("}")[0]
