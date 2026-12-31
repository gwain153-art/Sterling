import json, httpx, pytest
from sterling.home import HomeAssistant
from helpers import settings, fake_ha_handler


def ha(s, handler):
    return HomeAssistant(s, httpx.AsyncClient(base_url="http://ha", headers={"Authorization": "Bearer tok"},
                                              transport=httpx.MockTransport(handler)))


STATES = {
    "light.desk": {"state": "on", "attributes": {"brightness": 128, "friendly_name": "Desk lamp"}},
    "climate.rad": {"state": "heat", "attributes": {"current_temperature": 18.5, "temperature": 20, "friendly_name": "Radiator"}},
    "media_player.pod": {"state": "playing", "attributes": {"media_title": "Song", "media_artist": "Band", "friendly_name": "Bedroom homepod"}},
    "remote.pod": {"state": "on", "attributes": {"friendly_name": "Bedroom homepod"}},
    "light.kitchen": {"state": "on", "attributes": {"friendly_name": "Kitchen light"}},
}
AREAS = {"bedroom": ["light.desk", "climate.rad", "media_player.pod", "remote.pod"], "kitchen": ["light.kitchen"]}


@pytest.mark.asyncio
async def test_area_discovery_uses_has_names_and_ignores_other_rooms():
    calls = []
    s = settings(ha_url="http://ha", ha_token="tok", area="bedroom", calendar_entity="calendar.me", notify_service="mobile_app_phone")
    h = ha(s, fake_ha_handler(STATES, AREAS, calls))
    r = await h.refresh()
    assert r.online and [(d.kind, d.name) for d in r.devices] == [("light", "Desk lamp"), ("heating", "Radiator"), ("media", "Bedroom homepod")]
    lamp, rad, pod = r.devices
    assert lamp.on and lamp.brightness == 50 and rad.current == 18.5 and rad.target == 20 and pod.track == "Song - Band"
    assert r.calendar and r.next_event == "Work"
    await h.set_light("light.desk", True, 30); await h.set_heating("climate.rad", 21); await h.music("media_player.pod", "next")
    await h.music("media_player.pod", "volume_up"); await h.music("media_player.pod", "volume_down"); await h.notify("hi")
    assert calls == [("/api/services/light/turn_on", {"entity_id": "light.desk", "brightness_pct": 30}),
                     ("/api/services/climate/set_temperature", {"entity_id": "climate.rad", "temperature": 21}),
                     ("/api/services/media_player/media_next_track", {"entity_id": "media_player.pod"}),
                     ("/api/services/media_player/volume_up", {"entity_id": "media_player.pod"}),
                     ("/api/services/media_player/volume_down", {"entity_id": "media_player.pod"}),
                     ("/api/services/notify/mobile_app_phone", {"title": "Sterling", "message": "hi"})]


@pytest.mark.asyncio
async def test_devices_appear_and_disappear_on_refresh_without_restart():
    states = {k: dict(v) for k, v in STATES.items()}
    areas = {"bedroom": ["media_player.pod"]}
    s = settings(ha_url="http://ha", ha_token="tok", area="bedroom")
    h = ha(s, fake_ha_handler(states, areas, []))
    assert [d.name for d in (await h.refresh()).devices] == ["Bedroom homepod"]
    areas["bedroom"].append("light.desk")                       # bulb added to the area in HA
    assert [d.name for d in (await h.refresh()).devices] == ["Desk lamp", "Bedroom homepod"]
    states["light.desk"] = {"state": "unavailable", "attributes": {"friendly_name": "Desk lamp"}}
    assert [d.name for d in (await h.refresh()).devices] == ["Bedroom homepod"]   # unplugged
    del states["media_player.pod"]
    r = await h.refresh()
    assert r.devices == [] and r.online and not r.calendar


@pytest.mark.asyncio
async def test_no_area_falls_back_to_entity_settings():
    s = settings(ha_url="http://ha", ha_token="tok", area="", light_entity="light.missing",
                 heating_entity="climate.rad", media_entity="media_player.pod")
    r = await ha(s, fake_ha_handler(STATES, AREAS, [])).refresh()
    assert [d.name for d in r.devices] == ["Radiator", "Bedroom homepod"]  # the missing light just isn't there


@pytest.mark.asyncio
async def test_unknown_area_means_no_devices():
    s = settings(ha_url="http://ha", ha_token="tok", area="attic")
    r = await ha(s, fake_ha_handler(STATES, AREAS, [])).refresh()
    assert r.online and r.devices == []


@pytest.mark.asyncio
async def test_offline_is_reported_not_raised_and_keeps_the_devices_as_they_were():
    up = {"on": True}
    base = fake_ha_handler(STATES, AREAS, [])
    def handler(req):
        if not up["on"]:
            raise httpx.ConnectError("refused")
        return base(req)
    s = settings(ha_url="http://ha", ha_token="tok", area="bedroom")
    h = ha(s, handler)
    assert len((await h.refresh()).devices) == 3
    up["on"] = False
    r = await h.refresh()
    assert r.online is False and len(r.devices) == 3   # their tiles say it's reconnecting, and a command can still try
    up["on"] = True
    assert (await h.refresh()).online


@pytest.mark.asyncio
async def test_light_capabilities_are_read_and_any_colour_is_sent():
    calls = []
    states = {"light.bulb": {"state": "on", "attributes": {
        "friendly_name": "Bulb", "brightness": 255, "supported_color_modes": ["color_temp", "hs"], "color_mode": "hs",
        "rgb_color": [255, 120, 30], "min_color_temp_kelvin": 2500, "max_color_temp_kelvin": 6500,
        "effect_list": ["Aurora", "Candlelight"], "effect": "off"}},
        "light.plain": {"state": "off", "attributes": {"friendly_name": "Plain", "supported_color_modes": ["brightness"]}}}
    h = ha(settings(ha_url="http://ha", ha_token="tok", area="bedroom"), fake_ha_handler(states, {"bedroom": list(states)}, calls))
    bulb, plain = (await h.refresh()).devices
    assert bulb.colour and bulb.whites and bulb.kelvin_range == (2500, 6500) and bulb.effects == ["Aurora", "Candlelight"]
    assert bulb.rgb == [255, 120, 30] and bulb.kelvin is None and bulb.effect == ""
    assert not plain.colour and not plain.whites and plain.effects == []
    await h.set_light("light.bulb", True, 40, rgb=[10, 20, 200], transition=5)
    await h.set_light("light.bulb", True, kelvin=3000, effect="Candlelight")
    await h.set_light("light.bulb", False, transition=600)
    assert calls == [("/api/services/light/turn_on", {"entity_id": "light.bulb", "transition": 5, "brightness_pct": 40, "rgb_color": [10, 20, 200]}),
                     ("/api/services/light/turn_on", {"entity_id": "light.bulb", "color_temp_kelvin": 3000, "effect": "Candlelight"}),
                     ("/api/services/light/turn_off", {"entity_id": "light.bulb", "transition": 600})]


@pytest.mark.asyncio
async def test_a_timeout_in_home_assistant_is_reported_not_raised():
    """A bulb that dropped off the Wi-Fi makes HA's service call time out. Sterling says so and keeps going."""
    from sterling.actions import Actions
    from sterling.memory import Memory
    calls = []
    good = fake_ha_handler(STATES, AREAS, calls)
    def handler(req):
        if req.url.path.startswith("/api/services/"):
            raise httpx.ReadTimeout("timed out", request=req)
        return good(req)
    s = settings(ha_url="http://ha", ha_token="tok", area="bedroom")
    h = ha(s, handler)
    await h.refresh()
    r = await Actions(h, Memory(":memory:"), s, None).lights(False)
    assert not r.ok and "couldn't reach Home Assistant" in r.reply


@pytest.mark.asyncio
async def test_music_assistant_speaker_replaces_the_plain_one_and_plays_by_name():
    """Music Assistant adds its own HomePod (AirPlay). Sterling shows one HomePod, the one that can play by name."""
    states = dict(STATES)
    states["media_player.pod_ma"] = {"state": "idle", "attributes": {"friendly_name": "Bedroom homepod"}}
    areas = {"bedroom": AREAS["bedroom"] + ["media_player.pod_ma"]}
    calls = []
    base = fake_ha_handler(states, areas, calls)
    def handler(req):
        if req.url.path == "/api/template" and "integration_entities" in json.loads(req.content)["template"]:
            return httpx.Response(200, text=json.dumps([{"id": "media_player.pod_ma", "entry": "E", "like": ""}]))
        return base(req)
    s = settings(ha_url="http://ha", ha_token="tok", area="bedroom")
    h = ha(s, handler)
    r = await h.refresh()
    media = r.of("media")
    assert [(d.id, d.search) for d in media] == [("media_player.pod_ma", True)]
    await h.play_music("media_player.pod_ma", "Arctic Monkeys", "artist")
    assert calls[-1] == ("/api/services/music_assistant/play_media",
                         {"entity_id": "media_player.pod_ma", "media_id": "Arctic Monkeys", "enqueue": "replace", "media_type": "artist"})


@pytest.mark.asyncio
async def test_without_music_assistant_speakers_cant_play_by_name():
    calls = []
    s = settings(ha_url="http://ha", ha_token="tok", area="bedroom")
    h = ha(s, fake_ha_handler(STATES, AREAS, calls))  # Music Assistant not set up
    r = await h.refresh()
    assert [d.search for d in r.of("media")] == [False]


@pytest.mark.asyncio
async def test_music_assistant_search_library_queue_and_like_calls():
    calls, seen = [], []
    base = fake_ha_handler(STATES, AREAS, calls)
    def handler(req):
        if req.url.path == "/api/template" and "integration_entities" in json.loads(req.content)["template"]:
            return httpx.Response(200, text=json.dumps([{"id": "media_player.pod", "entry": "E1", "like": "button.pod_favorite_current_song"}]))
        if "return_response" in str(req.url):
            seen.append((req.url.path, json.loads(req.content)))
            body = {"media_player.pod": {"items": 3}} if req.url.path.endswith("get_queue") else {"items": [{"name": "Gym"}]}
            return httpx.Response(200, json={"changed_states": [], "service_response": body})
        return base(req)
    s = settings(ha_url="http://ha", ha_token="tok", area="bedroom")
    h = ha(s, handler)
    r = await h.refresh()
    pod = r.of("media")[0]
    assert pod.search and pod.ma_entry == "E1" and pod.like_button == "button.pod_favorite_current_song"
    assert await h.music_library("E1", "playlist", "gym") == {"items": [{"name": "Gym"}]}
    assert await h.music_queue("media_player.pod") == {"items": 3}
    await h.music_search("E1", "AM", "album")
    assert seen[0] == ("/api/services/music_assistant/get_library", {"config_entry_id": "E1", "media_type": "playlist", "limit": 25, "order_by": "name", "search": "gym"})
    assert seen[2][1] == {"config_entry_id": "E1", "name": "AM", "limit": 5, "media_type": ["album"]}
    await h.press("button.pod_favorite_current_song"); await h.set_volume("media_player.pod", 35); await h.seek("media_player.pod", 61)
    await h.play_music("media_player.pod", "AM", "album", enqueue="add")
    assert calls[-4:] == [("/api/services/button/press", {"entity_id": "button.pod_favorite_current_song"}),
                          ("/api/services/media_player/volume_set", {"entity_id": "media_player.pod", "volume_level": 0.35}),
                          ("/api/services/media_player/media_seek", {"entity_id": "media_player.pod", "seek_position": 61}),
                          ("/api/services/music_assistant/play_media", {"entity_id": "media_player.pod", "media_id": "AM", "enqueue": "add", "media_type": "album"})]


@pytest.mark.asyncio
@pytest.mark.parametrize("status, tracks, ready", [
    (200, [{"uri": "library://track/1"}, {"uri": "spotify--ab12://track/5"}], True),
    (200, [{"uri": "library://track/1"}], False),   # only his saved songs: Spotify isn't connected
    (200, [], False),
    (500, [], False),                               # Music Assistant itself isn't back yet
])
async def test_spotify_is_ready_once_a_search_finds_something_on_it(status, tracks, ready):
    def handler(req):
        assert req.url.path == "/api/services/music_assistant/search" and json.loads(req.content)["config_entry_id"] == "E1"
        return httpx.Response(status, json={"service_response": {"tracks": tracks}})
    assert await ha(settings(ha_url="http://ha", ha_token="tok"), handler).spotify_ready("E1") is ready
