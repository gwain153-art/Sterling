"""Adding a song to one of George's own playlists: only the one he named, and only called done once it's really there."""
import json

import httpx
import pytest

from sterling.actions import PLAYLIST_CHECK, Actions, same_song
from sterling.brain import Brain, tools_for
from sterling.home import Device, FakeHome, HomeAssistant, HomeError
from sterling.memory import Memory
from helpers import fake_ha_handler, settings

DREAMS = "spotify--ab12://track/dr"
PLAYLISTS = ["Gym", "Pink Pilates Princess Mix", "Rock Classics", "Rock Anthems", "Chill", "chill!"]


def make(playlists=PLAYLISTS):
    s = settings()
    home = FakeHome(s, [Device("media.sb", "media", "Soundbar", playing=True, search=True, ma_entry="E", playlists=True)])

    async def queue(entity):
        return {"current_item": {"media_item": {"name": "Dreams", "uri": DREAMS, "artists": [{"name": "Fleetwood Mac"}]}}}

    async def library(entry, media_type, search="", favorite=False, limit=25):
        return {"items": [{"name": n, "uri": f"library://playlist/{i}"} for i, n in enumerate(playlists, 1)]}
    home.music_queue, home.music_library = queue, library
    a = Actions(home, Memory(":memory:"), s)

    async def no_sleep(_): pass
    a._sleep = no_sleep
    return a


def added(a): return [c[1:] for c in a.home.calls if c[0] == "add_to_playlist"]


@pytest.mark.asyncio
@pytest.mark.parametrize("said, name, pid", [
    ("my gym playlist", "Gym", "1"),                                          # exact
    ("pink pilates princes mix", "Pink Pilates Princess Mix", "2"),           # a small slip
    ("Chill", "Chill", "5"),                                                  # exactly as written, of two alike
])
async def test_the_playing_song_goes_in_the_playlist_he_named(said, name, pid):
    a = make()
    r = await a.add_to_playlist(said)
    assert r.ok and r.changed and f"to {name}. Checked: it's in the playlist." in r.reply and "Dreams by Fleetwood Mac" in r.reply
    assert added(a) == [(pid, DREAMS)]
    r = await a.add_to_playlist(said)                                         # not twice
    assert r.ok and not r.changed and "already in" in r.reply and len(added(a)) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("said, closest", [
    ("jazz for sundays", []),                      # none
    ("rock", ["Rock Classics", "Rock Anthems"]),   # two contain it
    ("my chill playlist", ["Chill", "chill!"]),    # two share the name
])
async def test_an_unclear_name_adds_nothing_and_lists_the_closest(said, closest):
    a = make()
    r = await a.add_to_playlist(said)
    assert not r.ok and "Nothing was added" in r.reply and "Closest" in r.reply and not added(a)
    names = r.reply.split("(exact names): ")[1].split(". Ask")[0].split("; ")
    assert set(names[:len(closest)]) == set(closest)


@pytest.mark.asyncio
async def test_nothing_playing_or_not_a_song_adds_nothing():
    a = make()
    a.room.devices[0].playing = False
    r = await a.add_to_playlist("gym")
    assert not r.ok and "nothing is playing on Soundbar" in r.reply and not added(a)
    a.room.devices[0].playing = True

    async def radio(entity):
        return {"current_item": {"media_item": {"name": "Radio 6", "uri": "library://radio/1"}}}
    a.home.music_queue = radio
    assert not (await a.add_to_playlist("gym")).ok and not added(a)


@pytest.mark.asyncio
async def test_a_failed_add_is_never_called_done():
    a = make()

    async def refuse(pid, uri): raise HomeError("not editable")
    a.home.add_to_playlist = refuse
    r = await a.add_to_playlist("gym")
    assert not r.ok and "isn't in Gym" in r.reply and "couldn't add it" in r.reply

    async def ignore(pid, uri): pass               # said yes, did nothing
    a.home.add_to_playlist = ignore
    r = await a.add_to_playlist("gym")
    assert not r.ok and "isn't showing there" in r.reply

    looks = []

    async def tracks(pid):                         # can't be read after the add
        looks.append(pid)
        if len(looks) > 1:
            raise HomeError("down")
        return []
    a.home.playlist_tracks = tracks
    r = await a.add_to_playlist("gym")
    assert not r.ok and "Not confirmed" in r.reply and len(looks) == 1 + PLAYLIST_CHECK[0]


@pytest.mark.asyncio
async def test_a_slow_add_that_went_in_counts():
    a = make()

    async def slow(pid, uri):
        a.home.playlist_songs[pid] = [{"uri": uri}]
        raise HomeError("ReadTimeout")
    a.home.add_to_playlist = slow
    assert (await a.add_to_playlist("gym")).ok


@pytest.mark.asyncio
async def test_a_song_from_music_search_by_its_uri_with_nothing_playing():
    a = make()
    a.room.devices[0].playing = False
    b = Brain(a, a.mem, a.s)
    args = {"playlist": "gym", "uri": "spotify://track/demo"}
    assert not (await b._tool("add_to_playlist", args)).ok and not added(a)    # not one it was shown
    assert "uri=spotify://track/demo" in (await b._tool("music_search", {"query": "halo"})).reply
    assert (await b._tool("add_to_playlist", args)).ok and added(a) == [("1", "spotify://track/demo")]


def test_the_same_song_by_its_library_uri_and_its_spotify_one():
    on = lambda uri, i: {"uri": uri, "provider_mappings": [{"provider_domain": "spotify", "item_id": i}]}
    assert same_song(on("library://track/4", "dr"), on(DREAMS, "dr"))
    assert not same_song(on("library://track/4", "dr"), on("spotify://track/ha", "ha")) and not same_song({}, {})


def test_the_tool_is_only_there_when_it_can_work():
    a = make()
    tool = next(t for t in tools_for(a.room, upgrades=False) if t["name"] == "add_to_playlist")
    assert "only tell him the song is in it if the result says so" in tool["description"]
    a.room.devices[0].playlists = False
    assert "add_to_playlist" not in {t["name"] for t in tools_for(a.room, upgrades=False)}


@pytest.mark.asyncio
@pytest.mark.parametrize("token", ["ma-tok", ""])
async def test_music_assistant_is_asked_with_its_own_token(token):
    seen = []
    states = {"media_player.sb": {"state": "playing", "attributes": {"friendly_name": "Soundbar"}}}
    base = fake_ha_handler(states, {"bedroom": list(states)}, [])

    def handler(req):
        if req.url.host == "ma":
            body = json.loads(req.content)
            seen.append((str(req.url), req.headers["Authorization"], body["command"], body["args"]))
            if body["command"].endswith("add_playlist_tracks"):
                return httpx.Response(500, text="not editable") if body["args"]["db_playlist_id"] == "9" else httpx.Response(200, json=None)
            return httpx.Response(200, json=[{"uri": DREAMS}] if body["command"].endswith("playlist_tracks") else {"uri": DREAMS})
        if req.url.path == "/api/template" and "integration_entities" in json.loads(req.content)["template"]:
            return httpx.Response(200, text=json.dumps([{"id": "media_player.sb", "entry": "E", "like": ""}]))
        return base(req)
    s = settings(ha_url="http://ha", ha_token="tok", area="bedroom", ma_url="http://ma:8095", ma_token=token)
    h = HomeAssistant(s, httpx.AsyncClient(base_url="http://ha", headers={"Authorization": "Bearer tok"}, transport=httpx.MockTransport(handler)))
    assert (await h.refresh()).of("media")[0].playlists is bool(token)
    if not token:
        return
    await h.add_to_playlist("1", DREAMS)
    assert await h.playlist_tracks("1") == [{"uri": DREAMS}] and await h.song(DREAMS) == {"uri": DREAMS}
    assert {x[:2] for x in seen} == {("http://ma:8095/api", "Bearer ma-tok")}
    assert [x[2:] for x in seen] == [
        ("music/playlists/add_playlist_tracks", {"db_playlist_id": "1", "uris": [DREAMS]}),
        ("music/playlists/playlist_tracks", {"item_id": "1", "provider_instance_id_or_domain": "library", "force_refresh": True}),
        ("music/item_by_uri", {"uri": DREAMS})]
    with pytest.raises(HomeError):
        await h.add_to_playlist("9", DREAMS)
