"""A named song is looked up first, so Claude picks the version: never whatever cover Spotify lists first."""
import pytest

from sterling.actions import Actions, song_label, song_marks
from sterling.brain import Brain
from sterling.home import FakeHome, HomeError
from sterling.memory import Memory
from helpers import Block, FakeClaude, resp, settings

SPK = "media_player.demo_speaker"


def song(uri, name, artist, album, year=None, version=""):
    return {"uri": f"spotify://track/{uri}", "name": name, "version": version, "artists": [{"name": artist}],
            "album": {"name": album, **({"year": year} if year else {})}}


HALLELUJAH = [song("k", "Hallelujah (Karaoke Version)", "Sing King", "Karaoke Hits", 2015),
              song("p", "Hallelujah", "Pentatonix", "A Pentatonix Christmas", 2016),
              song("l", "Hallelujah", "Leonard Cohen", "Live in London", 2009, "Live"),
              song("c", "Hallelujah", "Leonard Cohen", "Various Positions", 1984),
              song("b", "Hallelujah", "Jeff Buckley", "Grace", 1994)]


def make(tracks=HALLELUJAH):
    s = settings(anthropic_key="x")
    home, mem = FakeHome(s), Memory(":memory:")
    async def search(entry, query, media_type=None, limit=5):
        home.calls.append(("music_search", entry, query, media_type))
        return {"tracks": tracks}
    home.music_search = search
    return Actions(home, mem, s), home, mem, s


def played(home):
    return [c for c in home.calls if c[0] == "play_music"]


def call(i, **args):
    return resp("tool_use", Block(type="tool_use", id=f"t{i}", name="play_music", input=args))


@pytest.mark.asyncio
async def test_claude_sees_the_versions_first_and_the_one_it_picks_is_played():
    a, home, mem, s = make()
    fake = FakeClaude([call(1, query="Hallelujah", media_type="track"), call(2, query="Hallelujah", uri="spotify://track/c"),
                       resp("end_turn", Block(type="text", text="Leonard Cohen's original, from Various Positions."))])
    mem.log("phone", "user", "play Hallelujah")
    r = await Brain(a, mem, s, client=fake).respond("play Hallelujah")
    assert r.reply == "Leonard Cohen's original, from Various Positions."   # two steps work as a chat's first message too
    listed = next(m["content"][0]["content"] for m in fake.calls[1]["messages"]
                  if m["role"] == "user" and isinstance(m["content"], list) and m["content"][0]["type"] == "tool_result")
    assert listed.startswith("Nothing is playing yet.") and "ask him briefly" in listed
    assert "- Hallelujah by Leonard Cohen, from the album Various Positions (1984) uri=spotify://track/c\n" in listed
    assert "[looks live] uri=spotify://track/l" in listed and "[looks karaoke] uri=spotify://track/k" in listed
    assert played(home) == [("play_music", SPK, "spotify://track/c", "track", False)]
    assert r.actions == [{"r": "Searched Spotify for 'Hallelujah'.", "ok": True},
                         {"r": "Playing Hallelujah by Leonard Cohen, from the album Various Positions (1984) on Demo speaker.", "ok": True}]


@pytest.mark.asyncio
async def test_when_claude_asks_which_one_nothing_plays():
    a, home, mem, s = make()
    fake = FakeClaude([call(1, query="Hallelujah"), resp("end_turn", Block(type="text", text="Leonard Cohen's or Jeff Buckley's?"))])
    mem.log("phone", "user", "play Hallelujah")
    r = await Brain(a, mem, s, client=fake).respond("play Hallelujah")
    assert r.reply == "Leonard Cohen's or Jeff Buckley's?" and not r.changed and not played(home)


@pytest.mark.asyncio
async def test_only_a_listed_song_plays_and_a_failed_or_empty_search_plays_nothing():
    a, home, _, _ = make()
    assert not (await a.choose_music("Hallelujah", uri="spotify://track/made-up")).ok
    a2, home2, _, _ = make([])
    r = await a2.choose_music("Hallelujah", "track")
    assert not r.ok and "no song matching" in r.reply
    async def down(*_, **__): raise HomeError("down")
    home2.music_search = down
    assert not (await a2.choose_music("Hallelujah", "track")).ok
    assert not played(home) and not played(home2)


@pytest.mark.asyncio
async def test_artists_albums_and_his_own_playlists_still_play_straight_away():
    a, home, _, _ = make()
    await a.choose_music("Arctic Monkeys", "artist"); await a.choose_music("AM", "album"); await a.choose_music("my gym playlist")
    assert [c[2] for c in played(home)] == ["Arctic Monkeys", "AM", "library://playlist/2"]
    assert not [c for c in home.calls if c[0] == "music_search"]


@pytest.mark.asyncio
async def test_a_chosen_song_can_be_queued_and_is_named_in_full():
    a, home, _, _ = make()
    await a.choose_music("Hallelujah", "track")
    r = await a.choose_music("Hallelujah", enqueue="next", uri="spotify://track/b")
    assert r.reply == "Hallelujah by Jeff Buckley, from the album Grace (1994) will play next on Demo speaker."
    assert played(home) == [("play_music", SPK, "spotify://track/b", "track", False, "next")]


@pytest.mark.parametrize("x, marks", [
    (song("1", "Live Forever", "Oasis", "Definitely Maybe"), []),
    (song("2", "Live and Let Die", "Wings", "Live and Let Die"), []),
    (song("3", "Dreams - 2004 Remaster", "Fleetwood Mac", "Rumours"), ["remastered"]),
    (song("4", "Creep (Live at Glastonbury)", "Radiohead", "Creep"), ["live"]),
    (song("5", "About a Girl", "Nirvana", "MTV Unplugged in New York"), ["live"]),
    (song("6", "Yesterday", "The Beatles Tribute Band", "Yesterday"), ["cover"]),
    (song("7", "Creep (Originally Performed by Radiohead) [Karaoke]", "Sing King", "Hits"), ["cover", "karaoke"]),
])
def test_versions_are_marked(x, marks):
    assert song_marks(x) == marks


def test_a_song_with_no_album_or_year_says_so():
    assert song_label({"name": "Creep", "artists": [{"name": "Radiohead"}], "album": None}) == "Creep by Radiohead, album not given"
