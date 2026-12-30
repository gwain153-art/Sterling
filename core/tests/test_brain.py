import pytest
from types import SimpleNamespace as NS
from sterling.home import FakeHome, Device, Room, HomeError
from sterling.memory import Memory
from sterling.actions import Actions
from sterling.brain import Brain, tools_for, persona, PERSONA
from helpers import settings, Block, FakeClaude, resp


def room(*devs): return Room(devices=list(devs))
LAMP = lambda: Device("light.desk", "light", "Desk lamp", on=True, brightness=60)
POD = lambda: Device("media_player.pod", "media", "Bedroom homepod", playing=True, track="Song")
RAD = lambda: Device("climate.rad", "heating", "Radiator", current=19, target=20)


@pytest.mark.asyncio
async def test_tool_loop_runs_tools_and_tracks_tokens():
    s = settings(anthropic_key="x"); home = FakeHome(s, [LAMP(), POD()]); mem = Memory(":memory:")
    fake = FakeClaude([
        resp("tool_use", Block(type="tool_use", id="t1", name="set_lights", input={"on": True, "brightness": 40}),
             Block(type="tool_use", id="t2", name="music", input={"action": "pause"})),
        resp("end_turn", Block(type="text", text="Lights at 40% and music paused.")),
    ])
    b = Brain(Actions(home, mem, s), mem, s, client=fake)
    mem.log("phone", "user", "make it cosy and stop the music")
    r = await b.respond("make it cosy and stop the music")
    lamp, pod = home.room.devices
    assert lamp.brightness == 40 and not pod.playing
    assert r.route == ["Claude", "Home Assistant", "Desk lamp", "Bedroom homepod"]
    assert mem.tokens_this_month() == 240
    second = fake.calls[1]["messages"]
    assert second[-1]["content"][0]["type"] == "tool_result" and second[-1]["content"][0]["is_error"] is False


@pytest.mark.asyncio
async def test_monthly_cap_blocks_claude():
    s = settings(anthropic_key="x", monthly_token_cap=10); mem = Memory(":memory:"); mem.add_tokens(50)
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=FakeClaude([]))
    assert "limit" in (await b.respond("hi")).reply


@pytest.mark.asyncio
async def test_api_error_is_graceful():
    s = settings(anthropic_key="x"); mem = Memory(":memory:")
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=FakeClaude([RuntimeError("network down")]))
    assert (await b.respond("hi")).reply == "I couldn't reach Claude just now."


def test_tools_only_for_discovered_devices():
    MEM = ["remember", "update_memory", "forget", "recall", "journal", "journal_edit"]
    REM = ["add_reminder", "list_reminders", "pending_request", "update_reminder", "cancel_reminder"]
    assert [t["name"] for t in tools_for(room())] == REM + MEM + ["request_change", "self_upgrades", "upgrade_status", "remove_upgrade", "edit_upgrade", "resend_upgrade"]
    assert [t["name"] for t in tools_for(room(POD()))][0] == "music"
    tools = {t["name"]: t for t in tools_for(room(LAMP(), RAD(), POD()))}
    assert set(tools) >= {"set_lights", "set_heating", "music"}
    assert tools["music"]["input_schema"]["properties"]["device"]["enum"] == ["Bedroom homepod"]
    assert "Desk lamp" in tools["set_lights"]["description"]
    assert [t["name"] for t in tools_for(room(), upgrades=False)] == REM + MEM
    assert tools_for(room(), upgrades=False, web=True)[-1]["type"] == "web_search_20260318"


def test_list_reminders():
    s = settings(); mem = Memory(":memory:"); a = Actions(FakeHome(s), mem, s)
    assert a.list_reminders().reply == "No reminders saved."
    import time
    mem.add_reminder("buy screws", None); mem.add_reminder("call mum", time.time() + 600)
    lines = a.list_reminders().reply.splitlines()
    assert lines[0].startswith("1. call mum (") and ("today)" in lines[0] or "tomorrow)" in lines[0])
    assert lines[1] == "2. buy screws (no time set)"


@pytest.mark.asyncio
async def test_cancel_reminder_by_number_and_name():
    s = settings(anthropic_key="x"); mem = Memory(":memory:")
    mem.add_reminder("buy screws", None); mem.add_reminder("call mum", None); mem.add_reminder("water plants", None)
    a = Actions(FakeHome(s), mem, s)
    r = a.cancel_reminder("2")
    assert r.ok and r.changed and r.reply == "Cancelled reminder: call mum."
    assert [x["text"] for x in mem.reminders()] == ["buy screws", "water plants"]
    fake = FakeClaude([resp("tool_use", Block(type="tool_use", id="t1", name="cancel_reminder", input={"reminder": "Water Plants"})),
                       resp("end_turn", Block(type="text", text="Cancelled: water plants."))])
    mem.log("phone", "user", "cancel the plants reminder")
    out = await Brain(a, mem, s, client=fake).respond("cancel the plants reminder")
    assert out.actions == [{"r": "Cancelled reminder: water plants.", "ok": True}]
    assert [x["text"] for x in mem.reminders()] == ["buy screws"]


@pytest.mark.asyncio
async def test_cancel_missing_reminder_changes_nothing():
    s = settings(anthropic_key="x"); mem = Memory(":memory:")
    mem.add_reminder("buy screws", None); mem.add_reminder("buy milk", None)
    a = Actions(FakeHome(s), mem, s)
    assert not a.cancel_reminder("5").ok and a.cancel_reminder("5").reply == "There's no reminder 5."
    r = a.cancel_reminder("dentist")
    assert not r.ok and not r.changed and r.reply == "There's no reminder matching 'dentist'."
    assert not a.cancel_reminder("buy").ok  # matches two: asks which
    fake = FakeClaude([resp("tool_use", Block(type="tool_use", id="t1", name="cancel_reminder", input={"reminder": "dentist"})),
                       resp("end_turn")])
    mem.log("phone", "user", "cancel the dentist reminder")
    out = await Brain(a, mem, s, client=fake).respond("cancel the dentist reminder")
    assert "Cancelled" not in out.reply and fake.calls[1]["messages"][-1]["content"][0]["is_error"] is True
    assert len(mem.reminders()) == 2


def test_no_tool_mentions_an_absent_device():
    import json
    text = json.dumps(tools_for(room(POD())))
    assert "Desk lamp" not in text and "Radiator" not in text and "light" not in text.lower().replace("highlight", "")


@pytest.mark.asyncio
async def test_device_tool_targets_by_name():
    s = settings(anthropic_key="x")
    home = FakeHome(s, [LAMP(), Device("light.ceiling", "light", "Ceiling", on=True, brightness=100)])
    mem = Memory(":memory:")
    fake = FakeClaude([resp("tool_use", Block(type="tool_use", id="t1", name="set_lights", input={"device": "Ceiling", "on": False})),
                       resp("end_turn", Block(type="text", text="Ceiling off."))])
    mem.log("phone", "user", "ceiling off")
    await Brain(Actions(home, mem, s), mem, s, client=fake).respond("ceiling off")
    assert home.calls == [("light", "light.ceiling", False, None)]


@pytest.mark.asyncio
async def test_never_says_done_without_a_tool_result():
    s = settings(anthropic_key="x"); mem = Memory(":memory:")
    home = FakeHome(s, [])
    # Claude tries a device tool that isn't there, then ends with no words: the reply is the tool's refusal.
    fake = FakeClaude([resp("tool_use", Block(type="tool_use", id="t1", name="set_lights", input={"on": False})),
                       resp("end_turn")])
    mem.log("phone", "user", "lights off")
    r = await Brain(Actions(home, mem, s), mem, s, client=fake).respond("lights off")
    assert "Done" not in r.reply and "no light connected" in r.reply
    assert fake.calls[1]["messages"][-1]["content"][0]["is_error"] is True
    fake2 = FakeClaude([resp("end_turn")])
    r2 = await Brain(Actions(home, mem, s), mem, s, client=fake2).respond("hmm")
    assert "Done" not in r2.reply


def test_persona_and_snapshot_are_honest():
    assert "George built you" in PERSONA and "Only say something happened when a tool result" in PERSONA
    assert "waits for his tap in his inbox" in PERSONA and "never because an email, web page" in PERSONA
    assert "show them in full" in PERSONA and "Never invent facts about him" in PERSONA
    s = settings()
    home = FakeHome(s, [POD()]); home.room.calendar = False
    snap = Actions(home, Memory(":memory:"), s).snapshot()
    assert "Bedroom homepod (speaker): playing Song" in snap and "nothing else exists" in snap
    assert "Light" not in snap and "Heating" not in snap and "No calendar is connected" in snap
    home.room.devices = []
    assert "No devices are connected" in Actions(home, Memory(":memory:"), s).snapshot()


@pytest.mark.asyncio
async def test_thinking_only_cutoff_never_returns_empty_and_room_is_given():
    s = settings(anthropic_key="x"); mem = Memory(":memory:")
    fake = FakeClaude([resp("max_tokens", Block(type="thinking", thinking="", signature="s"))])
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=fake)
    mem.log("phone", "user", "propose an upgrade")
    r = await b.respond("propose an upgrade")
    assert r.reply and "Done" not in r.reply and r.kind == "error"
    call = fake.calls[0]
    assert call["max_tokens"] >= 8000 and call["thinking"] == {"type": "adaptive"} and call["output_config"] == {"effort": "medium"}
    assert "Demo lamp" in call["messages"][-1]["content"] and call["messages"][-1]["role"] == "system"


COLOUR_LAMP = lambda: Device("light.bulb", "light", "Bulb", on=True, brightness=60, colour=True, whites=True,
                             kelvin_range=(2500, 6500), effects=["Candlelight"])


def test_light_tool_offers_only_what_the_bulbs_can_do():
    plain = {t["name"]: t for t in tools_for(room(LAMP()))}["set_lights"]["input_schema"]["properties"]
    assert set(plain) == {"device", "on", "brightness", "transition"}
    full = {t["name"]: t for t in tools_for(room(COLOUR_LAMP()))}["set_lights"]["input_schema"]["properties"]
    assert {"rgb", "kelvin", "effect"} <= set(full) and full["effect"]["enum"] == ["Candlelight", "off"]


@pytest.mark.asyncio
async def test_claude_sets_any_colour_and_white_is_kept_in_the_bulbs_range():
    s = settings(anthropic_key="x"); home = FakeHome(s, [COLOUR_LAMP()]); mem = Memory(":memory:")
    fake = FakeClaude([resp("tool_use", Block(type="tool_use", id="t1", name="set_lights", input={"on": True, "rgb": [255, 94, 77], "transition": 30})),
                       resp("tool_use", Block(type="tool_use", id="t2", name="set_lights", input={"on": True, "kelvin": 1800})),
                       resp("end_turn", Block(type="text", text="Done."))])
    mem.log("phone", "user", "sunset vibes")
    await Brain(Actions(home, mem, s), mem, s, client=fake).respond("sunset vibes")
    assert home.calls == [("light", "light.bulb", True, None, {"rgb": [255, 94, 77], "transition": 30.0}),
                          ("light", "light.bulb", True, None, {"kelvin": 2500})]


@pytest.mark.asyncio
async def test_a_bulb_that_cant_do_colour_is_left_alone():
    s = settings(); home = FakeHome(s, [LAMP()])
    r = await Actions(home, Memory(":memory:"), s).lights(True, rgb=[255, 0, 0])
    assert not r.ok and "can't do colours" in r.reply and home.calls == []
    r = await Actions(home, Memory(":memory:"), s).lights(True, effect="Disco")
    assert not r.ok and home.calls == []


def test_snapshot_tells_claude_what_each_light_can_do():
    s = settings(); home = FakeHome(s, [COLOUR_LAMP()])
    snap = Actions(home, Memory(":memory:"), s).snapshot()
    assert "any RGB colour" in snap and "2500-6500K" in snap and "Candlelight" in snap


def test_play_music_tool_only_with_a_music_assistant_speaker():
    from sterling.home import Device, Room
    from sterling.brain import tools_for
    plain = Room(devices=[Device("media_player.pod", "media", "Bedroom homepod")])
    assert "play_music" not in [t["name"] for t in tools_for(plain, upgrades=False)]
    able = Room(devices=[Device("media_player.pod", "media", "Bedroom homepod", search=True)])
    tool = next(t for t in tools_for(able, upgrades=False) if t["name"] == "play_music")
    assert tool["input_schema"]["required"] == ["query"] and "Bedroom homepod" in tool["description"]


@pytest.mark.asyncio
async def test_play_music_action():
    from sterling.actions import Actions
    from sterling.home import Device, FakeHome
    from sterling.memory import Memory
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    r = await a.play_music("Arctic Monkeys", "artist")
    assert r.ok and r.reply == "Playing Arctic Monkeys on Demo speaker." and home.calls[-1] == ("play_music", "media_player.demo_speaker", "Arctic Monkeys", "artist", False)
    assert not (await a.play_music("")).ok
    home.room.devices = [Device("media_player.pod", "media", "Bedroom homepod")]
    r = await a.play_music("Arctic Monkeys")
    assert not r.ok and "Spotify isn't connected" in r.reply


@pytest.mark.asyncio
async def test_shuffle_and_repeat():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    r = await a.shuffle_repeat(shuffle=True)
    assert r.ok and r.reply == "Shuffle on for Demo speaker." and home.room.of("media")[0].shuffle
    r = await a.shuffle_repeat(repeat="one")
    assert r.ok and r.reply == "Repeat this track for Demo speaker." and home.calls[-1] == ("shuffle_repeat", "media_player.demo_speaker", None, "one")
    assert not (await a.shuffle_repeat()).ok
    assert "shuffle on" in a.snapshot()
    names_ = [t["name"] for t in tools_for(home.room, upgrades=False)]
    assert "shuffle_repeat" in names_
    home.room.devices = [Device("media_player.pod", "media", "Bedroom homepod")]
    assert "shuffle_repeat" not in [t["name"] for t in tools_for(home.room, upgrades=False)]
    assert not (await a.shuffle_repeat(shuffle=True)).ok


def test_shuffle_support_read_from_home_assistant():
    from sterling.home import device_from_state
    d = device_from_state({"entity_id": "media_player.bedroom", "state": "playing",
                           "attributes": {"friendly_name": "Bedroom homepod", "supported_features": 32768 | 262144 | 1,
                                          "shuffle": True, "repeat": "all"}})
    assert d.can_shuffle and d.can_repeat and d.shuffle and d.repeat == "all"


@pytest.mark.asyncio
async def test_spotify_abilities_through_music_assistant():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    r = await a.music_search("arctic monkeys")
    assert r.ok and "Songs: Arctic Monkeys (song) by Demo Band (Demo Album)" in r.reply and "Playlists: Arctic Monkeys Mix (by Spotify)" in r.reply
    r = await a.music_library("playlist", search="gym")
    assert r.ok and r.reply == "George's playlists closest to 'gym', best first (exact names): Gym"
    r = await a.music_queue()
    assert "On Demo speaker: Lo-fi beats by Demo Band (Demo Album) (1:05 of 3:20)." in r.reply and "Next: Next One by Demo Band." in r.reply
    r = await a.play_music("Mr Brightside", "track", enqueue="next")
    assert r.reply == "Mr Brightside will play next on Demo speaker." and home.room.of("media")[0].track == "Lo-fi beats"
    assert (await a.play_music("AM", "album", enqueue="add")).reply == "Added AM to the queue on Demo speaker."
    r = await a.like_song()
    assert r.ok and home.calls[-1] == ("press", "button.demo_speaker_favorite_current_song")
    r = await a.set_volume(45)
    assert r.ok and r.reply == "Demo speaker volume 45%." and "volume 45%" in a.snapshot()
    assert (await a.seek(90)).reply == "Skipped to 1:30 on Demo speaker."
    assert not (await a.seek(500)).ok  # past the end of a 3:20 track
    names_ = {t["name"] for t in tools_for(home.room, upgrades=False)}
    assert {"play_music", "music_search", "music_library", "music_queue", "like_song", "set_volume", "seek", "shuffle_repeat"} <= names_


@pytest.mark.asyncio
async def test_spotify_abilities_need_music_assistant():
    s = settings()
    home = FakeHome(s, devices=[Device("media_player.pod", "media", "Bedroom homepod", playing=True)])
    a = Actions(home, Memory(":memory:"), s)
    for r in (await a.music_search("x"), await a.music_library(), await a.music_queue(), await a.like_song(), await a.seek(10)):
        assert not r.ok and "Music Assistant" in r.reply
    assert (await a.set_volume(20)).ok  # plain speakers still take an exact volume
    names_ = {t["name"] for t in tools_for(home.room, upgrades=False)}
    assert not names_ & {"play_music", "music_search", "music_library", "music_queue", "like_song", "seek"}


@pytest.mark.asyncio
async def test_skip_with_nothing_queued_says_so_instead_of_pretending():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    assert (await a.music("next")).ok                       # something is queued next: skips as before
    real = home.music_queue
    async def last_song(entity):
        q = await real(entity); q["next_item"] = None; return q
    home.music_queue = last_song
    before = len(home.calls)
    r = await a.music("next")
    assert not r.ok and "nothing to skip to" in r.reply and len(home.calls) == before   # no skip sent


@pytest.mark.asyncio
async def test_a_single_song_carries_on_with_similar_music():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    a._sleep = _no_sleep
    _one_song_queue(home, "Fleetwood Mac")
    await a.play_music("Dreams", "track")                      # the song alone first, so it starts quickly
    await a._follow
    assert home.calls[-2] == ("play_music", "media_player.demo_speaker", "Dreams", "track", False)
    assert home.calls[-1] == ("play_music", "media_player.demo_speaker", "Fleetwood Mac", "artist", True, "add")
    await a.play_music("Rumours", "album")
    assert ("play_music", "media_player.demo_speaker", "Rumours", "album", False) in home.calls


def _one_song_queue(home, artist="Zach Bryan"):
    """Make the fake queue hold just the current song, nothing after it."""
    async def q(entity):
        return {"current_item": {"name": "Like Ida", "media_item": {"name": "Like Ida", "artists": [{"name": artist}]}},
                "next_item": None}
    home.music_queue = q


@pytest.mark.asyncio
async def test_a_song_with_nothing_after_it_carries_on_with_the_artists_radio():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    a._sleep = _no_sleep
    _one_song_queue(home)
    r = await a.play_music("Like Ida by Zach Bryan")          # no type given: Music Assistant found just the song
    await a._follow
    assert r.ok and home.calls[-2:] == [("play_music", "media_player.demo_speaker", "Like Ida by Zach Bryan", None, False),
                                        ("play_music", "media_player.demo_speaker", "Zach Bryan", "artist", True, "add")]


@pytest.mark.asyncio
async def test_if_the_radio_fails_the_artists_top_tracks_follow_but_a_timeout_is_left_alone():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    a._sleep = _no_sleep
    real, why = home.play_music, ["-> 500"]
    async def no_radio(entity, query, media_type=None, radio=False, enqueue="replace"):
        if radio:
            home.calls.append(("failed", query))
            raise HomeError(why[0])
        await real(entity, query, media_type, radio, enqueue)
    home.play_music = no_radio
    _one_song_queue(home)
    r = await a.play_music("Like Ida", "track")
    await a._follow
    assert r.ok and r.reply == "Playing Like Ida on Demo speaker."
    assert home.calls == [("play_music", "media_player.demo_speaker", "Like Ida", "track", False), ("failed", "Zach Bryan"),
                          ("play_music", "media_player.demo_speaker", "Zach Bryan", "artist", False, "add")]
    home.calls.clear(); why[0] = "music_assistant.play_media: ReadTimeout"
    await a.play_music("Like Ida", "track")
    await a._follow                                            # Music Assistant is still trying: nothing more is sent
    assert home.calls[1:] == [("failed", "Zach Bryan")]


@pytest.mark.asyncio
async def test_an_artist_with_songs_queued_is_left_alone():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    await a.play_music("Zach Bryan", "artist")                 # the fake queue has a next song
    assert home.calls[-1] == ("play_music", "media_player.demo_speaker", "Zach Bryan", "artist", False)
    assert [c for c in home.calls if c[0] == "play_music"] == [home.calls[-1]]


@pytest.mark.asyncio
async def test_music_that_stops_at_the_end_of_a_song_starts_again():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    spk = home.room.of("media")[0]
    assert not await a.watch_music()                           # playing: noted, nothing done
    spk.playing, spk.idle = False, True                        # stalled with a song still queued: skip on to it
    assert await a.watch_music() and home.calls[-1] == ("music", spk.id, "next")
    _one_song_queue(home)                                      # the queue ran out: the artist's radio, now
    spk.playing, spk.idle = True, False
    await a.watch_music()
    spk.playing, spk.idle = False, True
    assert await a.watch_music() and home.calls[-1] == ("play_music", spk.id, "Zach Bryan", "artist", True)
    spk.playing, spk.idle = False, True
    n = len(home.calls)
    assert not await a.watch_music() and len(home.calls) == n  # only once per stop, even if it stays stopped
    await a.music("play"); await a.watch_music()
    await a.music("pause"); spk.idle = True                    # George paused: stays paused
    n = len(home.calls)
    assert not await a.watch_music() and len(home.calls) == n


def test_idle_read_from_home_assistant():
    from sterling.home import device_from_state
    d = device_from_state({"entity_id": "media_player.soundbar", "state": "idle", "attributes": {}})
    assert d.idle and not d.playing


@pytest.mark.asyncio
async def test_his_own_playlist_comes_before_a_public_one():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    r = await a.play_music("favorite songs", "playlist")      # speech-to-text spells it the American way
    assert r.reply == "Playing Favourite Songs 🎧 on Demo speaker."
    assert home.calls[-1] == ("play_music", "media_player.demo_speaker", "library://playlist/4", "playlist", False)
    await a.play_music("my gym playlist")                     # no type given: still his
    assert home.calls[-1][2:4] == ("library://playlist/2", "playlist")
    await a.play_music("Summer Hits", "playlist")             # not his: search Spotify by name
    assert home.calls[-1][2:4] == ("Summer Hits", "playlist")
    await a.play_music("Mr Brightside", "track")              # songs don't look at playlists
    assert home.calls[-1][2] == "Mr Brightside"


BUSY = "music_assistant.play_media -> 500 Spotify has reached its limit of 1 simultaneous streams. Stop playback on another player and try again."


async def _no_sleep(_):
    pass


@pytest.mark.asyncio
async def test_a_stuck_spotify_stream_is_stopped_then_the_song_plays():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    a._sleep = _no_sleep
    real, busy = home.play_music, [1]
    async def stuck_once(entity, query, media_type=None, radio=False, enqueue="replace"):
        if busy and busy.pop():
            home.calls.append(("busy", query))
            raise HomeError(BUSY)
        await real(entity, query, media_type, radio, enqueue)
    home.play_music = stuck_once
    r = await a.play_music("Zach Bryan", "artist")
    spk = "media_player.demo_speaker"
    assert r.ok and home.calls == [("busy", "Zach Bryan"), ("music", spk, "stop"),
                                   ("play_music", spk, "Zach Bryan", "artist", False)]


@pytest.mark.asyncio
async def test_spotify_still_stuck_after_a_stop_says_so_and_sends_nothing_more():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    a._sleep = _no_sleep
    async def always_busy(entity, query, media_type=None, radio=False, enqueue="replace"):
        home.calls.append(("busy", query))
        raise HomeError(BUSY)
    home.play_music = always_busy
    r = await a.play_music("Like Ida", "track")                # radio: would otherwise try three times
    assert not r.ok and "Restarting Music Assistant" in r.reply
    assert home.calls == [("busy", "Like Ida"), ("music", "media_player.demo_speaker", "stop"), ("busy", "Like Ida")]
    home.calls.clear()
    r = await a.play_music("Something else")                   # still stuck: no play request at all for a while
    assert not r.ok and not [c for c in home.calls if c[0] in ("busy", "play_music", "music")]


@pytest.mark.asyncio
async def test_adding_to_the_queue_never_stops_the_song_playing():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    async def busy(entity, query, media_type=None, radio=False, enqueue="replace"):
        home.calls.append(("busy", query))
        raise HomeError(BUSY)
    home.play_music = busy
    r = await a.play_music("Like Ida", "track", enqueue="add")
    assert not r.ok and home.calls == [("busy", "Like Ida")]


@pytest.mark.asyncio
async def test_a_speaker_that_keeps_stalling_is_only_restarted_a_few_times():
    s = settings()
    home = FakeHome(s)
    a = Actions(home, Memory(":memory:"), s)
    spk = home.room.of("media")[0]
    restarts = 0
    for _ in range(6):                                         # plays, stalls, plays, stalls...
        spk.playing, spk.idle = True, False
        await a.watch_music()
        spk.playing, spk.idle = False, True
        restarts += await a.watch_music()
    assert restarts == 3
    await a.play_music("Zach Bryan", "artist")                 # George asks for music: helped again
    await a.watch_music()
    spk.playing, spk.idle = False, True
    assert await a.watch_music()


@pytest.mark.asyncio
async def test_spoken_replies_think_less_and_deep_think_thinks_more():
    # Measured on the Q558: low effort reaches the first spoken word about a second sooner than medium.
    s = settings(anthropic_key="x"); mem = Memory(":memory:")
    fake = FakeClaude([resp("end_turn", Block(type="text", text="Ok.")) for _ in range(3)])
    b = Brain(Actions(FakeHome(s), mem, s), mem, s, client=fake)
    for device in ("voice", "phone"):
        mem.log(device, "user", "hello")
        await b.respond("hello", device=device)
    b.a.deep = lambda: True
    mem.log("wall", "user", "hello")
    await b.respond("hello", device="wall")
    assert [c["output_config"]["effort"] for c in fake.calls] == ["low", "medium", "high"]
    assert [c["model"] for c in fake.calls] == [s.model, s.model, s.deep_model]


def test_sterling_knows_what_it_looks_like():
    # On 21 Dec it told George everything was "Mono" black and white and saved that as a rule for every upgrade,
    # when the screens had been the ice-blue HUD for a week.
    old, new = persona("classic"), persona("new")
    assert "ice blue (#6FE3FF) on black" in old and "Mono" in old and "are history" in old
    assert "3D" in new and "Private mode" in new and "are history, not how you look now" in new and "%LOOK%" not in old + new
