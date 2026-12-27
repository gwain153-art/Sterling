"""The play history: each song on the Soundbar is saved once, and can be found and played again."""
import datetime as dt

import pytest

from sterling.actions import MUSIC_POLL, Actions, music_window
from sterling.brain import LOOKS, Brain, tools_for
from sterling.home import Device, FakeHome, HomeError
from sterling.memory import PLAYED_KEEP, Memory
from helpers import settings

SONGS = [("Dreams", "Fleetwood Mac", "Rumours"), ("Halo", "Beyoncé", "I Am... Sasha Fierce"), ("Do I Wanna Know?", "Arctic Monkeys", "AM")]


def item(title, artist, album):
    return {"name": f"{artist} - {title}", "media_item": {"name": title, "uri": f"spotify://track/{title[:2].lower()}",
                                                          "artists": [{"name": artist}], "album": {"name": album}}}


def make():
    """Actions with a Soundbar and a TV, and `feed`: what Music Assistant says is on now (and next)."""
    s = settings()
    home = FakeHome(s, [Device("media.tv", "media", "TV", playing=True, search=True, ma_entry="E"),
                        Device("media.sb", "media", "Soundbar", playing=True, search=True, ma_entry="E")])
    feed = {"now": item(*SONGS[0]), "next": item(*SONGS[1])}
    async def queue(entity):
        return {"current_item": feed["now"], "next_item": feed["next"]}
    home.music_queue = queue
    a = Actions(home, Memory(":memory:"), s)
    async def no_sleep(_): pass
    a._sleep = no_sleep
    return a, feed


async def poll(a, times=1):
    for _ in range(times):
        await a.note_playing(a._polled + MUSIC_POLL)


def titles(a): return [x["title"] for x in a.mem.played()]


def hows(a): return [(x["title"], x["how"]) for x in reversed(a.mem.played())]


@pytest.mark.asyncio
async def test_three_songs_are_saved_in_order_and_once_each():
    a, feed = make()
    for song in SONGS:
        feed["now"] = item(*song)
        await poll(a, 3)
        await a.music_queue("Soundbar")   # asking what's on saves nothing twice either
    rows = a.mem.played()
    assert [(x["title"], x["artist"], x["album"]) for x in reversed(rows)] == SONGS
    assert [x["uri"] for x in rows] == ["spotify://track/do", "spotify://track/ha", "spotify://track/dr"]
    a2 = Actions(a.home, a.mem, a.s)      # nor does a restart in the middle of a song
    await poll(a2)
    assert len(a.mem.played()) == 3


@pytest.mark.asyncio
async def test_it_only_looks_every_30_seconds_while_the_soundbar_plays():
    a, feed = make()
    await a.note_playing(1000)
    feed["now"] = item(*SONGS[1])
    await a.note_playing(1000 + MUSIC_POLL - 1)
    assert titles(a) == ["Dreams"]
    a.home.room.find("Soundbar", "media").playing = False
    await a.note_playing(2000); await a.music_queue("TV")   # the TV's music isn't the Soundbar's
    assert titles(a) == ["Dreams"]
    a.home.room.find("Soundbar", "media").playing = True
    async def down(entity): raise HomeError("down")
    a.home.music_queue = down
    await a.note_playing(3000)
    assert titles(a) == ["Dreams"]


@pytest.mark.asyncio
async def test_found_by_words_and_by_time_with_uris_that_play_straight_away():
    a, _ = make()
    now = dt.datetime.now().replace(hour=10, minute=0, second=0, microsecond=0)
    times = [now - dt.timedelta(hours=12), now - dt.timedelta(hours=2), now - dt.timedelta(hours=1)]   # 22:00 last night, 08:00, 09:00
    for t, (title, artist, album) in zip(times, SONGS):
        a.mem.add_played(title, artist, album, f"spotify://track/{title[:2].lower()}", "asked for", ts=t.timestamp())
    find = lambda *args: [line.split("uri=")[1] for line in a.music_history(*args, now=now).reply.splitlines() if "uri=" in line]
    do, ha, dr = "spotify://track/do", "spotify://track/ha", "spotify://track/dr"
    assert find() == [do, ha, dr]
    assert find("beyonce halo") == [ha] and find("rumours") == [dr] and find("nirvana") == []
    assert find("", "this morning") == [do, ha] and find("", "last night") == [dr] and find("fleetwood", "this morning") == []
    assert find("", (now - dt.timedelta(days=1)).date().isoformat()) == [dr]
    assert find("", "", 1) == [do]
    assert not a.music_history(when="a while back").ok
    assert "Dreams by Fleetwood Mac, from the album Rumours [asked for] uri=" in a.music_history("dreams").reply
    r = await a.choose_music("Dreams", uri=dr)
    assert r.ok and "Dreams by Fleetwood Mac" in r.reply
    assert [c[2] for c in a.home.calls if c[0] == "play_music"] == [dr] and not [c for c in a.home.calls if c[0] == "music_search"]


def test_last_night_and_tonight_run_past_midnight():
    at = lambda *t: dt.datetime(*t).timestamp()
    assert music_window("Last night", dt.datetime(2026, 12, 27, 9)) == (at(2026, 12, 26, 18), at(2026, 12, 27, 4))
    assert music_window("tonight", dt.datetime(2026, 12, 27, 1)) == (at(2026, 12, 26, 17), at(2026, 12, 27, 4))


@pytest.mark.asyncio
async def test_how_each_song_started():
    a, feed = make()
    feed["next"] = None
    await a.play_music("Dreams", "track", target="Soundbar")
    await a._follow                                   # nothing after it: similar songs are queued
    feed["now"] = item(*SONGS[1]); await poll(a)
    await a.play_music("spotify://track/do", "track", target="Soundbar", enqueue="next")
    feed["now"], feed["next"] = item(*SONGS[2]), item(*SONGS[0]); await poll(a)
    feed["now"] = item(*SONGS[0]); await poll(a)
    assert hows(a) == [("Dreams", "asked for"), ("Halo", "radio follow-on"), ("Do I Wanna Know?", "asked for"), ("Dreams", "radio follow-on")]
    await a.sophie()
    feed["now"] = item("Earned It", "The Weeknd", "Beauty Behind the Madness"); await poll(a)
    await a.ring_alarm({"id": 1})
    feed["now"] = item(*SONGS[1]); await poll(a)
    assert hows(a)[-2:] == [("Earned It", "Sophie's here"), ("Halo", "alarm")]
    await a.play_music("Dreams", "track", target="Soundbar", radio=True)
    for song in (SONGS[0], SONGS[2]):
        feed["now"] = item(*song); await poll(a)
    assert hows(a)[-2:] == [("Dreams", "asked for"), ("Do I Wanna Know?", "radio follow-on")]


@pytest.mark.asyncio
async def test_the_same_song_asked_for_again_counts_again_once():
    a, _ = make()
    await poll(a)
    await a.play_music("spotify://track/dr", "track", target="Soundbar")
    await poll(a)
    assert titles(a) == ["Dreams"]                    # just started: the queue may still be showing the old song
    a._played_from["at"] -= 60
    await poll(a, 3)
    assert titles(a) == ["Dreams", "Dreams"]


@pytest.mark.asyncio
async def test_music_from_a_private_chat_is_only_listed_in_one():
    a, _ = make()
    a.asker = ("phone", True, False)
    await a.play_music("Dreams", "track", target="Soundbar")
    await poll(a)
    assert "Dreams" in a.music_history().reply
    for who in (("phone", False, False), ("voice", False, True)):
        a.asker = who
        r = a.music_history()
        assert "Dreams" not in r.reply and "1 private left out" in r.reply


def test_only_the_last_500_are_kept():
    mem = Memory(":memory:")
    for i in range(PLAYED_KEEP + 5):
        mem.add_played(f"Song {i}")
    rows = mem.played()
    assert len(rows) == PLAYED_KEEP and rows[0]["title"] == f"Song {PLAYED_KEEP + 4}" and rows[-1]["title"] == "Song 5"


@pytest.mark.asyncio
async def test_the_tool_is_there_and_says_when_to_use_it():
    a, _ = make()
    tools = {t["name"]: t for t in tools_for(a.room, upgrades=False)}
    assert "what was that song" in tools["music_history"]["description"] and "play that one again" in tools["music_history"]["description"]
    assert "music_history" in tools["play_music"]["description"] and "music_history" in LOOKS
    await poll(a)
    r = await Brain(a, a.mem, a.s)._tool("music_history", {"query": "dreams", "when": "today"})
    assert r.ok and "uri=spotify://track/dr" in r.reply
    a.room.devices = [Device("media.pod", "media", "Pod")]
    assert "music_history" not in {t["name"] for t in tools_for(a.room, upgrades=False)}
