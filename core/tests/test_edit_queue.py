"""The music queue: listed, cleared, and one song removed, skipped to or moved up. Never called done unless the queue shows it."""
import json

import httpx
import pytest

from sterling.actions import QUEUE_SHOWN, Actions
from sterling.brain import Brain, tools_for
from sterling.home import FakeHome, HomeAssistant, HomeError
from sterling.memory import Memory
from helpers import settings

POD = "media_player.demo_speaker"


def song(i, title, artist="Demo Band"):
    return {"queue_item_id": f"q{i}", "name": f"{artist} - {title}", "media_item": {"name": title, "artists": [{"name": artist}]}}


def make(*songs):
    s = settings()
    home = FakeHome(s)
    if songs:
        home.queued = list(songs)
    a = Actions(home, Memory(":memory:"), s)

    async def no_sleep(_): pass
    a._sleep = no_sleep
    return a


def ids(a): return [x["queue_item_id"] for x in a.home.queued]


def changes(a): return [c for c in a.home.calls if c[0].startswith("queue_")]


@pytest.mark.asyncio
async def test_the_queue_is_listed_in_order():
    a = make()
    r = await a.edit_queue("list")
    assert r.ok and not r.changed and "1. Next One by Demo Band\n2. Second Song by Demo Band\n3. Third Song" in r.reply
    a = make(*(song(i, f"Song {i}") for i in range(1, QUEUE_SHOWN + 6)))
    assert "5 more not shown" in (await a.edit_queue("list")).reply
    a.home.queued = []
    r = await a.edit_queue("list")
    assert r.ok and "Nothing is queued" in r.reply


@pytest.mark.asyncio
async def test_clearing_leaves_the_song_that_is_on_playing():
    a = make(*(song(i, f"Song {i}") for i in range(1, 700)))   # more than Music Assistant gives at once
    r = await a.edit_queue("clear")
    assert r.ok and r.changed and "Cleared" in r.reply and not a.home.queued
    assert a.room.devices[-1].playing and not [c for c in a.home.calls if c[0] == "music"]


@pytest.mark.asyncio
async def test_one_song_is_removed_moved_up_or_skipped_to():
    a = make()
    b = Brain(a, a.mem, a.s)
    r = await b._tool("edit_queue", {"action": "play_next", "song": "third song"})
    assert r.ok and "will play next" in r.reply and ids(a) == ["q3", "q1", "q2"]
    assert "already next" in (await a.edit_queue("play_next", "Third Song")).reply
    r = await a.edit_queue("remove", "Next One by Demo Band")
    assert r.ok and r.changed and ids(a) == ["q3", "q2"]
    r = await a.edit_queue("skip_to", "second song")
    assert r.ok and "Skipped to Second Song" in r.reply and a.home.queue_now == "q2" and not a.home.queued
    assert changes(a) == [("queue_move", POD, "q3", -2), ("queue_remove", POD, "q1"), ("queue_play", POD, "q2")]


@pytest.mark.asyncio
async def test_nothing_changes_unless_the_song_is_clear():
    a = make(song(1, "Halo", "Beyoncé"), song(2, "Halo", "Someone Else"), song(3, "Halo Again"), song(4, "Dreams"), song(5, "Dreams"))
    r = await a.edit_queue("remove", "halo")
    assert not r.ok and "1. Halo by Beyoncé; 2. Halo by Someone Else" in r.reply
    for args in (("remove", "Hello"), ("remove", ""), ("remove", "dreams", 1), ("shuffle", "halo")):
        assert not (await a.edit_queue(*args)).ok
    assert not changes(a)
    assert (await a.edit_queue("remove", "halo beyonce")).ok and ids(a)[0] == "q2"
    assert (await a.edit_queue("remove", "dreams", 4)).ok and ids(a) == ["q2", "q3", "q4"]


@pytest.mark.asyncio
async def test_a_change_the_queue_does_not_show_is_never_called_done():
    a = make()

    async def ignore(*_): pass              # said yes, did nothing: the song was already loaded
    a.home.queue_remove = a.home.queue_move = a.home.queue_play = ignore
    for action in ("remove", "play_next", "skip_to"):
        r = await a.edit_queue(action, "second song")
        assert not r.ok and "already started loading" in r.reply
    r = await a.edit_queue("clear")
    assert not r.ok and "3 still in it" in r.reply

    async def down(*_): raise HomeError("down")
    a.home.queue_remove = down
    assert "partly cleared" in (await a.edit_queue("clear")).reply
    a.home.queue_items = down
    assert not (await a.edit_queue("list")).ok


def test_the_tool_needs_music_assistants_token():
    a = make()
    has = lambda: "edit_queue" in {t["name"] for t in tools_for(a.room, upgrades=False)}
    assert has()
    a.room.devices[-1].playlists = False
    assert not has()


@pytest.mark.asyncio
async def test_what_music_assistant_is_asked():
    seen = []

    def handler(req):
        body = json.loads(req.content)
        seen.append((str(req.url), req.headers["Authorization"], body["command"], body["args"]))
        return httpx.Response(200, json=[song(1, "Halo")] if body["command"].endswith("items") else None)
    s = settings(ha_url="http://ha", ha_token="tok", ma_url="http://ma:8095", ma_token="ma-tok")
    h = HomeAssistant(s, httpx.AsyncClient(base_url="http://ha", headers={"Authorization": "Bearer tok"}, transport=httpx.MockTransport(handler)))
    assert await h.queue_items("Q", 4) == [song(1, "Halo")]
    await h.queue_remove("Q", "q1")
    await h.queue_move("Q", "q1", -2)
    await h.queue_play("Q", "q1")
    assert seen == [("http://ma:8095/api", "Bearer ma-tok", f"player_queues/{c}", {"queue_id": "Q", **args}) for c, args in (
        ("items", {"limit": 500, "offset": 4}), ("delete_item", {"item_id_or_index": "q1"}),
        ("move_item", {"queue_item_id": "q1", "pos_shift": -2}), ("play_index", {"index": "q1"}))]
