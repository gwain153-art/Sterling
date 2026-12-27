"""The rest of Spotify: playlists, the library, radio, moving speakers, the sleep timer, new releases and most played.
Nothing is called done until it's really there, and a playlist is only deleted once George has said yes."""
import datetime as dt
import json
import time

import httpx
import pytest

from sterling.actions import NEW_ARTISTS, SLEEP_LATE, Actions, in_library, released, service_uri
from sterling.brain import Brain, tools_for
from sterling.home import Device, FakeHome, HomeAssistant, HomeError
from sterling.hub import Hub
from sterling.memory import Memory
from helpers import fake_ha_handler, settings

SONG = {"name": "Dreams", "uri": "spotify://track/dr", "artists": [{"name": "Fleetwood Mac", "uri": "spotify://artist/fm"}],
        "album": {"name": "Rumours", "uri": "spotify://album/ru"}}


def speaker(name="Soundbar", playing=True):
    return Device(f"media.{name.lower()}", "media", name, playing=playing, search=True, ma_entry="E", playlists=True)


def make(*devs, items=None):
    """items: what his library and a Spotify search both hold, by kind."""
    s = settings()
    home = FakeHome(s, list(devs) or [speaker()])
    plain = home.music_library

    async def queue(entity):
        return {"current_item": {"media_item": SONG}, "next_item": {"name": "Halo"}}

    async def library(entry, media_type, search="", favorite=False, limit=25):
        return await plain(entry, media_type, search, favorite, limit) if media_type == "playlist" else {"items": (items or {}).get(media_type, [])}

    async def search(entry, query, media_type=None, limit=5):
        return {f"{media_type}s": (items or {}).get(media_type, [])}
    home.music_queue, home.music_library, home.music_search = queue, library, search
    a = Actions(home, Memory(":memory:"), s)

    async def no_sleep(_): pass
    a._sleep = no_sleep
    return a


def did(a, name): return [c[1:] for c in a.home.calls if c[0] == name]


def tool_names(a): return {t["name"] for t in tools_for(a.room, upgrades=False)}


@pytest.mark.asyncio
async def test_a_new_playlist_is_checked_and_never_a_second_of_the_same_name():
    a = make()
    r = await a.create_playlist("Sunday Jazz")
    assert r.ok and r.changed and "Created the playlist Sunday Jazz" in r.reply and "Checked" in r.reply
    assert not (await a.create_playlist("sunday jazz")).ok and did(a, "create_playlist") == [("Sunday Jazz",)]

    async def ignore(name): pass            # said yes, did nothing
    a.home.create_playlist = ignore
    r = await a.create_playlist("Rain")
    assert not r.ok and "haven't created Rain" in r.reply


@pytest.mark.asyncio
async def test_a_playlist_is_only_deleted_after_his_yes_in_a_later_message():
    a = make()
    b = Brain(a, a.mem, a.s)
    a.mem.log("phone", "user", "delete my gym playlist")
    for args in ({"playlist": "gym"}, {"playlist": "gym", "confirm": True}):   # Claude can't confirm it for him in the same turn
        r = await b._tool("delete_playlist", args)
        assert not r.ok and "Not deleted yet" in r.reply and '"Gym"' in r.reply and not did(a, "library_remove")
    a.mem.log("sterling", "sterling", "Delete Gym for good?")
    a.mem.log("phone", "user", "yes")
    b._from_george = False                  # out loud, it could be anyone in the room
    assert not (await b._tool("delete_playlist", {"playlist": "gym", "confirm": True})).ok
    b._from_george = True
    r = await b._tool("delete_playlist", {"playlist": "gym", "confirm": True})
    assert r.ok and "Deleted the playlist Gym" in r.reply and did(a, "library_remove") == [("playlist", "2")]


@pytest.mark.asyncio
async def test_a_yes_that_is_old_or_from_another_chat_doesnt_count():
    a = make()
    ask, yes = (1, "delete gym", "", ""), (1, "yes", "Sure?", "delete gym")
    await a.delete_playlist("gym", said=ask)
    assert not (await a.delete_playlist("gym", True, (2, "yes", "", ""))).ok
    await a.delete_playlist("gym", said=ask)
    a._deleting["2"] = (ask, time.time() - 3600)
    assert not (await a.delete_playlist("gym", True, yes)).ok and not did(a, "library_remove")


@pytest.mark.asyncio
async def test_a_playlist_he_only_follows_isnt_deleted():
    a = make()

    async def followed(uri): return {"uri": uri, "is_editable": False}
    a.home.song = followed
    r = await a.delete_playlist("gym", said=(1, "a", "", ""))
    assert not r.ok and "isn't one of his own" in r.reply and not a._deleting


@pytest.mark.asyncio
@pytest.mark.parametrize("kind, uri, place", [("track", "spotify://track/dr", "liked songs"), ("album", "spotify://album/ru", "saved albums"),
                                              ("artist", "spotify://artist/fm", "followed artists")])
async def test_the_playing_song_its_album_and_its_artist_go_in_and_out_of_the_library(kind, uri, place):
    a = make()
    r = await a.save_music("save", kind)
    assert r.ok and f"to your {place}" in r.reply and a.home.saved == {uri}
    r = await a.save_music("remove", kind)
    assert r.ok and f"from your {place}" in r.reply and not a.home.saved
    r = await a.save_music("remove", kind)
    assert not r.changed and "nothing to remove" in r.reply and len(did(a, "library_remove")) == 1


@pytest.mark.asyncio
async def test_by_name_only_an_exact_single_match_is_changed():
    halo = lambda i, who: {"name": "Halo", "uri": f"spotify://album/{i}", "artists": [{"name": who}]}
    a = make(items={"album": [halo(1, "Beyoncé"), halo(2, "Someone Else")]})
    r = await a.save_music("save", "album", "halo")
    assert not r.ok and "uri=spotify://album/1" in r.reply and not a.home.saved
    assert (await a.save_music("save", "album", uri="spotify://album/2")).ok and a.home.saved == {"spotify://album/2"}
    assert (await a.save_music("save", "album", "Halo", "beyonce")).ok and "spotify://album/1" in a.home.saved
    assert not (await a.save_music("save", "album", uri="spotify://album/9")).ok      # not one it was shown
    assert not (await a.save_music("save", "album", "Hello")).ok


@pytest.mark.asyncio
async def test_a_refused_change_is_never_called_done():
    a = make()
    a.home.saved.add("spotify://artist/fm")

    async def refuse(kind, item_id): raise HomeError("still has albums")
    a.home.library_remove = refuse
    r = await a.save_music("remove", "artist")
    assert not r.ok and "haven't removed Fleetwood Mac" in r.reply and "refused" in r.reply


def test_what_counts_as_in_the_library():
    row = lambda *flags: {"uri": "library://artist/5", "provider_mappings": [
        {"provider_domain": "spotify", "provider_instance": "spotify--a", "item_id": "x", "in_library": f} for f in flags]}
    assert in_library(row(True)) and in_library(row()) and not in_library(row(False)) and not in_library({"uri": "spotify://artist/x"})
    assert service_uri(row(True)) == "spotify--a://artist/x" and service_uri(SONG) == "spotify://track/dr"
    assert released({"metadata": {"release_date": "2026-12-04T00:00:00+00:00"}}) == ("2026-12-04", 2026) and released({"year": 2025}) == ("", 2025)


@pytest.mark.asyncio
@pytest.mark.parametrize("enqueue", ["next", "add"])
async def test_whole_albums_and_playlists_can_be_queued(enqueue):
    a = make()
    assert (await a.choose_music("Rumours", "album", enqueue=enqueue)).ok
    assert (await a.choose_music("gym", "playlist", enqueue=enqueue)).ok
    assert did(a, "play_music") == [("media.soundbar", "Rumours", "album", False, enqueue),
                                    ("media.soundbar", "library://playlist/2", "playlist", False, enqueue)]


@pytest.mark.asyncio
async def test_radio_from_the_playing_song_leaves_it_playing():
    a = make()
    await a.note_playing()
    r = await a.start_radio()
    assert r.ok and "similar to Dreams by Fleetwood Mac" in r.reply
    assert did(a, "play_music") == [("media.soundbar", "spotify://track/dr", "track", True, "replace_next")]
    assert a._played_from["how"] == "radio follow-on"

    async def empty(entity): return {"current_item": {"media_item": SONG}}
    a.home.music_queue = empty
    assert not (await a.start_radio()).ok
    a.room.devices[0].playing = False
    assert "Nothing is playing" in (await a.start_radio()).reply


@pytest.mark.asyncio
async def test_music_moves_between_speakers_and_the_old_one_stays_quiet():
    a = make(speaker(), speaker("Kitchen", playing=False))
    old, new = a.room.find("Soundbar"), a.room.find("Kitchen")
    await a.watch_music()                   # it has seen the Soundbar playing
    r = await a.move_music("Kitchen")
    assert r.ok and "from Soundbar to Kitchen" in r.reply and new.playing and not old.playing
    old.idle = True
    assert not await a.watch_music() and not did(a, "play_music") and not did(a, "music")
    assert not (await a.move_music("Kitchen")).ok and not (await a.move_music("Bathroom")).ok
    assert "move_music" in tool_names(a) and "move_music" not in tool_names(make())
    assert "no other speaker" in (await make().move_music("Kitchen")).reply


@pytest.mark.asyncio
async def test_the_sleep_timer_pauses_once_and_lasts_through_a_restart():
    a = make()
    r = a.sleep_timer(30)
    at = a.sleep_at()
    assert r.ok and "will pause at" in r.reply and abs(at - time.time() - 1800) < 5 and "Sleep timer" in a.snapshot()
    a = Actions(a.home, a.mem, a.s)         # restarted
    assert not await a.check_sleep_timer(at - 1) and a.room.devices[0].playing
    assert await a.check_sleep_timer(at) and not a.room.devices[0].playing and not a.sleep_at()
    assert not await a.check_sleep_timer(at + 1) and did(a, "music") == [("media.soundbar", "pause")]
    assert not a.sleep_timer(30).ok         # nothing playing


@pytest.mark.asyncio
async def test_the_sleep_timer_can_be_cancelled_and_tries_again_if_the_pause_fails():
    a = make()
    a.sleep_timer(30)
    assert a.sleep_timer(0).changed and not a.sleep_at() and not a.sleep_timer(0).changed
    assert not a.sleep_timer(5000).ok and not a.sleep_timer(None).ok
    a.sleep_timer(30)
    at, works = a.sleep_at(), a.home.music

    async def down(entity, action): raise HomeError("down")
    a.home.music = down
    assert not await a.check_sleep_timer(at) and a.sleep_at()
    a.home.music = works
    assert await a.check_sleep_timer(at + 10) and not a.room.devices[0].playing
    a.room.devices[0].playing = True        # long past (the box was off): dropped, not sprung on him
    a.sleep_timer(1)
    assert await a.check_sleep_timer(a.sleep_at() + SLEEP_LATE) and a.room.devices[0].playing


@pytest.mark.asyncio
async def test_the_background_tick_runs_the_sleep_timer():
    s = settings()
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    hub.mem.set("sleep_timer", str(time.time() - 1))
    await hub.tick()
    assert ("music", "media_player.demo_speaker", "pause") in hub.home.calls and not hub.actions.sleep_at()


@pytest.mark.asyncio
async def test_new_releases_are_recent_and_say_how_many_artists_were_checked():
    n = NEW_ARTISTS + 5
    a = make(items={"artist": [{"name": f"Artist {i}", "uri": f"library://artist/{i}"} for i in range(n)]})
    a.home.releases = {"0": [{"name": "New", "metadata": {"release_date": "2026-12-20"}}, {"name": "Old", "metadata": {"release_date": "2026-10-01"}},
                             {"name": "Vague", "year": 2026}, {"name": "Ancient", "year": 2001}],
                       str(n - 1): [{"name": "Last", "metadata": {"release_date": "2026-12-26"}}]}
    now = dt.datetime(2026, 12, 27, 12)
    r = await a.new_releases(now=now)
    assert "2026-12-20: New" in r.reply and "may not be new: Vague (2026)" in r.reply and "Old" not in r.reply and "Ancient" not in r.reply
    assert f"1 to {NEW_ARTISTS} of {n}" in r.reply and f"start {NEW_ARTISTS}" in r.reply
    r = await a.new_releases(start=NEW_ARTISTS, now=now)
    assert "2026-12-26: Last" in r.reply and "Call again" not in r.reply

    async def limited(artist_id): raise HomeError("429")
    a.home.artist_albums = limited
    assert not (await a.new_releases(now=now)).ok


def test_most_played_counts_the_history_and_keeps_private_songs_private():
    a = make()
    for title, private in (("Dreams", False), ("Halo", False), ("Dreams", False), ("Secret", True)):
        a.mem.add_played(title, "X", "", f"spotify://track/{title}", private=private)
    r = a.music_history(top=True)
    lines = [x.split(" (")[0] for x in r.reply.splitlines() if x.startswith("- ")]
    assert lines == ["- 2x Dreams by X uri=spotify://track/Dreams", "- 1x Halo by X uri=spotify://track/Halo"]
    assert "Secret" not in r.reply and "1 private left out" in r.reply and "not Spotify's own" in r.reply


def test_the_tools_that_need_music_assistants_token_go_without_it():
    a = make()
    need = {"create_playlist", "delete_playlist", "save_music", "new_releases"}
    assert need | {"start_radio", "sleep_timer"} <= tool_names(a)
    text = next(t for t in tools_for(a.room, upgrades=False) if t["name"] == "create_playlist")["description"]
    assert "can't be renamed" in text
    a.room.devices[0].playlists = False
    assert not need & tool_names(a) and "sleep_timer" in tool_names(a)


@pytest.mark.asyncio
async def test_what_music_assistant_and_home_assistant_are_asked():
    seen, calls = [], []
    base = fake_ha_handler({}, {}, calls)

    def handler(req):
        if req.url.host != "ma":
            return base(req)
        body = json.loads(req.content)
        seen.append((req.headers["Authorization"], body["command"], body["args"]))
        return httpx.Response(200, json=[{"name": "New"}] if body["command"].endswith("artist_albums") else None)
    s = settings(ha_url="http://ha", ha_token="tok", ma_url="http://ma:8095", ma_token="ma-tok")
    h = HomeAssistant(s, httpx.AsyncClient(base_url="http://ha", headers={"Authorization": "Bearer tok"}, transport=httpx.MockTransport(handler)))
    await h.create_playlist("Jazz")
    await h.library_add("spotify://album/1")
    await h.library_remove("artist", "5")
    assert await h.artist_albums("5") == [{"name": "New"}]
    await h.transfer_music("media_player.a", "media_player.b")
    assert seen == [("Bearer ma-tok", *x) for x in (
        ("music/playlists/create_playlist", {"name": "Jazz", "provider_instance_or_domain": "spotify"}),
        ("music/library/add_item", {"item": "spotify://album/1"}),
        ("music/library/remove_item", {"media_type": "artist", "library_item_id": "5", "recursive": False}),
        ("music/artists/artist_albums", {"item_id": "5", "provider_instance_id_or_domain": "library"}))]
    assert calls == [("/api/services/music_assistant/transfer_queue",
                      {"entity_id": "media_player.b", "source_player": "media_player.a", "auto_play": True})]
