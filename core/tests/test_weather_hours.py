"""The weather hour by hour: the weather_hours tool, and the strip on the Weather panels."""
import datetime as dt
import json

import httpx
import pytest
from fastapi.testclient import TestClient

from sterling.actions import Actions
from sterling.brain import LOOKS, tools_for
from sterling.home import FakeHome, HomeAssistant
from sterling.hub import WEATHER_HOURS, Client, Hub
from sterling.main import create_app
from sterling.memory import Memory
from helpers import FakeWS, fake_ha_handler, settings

HOUR = dt.datetime.now().astimezone().replace(minute=0, second=0, microsecond=0)
UTC = dt.timezone.utc


def entry(n, **kw):
    """The forecast n hours from this one, as Home Assistant gives it (in UTC)."""
    return {"datetime": (HOUR + dt.timedelta(hours=n)).astimezone(UTC).isoformat(), "condition": "partlycloudy", "temperature": 7.5,
            "precipitation_probability": n, "precipitation": 0.4, "wind_speed": 11, "wind_gust_speed": 24, **kw}


async def outside(features, rows, status=200):
    """Actions with a Home Assistant whose weather offers these forecasts, and the types it was asked for."""
    asked = []
    states = {"weather.here": {"state": "cloudy", "attributes": {"temperature": 8, "wind_speed_unit": "mph", "supported_features": features}},
              "sun.sun": {"state": "above_horizon", "attributes": {"elevation": 10, "next_rising": "2030-01-02T08:05:00+00:00", "next_setting": "2030-01-01T16:02:00+00:00"}}}
    base = fake_ha_handler(states, {}, [])
    def handler(req):
        if req.url.path == "/api/services/weather/get_forecasts":
            asked.append(json.loads(req.content)["type"])
            return httpx.Response(status, json={"service_response": {"weather.here": {"forecast": rows}}})
        return base(req)
    s = settings(ha_url="http://ha", ha_token="tok", area="bedroom")
    home = HomeAssistant(s, httpx.AsyncClient(base_url="http://ha", transport=httpx.MockTransport(handler)))
    await home.refresh()
    return Actions(home, Memory(":memory:"), s, None), asked


@pytest.mark.asyncio
async def test_the_next_24_hours_come_in_order_with_rain_and_wind():
    a, asked = await outside(1 | 2, [entry(n) for n in (3, 0, 1, 2, -1, 30)])          # out of order, one over and one too far off
    r = await a.weather_hours()
    lines = r.reply.split("\n")
    assert r.ok and asked == ["hourly"] and len(lines) == 6
    for n, line in enumerate(lines[:4]):
        assert line == (f"{HOUR + dt.timedelta(hours=n):%a %d %b %H:%M}: partly cloudy, 7.5°C, {n}% chance of rain, rain 0.4 mm, "
                        "wind 11 mph, gusts 24 mph")
    local = lambda t: f"{dt.datetime.fromisoformat(t).astimezone():%a %d %b %H:%M}"
    assert lines[4:] == [f"Next sunrise: {local('2030-01-02T08:05:00+00:00')}.", f"Next sunset: {local('2030-01-01T16:02:00+00:00')}."]


@pytest.mark.asyncio
async def test_one_day_is_only_that_day_and_what_isnt_forecast_is_left_out():
    a, _ = await outside(2, [entry(n, wind_gust_speed=None, precipitation_probability=None) for n in range(72)])
    day = HOUR.date() + dt.timedelta(days=1)
    r = await a.weather_hours(day.isoformat())
    hours = r.reply.split("\n")[:-2]
    assert len(hours) >= 23 and all(x.startswith(f"{day:%a %d %b}") for x in hours) and "00:00" in hours[0] and "23:00" in hours[-1]
    assert "gusts" not in r.reply and "chance" not in r.reply and "None" not in r.reply
    for bad, why in (("tomorrow", "YYYY-MM-DD"), ((day - dt.timedelta(days=2)).isoformat(), "over"), ((day + dt.timedelta(days=9)).isoformat(), "doesn't cover")):
        r = await a.weather_hours(bad)
        assert not r.ok and why in r.reply


@pytest.mark.asyncio
async def test_without_an_hourly_forecast_it_uses_half_days_and_says_so():
    a, asked = await outside(1 | 4, [entry(n) for n in (-5, 7, 19, 31)])
    r = await a.weather_hours()
    lines = r.reply.split("\n")
    assert r.ok and asked == ["twice_daily"] and "no hourly forecast" in lines[0] and "12 hours" in lines[0]
    assert len(lines) == 1 + 3 + 2 and "wind 11 mph" in lines[1]                       # the half-day it is now, and the two after


@pytest.mark.asyncio
async def test_no_such_forecast_or_no_answer_is_said_plainly():
    a, asked = await outside(1, [])
    r = await a.weather_hours()
    assert not r.ok and "weather_forecast" in r.reply and asked == []                  # it isn't asked for what it hasn't got
    a, _ = await outside(2, [], status=500)
    r = await a.weather_hours()
    assert not r.ok and "couldn't get" in r.reply


def test_claude_is_told_when_to_use_it_and_how_to_answer():
    home = FakeHome()
    tool = next(t for t in tools_for(home.room) if t["name"] == "weather_hours")
    assert "suits the weather" in tool["description"] and "plain verdict and the best window" in tool["description"] and "weather_hours" in LOOKS
    home.room.weather_entity = ""
    assert not [t for t in tools_for(home.room) if t["name"] == "weather_hours"]


@pytest.mark.asyncio
async def test_the_screens_get_the_next_few_hours_and_keep_them_if_a_refresh_fails():
    s = settings()
    hub = Hub(s, FakeHome(s), Memory(":memory:"))
    wall = Client(FakeWS(), "wall"); await hub.join(wall)
    await hub.refresh_feeds()
    hours, now = wall.ws.of("state")[-1]["hours"], dt.datetime.now().astimezone()
    assert len(hours) == WEATHER_HOURS and hours == sorted(hours, key=lambda h: h["time"]) and hours[0]["rain_chance"] == 10
    assert now - dt.timedelta(hours=1) < dt.datetime.fromisoformat(hours[0]["time"]) <= now     # from the hour it is now
    good = hub.home.forecast_hours
    async def broken():
        raise RuntimeError("HA timed out")
    hub.home.forecast_hours = broken
    await hub.refresh_feeds()
    assert len(hub.snapshot()["hours"]) == WEATHER_HOURS and hub.snapshot()["forecast"]
    hub.home.forecast_hours = good
    hub.home.demo_hours = {**hub.home.demo_hours, "type": "twice_daily"}               # half-days aren't hours: no strip
    await hub.refresh_feeds()
    assert hub.snapshot()["hours"] == []


@pytest.mark.parametrize("look, base, wall, phone", [("new", "/s/shared", "/s/wall/dash.js", "/s/shared/things.js"),
                                                     ("classic", "/s/classic/shared", "/s/classic/wall/wall.js", "/s/classic/phone/phone.js")])
def test_the_strip_is_on_the_wall_and_the_phone(look, base, wall, phone):
    c = TestClient(create_app(settings(pin="", look=look), memory=Memory(":memory:"), background=False))
    fmt = c.get(f"{base}/fmt.js").text
    strip = fmt[fmt.index("export const wxHours"):fmt.index("// Device tiles.")]
    assert 'class="hours"' in strip and "h.time" in strip and "h.temp" in strip and "h.rain_chance" in strip
    assert 'id="hrs"' in c.get("/wall").text and 'patch($("hrs"), wxHours(hours))' in c.get(wall).text and "s.hours || []" in c.get(wall).text
    assert "wxHours(s.hours || [])" in c.get(phone).text
    for css in (["/s/shared/theme.css"] if look == "new" else ["/s/classic/wall/wall.css", "/s/classic/phone/phone.css"]):
        assert ".hours{" in c.get(css).text
    if look == "classic":
        assert 'id="hrs"' in c.get("/phone").text
