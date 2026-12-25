"""Music asked for just after Music Assistant restarts waits for Spotify to reconnect, instead of failing."""
import pytest

from sterling.actions import Actions
from sterling.home import FakeHome, HomeError
from sterling.memory import Memory
from helpers import settings


def make(back_after=None):
    """Spotify is reconnecting, and is back after this many (pretend) seconds, or never. Returns the seconds waited too."""
    s = settings()
    home, waited = FakeHome(s), []
    home.spotify_up = False
    a = Actions(home, Memory(":memory:"), s)

    async def sleep(seconds):
        waited.append(seconds)
        home.spotify_up = back_after is not None and sum(waited) >= back_after
    a._sleep = sleep
    return a, home, waited


def played(home):
    return [c[2] for c in home.calls if c[0] == "play_music"]


@pytest.mark.asyncio
async def test_music_waits_for_spotify_to_come_back_after_ten_seconds():
    a, home, waited = make(back_after=10)
    r = await a.play_music("Arctic Monkeys", "artist")
    assert r.ok and r.reply == "Playing Arctic Monkeys on Demo speaker." and played(home) == ["Arctic Monkeys"]
    assert waited[:4] == [3, 3, 3, 3] and 3 not in waited[4:]   # tried until it was back, then no more (what follows is FOLLOW_DELAY)
    assert not a.mem.pending()


@pytest.mark.asyncio
async def test_if_spotify_never_comes_back_it_is_noted_once_and_said():
    a, home, waited = make()
    r = await a.play_music("Arctic Monkeys", "artist")
    assert not r.ok and "still reconnecting" in r.reply and "another go" in r.reply and "(#1)" in r.reply
    assert sum(waited) == 30 and not played(home)
    assert [x["text"] for x in a.mem.pending()] == ["Play Arctic Monkeys on Demo speaker: Spotify is still reconnecting"]
    assert "(#1)" in (await a.play_music("Arctic Monkeys", "artist")).reply and len(a.mem.pending()) == 1


@pytest.mark.asyncio
async def test_a_note_from_a_private_chat_stays_private():
    a, _, _ = make()
    a.asker = ("phone", True, False)
    await a.play_music("Arctic Monkeys", "artist")
    assert len(a.mem.pending()) == 1 and not a.mem.pending(include_private=False)


@pytest.mark.asyncio
async def test_looking_up_a_song_and_queueing_wait_too():
    a, home, _ = make(back_after=10)
    assert "Nothing is playing yet" in (await a.choose_music("Dreams", "track")).reply
    a, home, _ = make()
    r = await a.choose_music("Dreams", "track")
    assert not r.ok and "still reconnecting" in r.reply and not [c for c in home.calls if c[0] == "music_search"]
    assert not (await a.play_music("Rumours", "album", enqueue="add")).ok and not played(home)
    assert len(a.mem.pending()) == 2


@pytest.mark.asyncio
async def test_a_radio_station_does_not_wait_for_spotify():
    a, home, _ = make()
    assert (await a.play_music("BBC Radio 6", "radio")).ok and played(home) == ["BBC Radio 6"]


@pytest.mark.asyncio
@pytest.mark.parametrize("comes_back", [True, False])
async def test_the_retry_after_sterling_restarts_music_assistant_waits_for_spotify(comes_back):
    a, home, waited = make(back_after=10 if comes_back else None)
    home.spotify_up, real, asked = True, home.play_music, []

    async def stuck_once(entity, query, media_type=None, radio=False, enqueue="replace"):
        asked.append(home.spotify_up)
        if len(asked) == 1:
            raise HomeError("music_assistant.play_media: ReadTimeout")
        await real(entity, query, media_type, radio, enqueue)

    class Restarts:
        async def ask(self, op, **_):
            home.spotify_up = False
            return {"ok": True}
    home.play_music, a.host = stuck_once, Restarts()
    r = await a.play_music("Arctic Monkeys", "artist")
    assert r.ok is comes_back and asked == ([True, True] if comes_back else [True])
    assert len(a.mem.pending()) == (0 if comes_back else 1)
