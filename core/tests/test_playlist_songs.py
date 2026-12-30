"""Reading what's in one of George's own playlists: counted, listed in batches and searched, and nothing changed or played."""
import pytest

from sterling.actions import PLAYLIST_SHOWN, Actions
from sterling.brain import LOOKS, Brain, step_label, tools_for
from sterling.home import FakeHome, HomeError
from sterling.memory import Memory
from helpers import settings


def song(title, artist="Demo Band", album="Demo Album"):
    return {"name": title, "uri": f"spotify://track/{title}", "artists": [{"name": artist}], "album": {"name": album}}


BY_THE_WAY = song("By the Way", "Red Hot Chili Peppers", "By the Way")


def make(*songs):
    s = settings()
    home = FakeHome(s)
    home.playlist_songs = {"4": list(songs), "2": [song("Gym Song")]}   # 4: "Favourite Songs 🎧", 2: "Gym"
    return Actions(home, Memory(":memory:"), s)


@pytest.mark.asyncio
async def test_a_playlist_is_counted_and_listed_without_changing_anything():
    a = make(BY_THE_WAY, song("Halo", "Beyoncé", "I Am... Sasha Fierce"))
    r = await Brain(a, a.mem, a.s)._tool("playlist_songs", {"playlist": "my favorite songs"})
    assert r.ok and not r.changed and "Favourite Songs 🎧 has 2 songs" in r.reply
    assert "1. By the Way by Red Hot Chili Peppers, from the album By the Way\n2. Halo by Beyoncé, from the album I Am... Sasha Fierce" in r.reply
    assert {c[0] for c in a.home.calls} == {"music_library"}
    assert "Gym has 1 song " in (await a.playlist_songs("gym")).reply
    assert (await make().playlist_songs("favourite songs")).reply == "Favourite Songs 🎧 has 0 songs."


@pytest.mark.asyncio
async def test_a_long_playlist_gives_the_first_batch_and_search_covers_all_of_it():
    a = make(*(song(f"Song {i}") for i in range(1, PLAYLIST_SHOWN + 6)), song("The Way By", "Someone"), BY_THE_WAY)
    r = await a.playlist_songs("favourite songs")
    assert f"has {PLAYLIST_SHOWN + 7} songs" in r.reply and "7 more not shown" in r.reply
    assert f"{PLAYLIST_SHOWN}. Song" in r.reply and f"{PLAYLIST_SHOWN + 1}. Song" not in r.reply
    r = await a.playlist_songs("favourite songs", "by the way")
    lines = r.reply.splitlines()
    assert "2 of them match 'by the way'" in lines[0] and lines[1].startswith(f"{PLAYLIST_SHOWN + 7}. By the Way by Red Hot")
    assert "1 of them matches" in (await a.playlist_songs("favourite songs", "chili peppers")).reply
    r = await a.playlist_songs("favourite songs", "Dreams")
    assert r.ok and r.reply.endswith("none of them match 'Dreams'.")


@pytest.mark.asyncio
async def test_a_different_playlist_is_never_swapped_in():
    a = make(BY_THE_WAY)
    for said in ("liked songs", "jazz for sundays"):
        r = await a.playlist_songs(said)
        assert not r.ok and "Nothing was read" in r.reply and "Ask him which" in r.reply and "By the Way" not in r.reply
    assert not (await a.playlist_songs(" ")).ok


@pytest.mark.asyncio
async def test_a_playlist_that_cant_be_read_is_not_called_empty():
    a = make(BY_THE_WAY)

    async def down(pid): raise HomeError("down")
    a.home.playlist_tracks = down
    r = await a.playlist_songs("favourite songs")
    assert not r.ok and "couldn't reach Music Assistant" in r.reply


def test_the_tool_only_looks_and_needs_music_assistants_token():
    a = make()
    has = lambda: "playlist_songs" in {t["name"] for t in tools_for(a.room, upgrades=False)}
    assert has() and "playlist_songs" in LOOKS
    assert step_label("playlist_songs", {"playlist": "gym", "search": "halo"}) == "Looking in your playlist: halo"
    a.room.devices[-1].playlists = False
    assert not has()
