"""The room: a live snapshot plus the Home Assistant client (or a fake one in demo mode)."""
from __future__ import annotations

import datetime as dt
import logging
from dataclasses import asdict, dataclass

import httpx

log = logging.getLogger("sterling.home")


@dataclass
class Room:
    light_on: bool = False
    brightness: int = 0  # percent
    music_playing: bool = False
    track: str = ""
    heating_current: float | None = None
    heating_target: float | None = None
    next_event: str = ""
    next_event_when: str = ""
    online: bool = True
    # Which devices Home Assistant actually has. Sterling only offers what's connected.
    has_light: bool = False
    has_heating: bool = False
    has_media: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


class HomeError(Exception):
    """Home Assistant refused or could not be reached."""


class HomeAssistant:
    """Talks to Home Assistant's REST API."""

    def __init__(self, settings, client: httpx.AsyncClient | None = None):
        self.s = settings
        self.client = client or httpx.AsyncClient(
            base_url=settings.ha_url,
            headers={"Authorization": f"Bearer {settings.ha_token}"},
            timeout=8,
        )
        self.room = Room()

    async def _get(self, path: str, **params):
        r = await self.client.get(path, params=params or None)
        if r.status_code >= 400:
            raise HomeError(f"GET {path} -> {r.status_code}")
        return r.json()

    async def _call(self, domain: str, service: str, data: dict) -> None:
        r = await self.client.post(f"/api/services/{domain}/{service}", json=data)
        if r.status_code >= 400:
            raise HomeError(f"{domain}.{service} -> {r.status_code} {r.text[:120]}")

    async def refresh(self) -> Room:
        """Read each device on its own, so one missing device doesn't hide the rest."""
        room = self.room
        try:
            await self._get("/api/")
        except (httpx.HTTPError, HomeError) as e:
            log.warning("Home Assistant unreachable: %s", e)
            room.online = False
            room.has_light = room.has_heating = room.has_media = False
            return room
        room.online = True

        async def part(entity: str, read) -> bool:
            if not entity:
                return False
            try:
                state = await self._get(f"/api/states/{entity}")
            except (httpx.HTTPError, HomeError) as e:
                log.warning("couldn't read %s: %s", entity, e)
                return False
            if state.get("state") == "unavailable":
                return False
            read(state)
            return True

        def read_light(light):
            room.light_on = light.get("state") == "on"
            b = light.get("attributes", {}).get("brightness")
            room.brightness = round(b / 255 * 100) if (room.light_on and b) else (100 if room.light_on else 0)

        def read_heat(heat):
            a = heat.get("attributes", {})
            room.heating_current = a.get("current_temperature")
            room.heating_target = a.get("temperature")

        def read_media(media):
            room.music_playing = media.get("state") == "playing"
            ma = media.get("attributes", {})
            title, artist = ma.get("media_title"), ma.get("media_artist")
            room.track = " - ".join(x for x in (title, artist) if x) or ""

        room.has_light = await part(self.s.light_entity, read_light)
        room.has_heating = await part(self.s.heating_entity, read_heat)
        room.has_media = await part(self.s.media_entity, read_media)
        if self.s.calendar_entity:
            try:
                await self._refresh_calendar(room)
            except (httpx.HTTPError, HomeError) as e:
                log.warning("calendar refresh failed: %s", e)
        return room

    async def _refresh_calendar(self, room: Room) -> None:
        now = dt.datetime.now().astimezone()
        end = now + dt.timedelta(days=2)
        events = await self._get(
            f"/api/calendars/{self.s.calendar_entity}",
            start=now.isoformat(), end=end.isoformat(),
        )
        room.next_event, room.next_event_when = "", ""
        if events:
            ev = events[0]
            room.next_event = ev.get("summary", "")
            start = ev.get("start", {})
            room.next_event_when = start.get("dateTime") or start.get("date") or ""

    async def set_light(self, on: bool, brightness: int | None = None) -> None:
        if not on:
            await self._call("light", "turn_off", {"entity_id": self.s.light_entity})
            self.room.light_on, self.room.brightness = False, 0
            return
        data = {"entity_id": self.s.light_entity}
        if brightness is not None:
            data["brightness_pct"] = max(1, min(100, int(brightness)))
        await self._call("light", "turn_on", data)
        self.room.light_on = True
        if brightness is not None:
            self.room.brightness = data["brightness_pct"]

    async def set_heating(self, temp: float) -> None:
        await self._call("climate", "set_temperature", {"entity_id": self.s.heating_entity, "temperature": temp})
        self.room.heating_target = temp

    async def music(self, action: str) -> None:
        services = {"play": "media_play", "pause": "media_pause", "next": "media_next_track", "previous": "media_previous_track"}
        await self._call("media_player", services[action], {"entity_id": self.s.media_entity})
        if action in ("play", "pause"):
            self.room.music_playing = action == "play"

    async def notify(self, message: str) -> None:
        if not self.s.notify_service:
            return
        await self._call("notify", self.s.notify_service, {"title": "Sterling", "message": message})


class FakeHome:
    """Demo mode: a pretend room so everything works before Home Assistant is set up."""

    def __init__(self, settings=None):
        self.s = settings
        self.room = Room(light_on=True, brightness=60, music_playing=True, track="Lo-fi beats",
                         heating_current=19.5, heating_target=20.0,
                         next_event="Work", next_event_when="", online=True,
                         has_light=True, has_heating=True, has_media=True)
        tomorrow = dt.datetime.now().astimezone().replace(hour=7, minute=30, second=0, microsecond=0) + dt.timedelta(days=1)
        self.room.next_event_when = tomorrow.isoformat()
        self.notifications: list[str] = []

    async def refresh(self) -> Room:
        return self.room

    async def set_light(self, on: bool, brightness: int | None = None) -> None:
        self.room.light_on = on
        self.room.brightness = (max(1, min(100, int(brightness))) if brightness is not None else (self.room.brightness or 60)) if on else 0

    async def set_heating(self, temp: float) -> None:
        self.room.heating_target = temp

    async def music(self, action: str) -> None:
        if action in ("play", "pause"):
            self.room.music_playing = action == "play"
        elif action == "next":
            self.room.track = "Next track"

    async def notify(self, message: str) -> None:
        self.notifications.append(message)
