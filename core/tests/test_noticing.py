"""Sterling notices when it let George down, so its upgrade ideas go after real causes (21 December 2026).

On 19 December it said "playing" twice while the Soundbar sat silent after Music Assistant restarted, and played
"Liked Songs GG" when he asked for his Favourite Songs. He had to say "is it meant to be playing", "make it work"
and "just press play" before anything played, and none of it was recorded anywhere Sterling could learn from.
"""
import json
import time

import pytest

from sterling import actions as actions_mod
from sterling.actions import Actions, name_score
from sterling.brain import Brain
from sterling.home import Device, FakeHome
from sterling.hub import Client, Hub
from sterling.memory import Memory
from sterling.memorypass import MemoryPass
from sterling.upgrades import Upgrades
from helpers import FakeClaude, FakeWS, resp, settings, text
from test_ideas import FakeClaude as IdeasClaude, IDEAS, reply

SB = "media.sb"


class LibraryHome(FakeHome):
    PLAYLISTS = ("Favourite Songs", "Expanded Rock Favourites", "Liked Songs GG", "Pink Pilates Princess Mix", "Gym")

    def __init__(self, s):
        super().__init__(s, [Device(SB, "media", "Soundbar", search=True, ma_entry="ma")])

    async def music_library(self, entry, media_type, search="", favorite=False, limit=25, order="name"):
        self.calls.append(("music_library", entry, media_type, search, favorite))
        return {"items": [{"name": n, "uri": f"spotify:playlist:{i}"} for i, n in enumerate(self.PLAYLISTS)
                          if search.lower() in n.lower()]}


async def no_wait(_):
    return None


def actions(mem=None):
    s = settings()
    a = Actions(LibraryHome(s), mem or Memory(":memory:"), s)
    a._sleep = no_wait
    return a


async def done(a):
    if a._music_job is not None:
        await a._music_job


# ---------- it checks the music really started ----------
@pytest.mark.asyncio
async def test_playing_is_only_said_once_the_speaker_really_plays():
    a = actions()
    r = await a.play_music("Gym")
    assert r.ok and r.reply == "Playing Gym on Soundbar."
    assert not a.mem.failures()


@pytest.mark.asyncio
async def test_a_silent_speaker_is_told_honestly_and_recorded():
    a = actions()
    a.home.stalled.add(SB)
    r = await a.play_music("favourite songs")
    assert not r.ok and "isn't playing" in r.reply and "Favourite Songs" in r.reply
    assert ("music", SB, "play") in a.home.calls              # it pressed play once before giving up
    f = a.mem.failures()
    assert len(f) == 1 and f[0]["kind"] == "unconfirmed" and f[0]["request"] == "favourite songs"


@pytest.mark.asyncio
async def test_pressing_play_is_checked_too():
    a = actions()
    a.home.stalled.add(SB)
    r = await a.music("play")
    assert not r.ok and "isn't playing" in r.reply and a.mem.failures()[0]["kind"] == "unconfirmed"


@pytest.mark.asyncio
async def test_one_press_of_play_is_enough_when_it_loaded_paused():
    a = actions()
    states = iter(["paused"] * (actions_mod.CONFIRM_WAIT[0] + 1) + ["playing"])

    async def state(entity):
        return next(states)
    a.home.player_state = state
    r = await a.play_music("Gym")
    assert r.ok and not a.mem.failures()


# ---------- his own playlists, by his words ----------
@pytest.mark.asyncio
async def test_favourite_songs_is_never_swapped_for_liked_songs():
    a = actions()
    await a.play_music("my favourite songs playlist")
    assert a.home.calls[-1 if a.home.calls[-1][0] == "play_music" else -2][2] == "spotify:playlist:0"


@pytest.mark.asyncio
async def test_a_small_slip_still_finds_his_playlist():
    a = actions()
    r = await a.play_music("pink pilates princes mix")
    assert r.reply == "Playing Pink Pilates Princess Mix on Soundbar."


def test_name_scores():
    assert name_score("favorite songs", "Favourite Songs") == 1
    assert name_score("favourite songs", "Liked Songs GG") < 0.85
    assert name_score("pilates mix", "Pink Pilates Princess Mix") >= 0.85


@pytest.mark.asyncio
async def test_library_search_ranks_close_names_and_says_when_nothing_is_close():
    a = actions()
    r = await a.music_library("playlist", "favorite song")
    assert r.ok and r.reply.split(": ", 1)[1].startswith("Favourite Songs")   # the best match first
    r = await a.music_library("playlist", "Jazz for Rainy Sundays")
    assert r.ok and "None of George's 5 playlists is close" in r.reply


# ---------- unfinished requests, picked up later ----------
def test_unfinished_requests_survive_a_restart_and_are_in_the_room_state(tmp_path):
    db = tmp_path / "s.db"
    a = actions(Memory(db))
    r = a.pending_request("save", "Play Favourite Songs on the Soundbar: Spotify stalled after the restart")
    assert r.ok
    a2 = actions(Memory(db))
    assert "Unfinished for George" in a2.snapshot() and "Favourite Songs" in a2.snapshot()
    assert "#1" in a2.pending_request("list").reply
    assert not a2.pending_request("clear", which="99").ok
    assert a2.pending_request("clear", which="favourite").ok
    assert a2.mem.pending() == [] and "Unfinished" not in a2.snapshot()


# ---------- what failed is recorded where ideas can see it ----------
@pytest.mark.asyncio
async def test_a_failed_command_is_recorded_once_with_his_words():
    s = settings()
    hub = Hub(s, LibraryHome(s), Memory(":memory:"))
    hub.actions._sleep = no_wait
    hub.home.stalled.add(SB)
    phone = Client(FakeWS(), "phone"); await hub.join(phone)
    await hub.say(phone, "play")
    await done(hub.actions)
    f = hub.mem.failures()
    assert len(f) == 1 and f[0]["kind"] == "unconfirmed"     # the hub's copy of the same failure isn't added twice


def test_failures_dedupe_and_reject_junk():
    m = Memory(":memory:")
    assert m.add_failure("failed", "Spotify timed out", "play x")
    assert not m.add_failure("late", "Spotify timed out")
    assert not m.add_failure("nonsense", "x") and not m.add_failure("failed", "  ")
    assert [f["what"] for f in m.failures()] == ["Spotify timed out"]


@pytest.mark.asyncio
async def test_the_background_pass_files_letdowns_from_what_sterling_actually_did():
    mem = Memory(":memory:")
    for role, said, ago, acts in [("user", "play my favourite songs on shuffle", 1300, None),
                                  ("sterling", "Your liked songs are playing.", 1290, [{"r": "Playing Liked Songs GG on Soundbar.", "ok": True}]),
                                  ("user", "is it meant to be playing", 1250, None),
                                  ("sterling", "It should be.", 1240, None)]:
        mid = mem.log("phone" if role == "user" else "sterling", role, said, actions=acts)
        mem._q("update messages set ts=? where id=?", (time.time() - ago, mid))
    s = settings(anthropic_key="x")
    out = {"add_facts": [], "update_facts": [], "add_rules": [], "summary": "",
           "letdowns": [{"request": "play my favourite songs on shuffle",
                         "what": "Played Liked Songs GG instead of his Favourite Songs playlist, and it wasn't playing."}]}
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=FakeClaude([resp("end_turn", text(json.dumps(out)))]))
    mp = MemoryPass(mem, b, s)
    changed = await mp.run()
    assert changed["letdowns"] == 1
    sent = b.client.calls[0]["messages"][0]["content"]
    assert "[did: Playing Liked Songs GG on Soundbar.]" in sent
    assert mem.failures()[0]["kind"] == "letdown"


# ---------- ideas start from what went wrong ----------
def ideas_hub(tmp_path, *replies):
    s = settings(anthropic_key="x")
    hub = Hub(s, LibraryHome(s), Memory(":memory:"), upgrades=Upgrades(tmp_path / "upgrades"))
    hub.brain.client = IdeasClaude(*replies)
    return hub


@pytest.mark.asyncio
async def test_ideas_are_told_what_went_wrong_first(tmp_path):
    hub = ideas_hub(tmp_path, reply(IDEAS))
    hub.mem.add_failure("unconfirmed", "Favourite Songs was accepted for Soundbar, but it isn't playing.", "play favourite songs")
    await hub.ideas.generate()
    call = hub.brain.client.calls[0]
    facts = call["messages"][0]["content"]
    assert "What went wrong recently" in facts and "unconfirmed] Favourite Songs was accepted" in facts
    assert '(he asked: "play favourite songs")' in facts
    assert "go\nafter the cause" in call["system"] or "go after the cause" in call["system"].replace("\n", " ")


def test_a_new_failure_brings_ideas_forward(tmp_path):
    hub = ideas_hub(tmp_path)
    hub.mem.replace_ideas([{"title": "Something", "why": "w", "details": "d"}])
    batch = hub.mem.last_ideas_batch()
    from sterling import ideas as ideas_mod
    later = batch + ideas_mod.FAILURE_GAP + 60
    assert not hub.ideas.stale(later)
    hub.mem.add_failure("late", "The music didn't start.")
    assert hub.ideas.stale(later)
