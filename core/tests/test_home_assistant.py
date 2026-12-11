import json, httpx, pytest
from sterling.home import HomeAssistant, HomeError
from helpers import settings

def fake_ha(calls):
    states = {
        "light.bedroom": {"state": "on", "attributes": {"brightness": 128}},
        "climate.heating": {"state": "heat", "attributes": {"current_temperature": 18.5, "temperature": 20}},
        "media_player.spotify": {"state": "playing", "attributes": {"media_title": "Song", "media_artist": "Band"}},
    }
    def handler(req: httpx.Request):
        assert req.headers["authorization"] == "Bearer tok"
        p = req.url.path
        if p == "/api/":
            return httpx.Response(200, json={"message": "API running."})
        if p.startswith("/api/states/"):
            e = p.split("/")[-1]
            return httpx.Response(200, json=states[e]) if e in states else httpx.Response(404)
        if p.startswith("/api/calendars/"):
            return httpx.Response(200, json=[{"summary": "Work", "start": {"dateTime": "2026-12-11T07:30:00+00:00"}}])
        if p.startswith("/api/services/"):
            calls.append((p, json.loads(req.content)))
            return httpx.Response(200, json=[])
        return httpx.Response(404)
    return handler

@pytest.mark.asyncio
async def test_refresh_and_services():
    calls = []
    s = settings(ha_url="http://ha", ha_token="tok", calendar_entity="calendar.me", notify_service="mobile_app_phone")
    ha = HomeAssistant(s, httpx.AsyncClient(base_url="http://ha", headers={"Authorization": "Bearer tok"}, transport=httpx.MockTransport(fake_ha(calls))))
    r = await ha.refresh()
    assert r.online and r.light_on and r.brightness == 50 and r.heating_current == 18.5
    assert r.track == "Song - Band" and r.next_event == "Work"
    await ha.set_light(True, 30); await ha.set_heating(21); await ha.music("next"); await ha.notify("hi")
    assert calls == [("/api/services/light/turn_on", {"entity_id": "light.bedroom", "brightness_pct": 30}),
                     ("/api/services/climate/set_temperature", {"entity_id": "climate.heating", "temperature": 21}),
                     ("/api/services/media_player/media_next_track", {"entity_id": "media_player.spotify"}),
                     ("/api/services/notify/mobile_app_phone", {"title": "Sterling", "message": "hi"})]

@pytest.mark.asyncio
async def test_missing_device_doesnt_hide_the_rest():
    s = settings(ha_url="http://ha", ha_token="tok", light_entity="light.missing")
    ha = HomeAssistant(s, httpx.AsyncClient(base_url="http://ha", headers={"Authorization": "Bearer tok"}, transport=httpx.MockTransport(fake_ha([]))))
    r = await ha.refresh()
    assert r.online and r.heating_current == 18.5 and r.track == "Song - Band"

@pytest.mark.asyncio
async def test_offline_is_reported_not_raised():
    def down(req):
        raise httpx.ConnectError("refused")
    s = settings(ha_url="http://ha", ha_token="tok")
    ha = HomeAssistant(s, httpx.AsyncClient(base_url="http://ha", transport=httpx.MockTransport(down)))
    assert (await ha.refresh()).online is False


@pytest.mark.asyncio
async def test_connected_flags_follow_what_home_assistant_has():
    import httpx as _h
    def handler(req):
        p = req.url.path
        if p == "/api/": return _h.Response(200, json={"message": "API running."})
        if p == "/api/states/media_player.spotify": return _h.Response(200, json={"state": "paused", "attributes": {}})
        if p == "/api/states/climate.heating": return _h.Response(200, json={"state": "unavailable", "attributes": {}})
        return _h.Response(404)
    s = settings(ha_url="http://ha", ha_token="tok")
    ha = HomeAssistant(s, _h.AsyncClient(base_url="http://ha", transport=_h.MockTransport(handler)))
    r = await ha.refresh()
    assert r.online and r.has_media and not r.has_light and not r.has_heating
