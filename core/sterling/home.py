"""The room: a live snapshot plus the Home Assistant client (or a fake one in demo mode).

Devices are discovered, never assumed. With STERLING_AREA set, every light, climate and media
player Home Assistant has in that area becomes a device, under Home Assistant's own name. With no
area set, the older LIGHT_ENTITY / HEATING_ENTITY / MEDIA_ENTITY settings are used instead.
A device that HA doesn't have, or reports as unavailable, is simply not in the room.
"""
from __future__ import annotations

import contextlib
import contextvars
import datetime as dt
import asyncio
import hashlib
import json
import logging
import math
import time
from dataclasses import asdict, dataclass, field

import httpx

log = logging.getLogger("sterling.home")

# Home Assistant domain -> what Sterling calls that kind of device. Anything else is ignored.
KINDS = {"light": "light", "climate": "heating", "media_player": "media"}
KIND_ORDER = {"light": 0, "heating": 1, "media": 2}
GONE = {"unavailable", "unknown"}
# Home Assistant colour modes that mean a bulb can do real colours, and ones that mean it can at least
# do warm-to-cool white (HA turns a white tone into a colour itself for colour-only bulbs).
COLOUR_MODES = {"hs", "xy", "rgb", "rgbw", "rgbww"}
WHITE_MODES = COLOUR_MODES | {"color_temp"}


@dataclass
class Device:
    id: str            # Home Assistant entity_id
    kind: str          # "light", "heating" or "media"
    name: str          # Home Assistant's name for it
    on: bool = False           # light
    brightness: int = 0        # light, percent
    colour: bool = False       # light can do any RGB colour
    whites: bool = False       # light can do warm-to-cool white
    kelvin_range: tuple[int, int] | None = None   # light, warmest and coolest white it supports
    effects: list[str] = field(default_factory=list)   # light, the bulb's own effects, as HA names them
    rgb: list[int] | None = None   # light, colour now (from HA)
    kelvin: int | None = None      # light, white temperature now (from HA)
    effect: str = ""               # light, effect running now
    playing: bool = False      # media
    idle: bool = False         # media: stopped with nothing playing (not paused), e.g. run off the end of the queue
    track: str = ""            # media
    search: bool = False       # media: can play anything by name (a Music Assistant player: Spotify and more)
    ma_entry: str = ""         # media: Music Assistant's config entry (for search and library), if it's an MA player
    like_button: str = ""      # media: Music Assistant's "favorite current song" button for this player
    pair: bool = False         # media: two speakers playing together in time (PAIR_PLAYER with PAIR_WITH)
    playlists: bool = False    # media: a Music Assistant player, and his playlists and library can be changed (MA_TOKEN is set)
    can_shuffle: bool = False  # media: supports shuffle on/off
    can_repeat: bool = False   # media: supports repeat off/all/one
    shuffle: bool = False      # media: shuffle is on now
    repeat: str = ""           # media: "off", "all" or "one" now ("" if unknown)
    volume: int | None = None  # media: percent, if the speaker reports it
    duration: float | None = None  # media: length of the current track, seconds
    art: str = ""              # media: a name for the picture of what's playing, for home.picture() ("" if there isn't one)
    current: float | None = None   # heating, °C now
    target: float | None = None    # heating, °C set
    dims: bool = True          # light: False for one that only does on and off (HA then reports no brightness)


@dataclass
class Room:
    online: bool = True
    devices: list[Device] = field(default_factory=list)
    calendar: bool = False     # a calendar is connected and readable
    next_event: str = ""
    next_event_when: str = ""
    calendar_entity: str = ""  # which calendar (any calendar in Home Assistant, or CALENDAR_ENTITY)
    weather: str = ""          # e.g. "rainy, 7°C", from Home Assistant's weather entity
    weather_entity: str = ""
    presence: str = ""         # "home" or "away" from George's phone (Home Assistant iPhone app); "" if unknown
    presence_entity: str = ""
    next_alarm: str = ""       # ISO time of the next alarm set on George's phone (companion app's Next alarm sensor)
    alarm_entity: str = ""
    todo_entity: str = ""      # the list his iPhone reminders sync into (Home Assistant's shopping list)
    sun: int | None = None     # how high the sun is, in degrees (below 0: it's down), if Home Assistant says
    phone: dict = field(default_factory=dict)   # George's phone's own sensors: {"battery", "charging", "focus", "sleep"}, see phone_of

    def to_dict(self) -> dict:
        return asdict(self)

    def of(self, kind: str) -> list[Device]:
        return [d for d in self.devices if d.kind == kind]

    def find(self, ref: str | None, kind: str | None = None) -> Device | None:
        """A device by entity id or by name (case-insensitive)."""
        if not ref:
            return None
        ref_l = ref.strip().lower()
        for d in self.devices:
            if (kind is None or d.kind == kind) and (d.id.lower() == ref_l or d.name.lower() == ref_l):
                return d
        return None


# Home Assistant media_player supported_features bits.
SHUFFLE_SET, REPEAT_SET = 32768, 262144


def device_from_state(state: dict, name_override: str = "") -> Device | None:
    """Turn one Home Assistant state into a Device, or None if it isn't a device Sterling handles."""
    eid = state.get("entity_id", "")
    kind = KINDS.get(eid.split(".", 1)[0])
    if not kind or state.get("state") in GONE:
        return None
    a = state.get("attributes", {}) or {}
    d = Device(id=eid, kind=kind, name=name_override or a.get("friendly_name") or eid.split(".", 1)[1].replace("_", " ").capitalize())
    if kind == "light":
        d.on = state.get("state") == "on"
        b = a.get("brightness")
        d.brightness = (round(b / 255 * 100) if b else 100) if d.on else 0
        modes = set(a.get("supported_color_modes") or [])
        d.colour, d.whites = bool(modes & COLOUR_MODES), bool(modes & WHITE_MODES)
        d.dims = modes != {"onoff"}
        if d.whites and a.get("min_color_temp_kelvin") and a.get("max_color_temp_kelvin"):
            d.kelvin_range = (int(a["min_color_temp_kelvin"]), int(a["max_color_temp_kelvin"]))
        d.effects = [e for e in (a.get("effect_list") or []) if isinstance(e, str)]
        if d.on:
            mode = a.get("color_mode")
            if mode == "color_temp" and a.get("color_temp_kelvin"):
                d.kelvin = int(a["color_temp_kelvin"])
            elif mode in COLOUR_MODES and a.get("rgb_color"):
                d.rgb = [int(x) for x in a["rgb_color"]]
            d.effect = a.get("effect") if a.get("effect") not in (None, "off", "None") else ""
    elif kind == "heating":
        d.current, d.target = a.get("current_temperature"), a.get("temperature")
    elif kind == "media":
        d.playing = state.get("state") == "playing"
        d.idle = state.get("state") == "idle"
        d.track = " - ".join(x for x in (a.get("media_title"), a.get("media_artist")) if x)
        features = a.get("supported_features") or 0
        d.can_shuffle = bool(features & SHUFFLE_SET)
        d.can_repeat = bool(features & REPEAT_SET)
        vol = a.get("volume_level")
        d.volume = round(vol * 100) if isinstance(vol, (int, float)) else None
        d.duration = a.get("media_duration") if isinstance(a.get("media_duration"), (int, float)) else None
        d.shuffle = bool(a.get("shuffle"))
        d.repeat = a.get("repeat") or ""
        if (d.playing or state.get("state") == "paused") and (pic := a.get("entity_picture")):
            d.art = art_name(pic)
    return d


def art_name(picture: str) -> str:
    """A short name for a picture. Its real address stays here: Home Assistant puts a key in it."""
    return hashlib.sha256(picture.encode()).hexdigest()[:16]


PICTURES = {"image/jpeg", "image/png", "image/webp"}
PICTURE_MAX = 3_000_000
PHONE_STALE = dt.timedelta(hours=3)   # a battery reading older than this says nothing about now


def presence_of(states: dict, configured: str = "") -> tuple[str, str]:
    """George's home/away from Home Assistant: PRESENCE_ENTITY if set, else a person with a phone tracker,
    else a GPS device tracker (the Home Assistant iPhone app). Returns (entity, "home"/"away"/"")."""
    def state(e):
        v = states.get(e, {}).get("state", "")
        return "" if v in GONE or not v else ("home" if v == "home" else "away")
    if configured:
        return configured, state(configured)
    for e in sorted(states):
        if e.startswith("person.") and states[e].get("attributes", {}).get("device_trackers") and state(e):
            return e, state(e)
    for e in sorted(states):
        if e.startswith("device_tracker.") and states[e].get("attributes", {}).get("source_type") == "gps" and state(e):
            return e, state(e)
    return "", ""


def alarm_of(states: dict) -> tuple[str, str]:
    """The phone's next alarm from the Home Assistant companion app (sensor.<phone>_next_alarm, a timestamp).
    Returns (entity, ISO time); the time is "" when no alarm is set, and both are "" if there's no such sensor."""
    for e in sorted(states):
        if e.startswith("sensor.") and e.endswith("next_alarm"):
            v = states[e].get("state", "")
            return e, "" if v in GONE or not v else v
    return "", ""


def phone_of(states: dict, now: dt.datetime | None = None) -> dict:
    """What the Home Assistant app on George's phone says about it: {"battery": percent, "charging": bool, "focus": bool,
    "sleep": bool (the Focus that's on is Sleep)}.
    Only what it shares and what isn't hours old (a phone that's off or out of signal leaves its last reading behind).
    The phone is the one whose GPS tracker is in Home Assistant; its sensors share the tracker's name."""
    now = now or dt.datetime.now(dt.timezone.utc)
    for e in sorted(states):
        if not (e.startswith("device_tracker.") and states[e].get("attributes", {}).get("source_type") == "gps"):
            continue
        name = e.split(".", 1)[1]
        def read(entity, name=name):
            s = states.get(entity.format(name), {})
            return "" if s.get("state", "") in GONE else str(s.get("state", "")).lower()
        out = {}
        level = states.get(f"sensor.{name}_battery_level", {})
        try:
            seen = dt.datetime.fromisoformat(level.get("last_reported") or level.get("last_updated") or "")
            if now - seen < PHONE_STALE:
                out["battery"] = int(float(level["state"]))
        except (ValueError, TypeError, KeyError):
            pass
        if power := read("sensor.{}_battery_state"):
            out["charging"] = power in ("charging", "full")
        if focus := read("binary_sensor.{}_focus"):
            out["focus"] = focus == "on"
            out["sleep"] = focus == "on" and "sleep" in read("sensor.{}_focus_name")
        if out:
            return out
    return {}


def event_of(e: dict) -> dict:
    s, en = e.get("start", {}), e.get("end", {})
    return {"summary": e.get("summary", ""), "start": s.get("dateTime") or s.get("date") or "",
            "end": en.get("dateTime") or en.get("date") or "", "all_day": "dateTime" not in s,
            "uid": e.get("uid") or "", "recurrence_id": e.get("recurrence_id") or "", "location": e.get("location") or ""}


# Home Assistant weather supported_features bits.
FORECAST_HOURLY, FORECAST_TWICE_DAILY = 2, 4


def hour_of(f: dict) -> dict:
    """One entry of an hourly (or twice_daily) forecast, in local time. What the forecast doesn't give is None."""
    return {"time": dt.datetime.fromisoformat(f["datetime"]).astimezone().isoformat(), "condition": f.get("condition") or "",
            "temp": f.get("temperature"), "rain_chance": f.get("precipitation_probability"), "rain": f.get("precipitation"),
            "wind": f.get("wind_speed"), "gust": f.get("wind_gust_speed")}


def hours_between(hours: list[dict], start: dt.datetime, end: dt.datetime) -> list[dict]:
    """The hours from start to end, with the one start falls in (each lasts until the next). hours: in order, as hour_of gives them."""
    at = [dt.datetime.fromisoformat(h["time"]) for h in hours]
    return [h for h, t, until in zip(hours, at, at[1:] + at[-1:]) if t < end and (until > start or t >= start)]


def sort_devices(devs: list[Device]) -> list[Device]:
    return sorted(devs, key=lambda d: (KIND_ORDER[d.kind], d.name.lower(), d.id))


# Spotify allows one stream per account: when a new song starts, Music Assistant waits up to 15 s for the
# old stream to let go before it answers, so play and skip can take far longer than a light switch.
PLAY_TIMEOUT = 90     # starting music runs in the background, and Music Assistant retries by itself when Spotify limits it
MUSIC_TIMEOUT = 30
VOLUME_STEP = 5       # percent, for "louder" and "quieter" on the pair
QUEUE_PAGE = 500      # how many queued songs Music Assistant is asked for at a time
SPOTIFY_PROBE = "Beethoven Symphony No. 5"   # searched for to see if Spotify is connected (always the same, so it's cheap to repeat)


# When Home Assistant stops answering one of George's requests: reconnect, look for it, restart it, and try once more.
HA_WAIT = (20, 2)        # after reconnecting, give it this many seconds to answer, checking this often, before restarting it
HA_BACK = (180, 3)       # the same, for it to come back after the restart
HA_CHECK = 5             # seconds for one of those checks
HA_RESTART_GAP = 600     # it's restarted at most once in this many seconds
HA_DOWN_FOR = 15         # once it's found to be down, other requests in the next few seconds don't look all over again
RECONNECTED, RESTARTED = "reconnected", "restarted"
# What can be sent again when nobody knows if the first one arrived: doing these twice is the same as doing them once.
REPEATABLE = {"turn_on", "turn_off", "media_play", "media_pause", "media_stop", "media_seek", "volume_set", "volume_mute",
              "shuffle_set", "repeat_set", "join"}
PLAYBACK = {"media_play", "media_pause", "media_stop", "media_next_track", "media_previous_track", "play_media", "transfer_queue"}
NOT_DEVICES = ("calendar", "button", "todo", "notify")   # a second one of these doesn't replace the first


class HomeError(Exception):
    """Home Assistant refused or could not be reached."""


class HomeDown(Exception):
    """Still not answering after everything was tried. lost: what didn't happen, as [(device key, words)]. Not a HomeError:
    it goes all the way up to Actions, past whatever handles an ordinary failure."""
    def __init__(self, why: str, lost: list | None = None):
        super().__init__(why)
        self.why, self.lost = why, list(lost or [])


class Superseded(Exception):
    """A newer command for the same device came while this one was held up."""


@dataclass
class Wait:
    """A request that may wait for Home Assistant to recover: whether it's waiting now, and how that went."""
    waiting: bool = False
    how: str = ""


# Set (by Actions.patiently) for what George asks for. Without it, as in the background loop, a call fails straight away.
WAITS: contextvars.ContextVar[Wait | None] = contextvars.ContextVar("waits", default=None)


@contextlib.contextmanager
def no_wait():
    """For the part of a request that isn't worth holding the rest up for."""
    token = WAITS.set(None)
    try:
        yield
    finally:
        WAITS.reset(token)


async def _no_helper() -> dict:
    return {"ok": False, "error": "there's nothing here that can"}


class HomeAssistant:
    """Talks to Home Assistant's REST API."""

    def __init__(self, settings, client: httpx.AsyncClient | None = None):
        self.s = settings
        self.connect = (lambda: client) if client else lambda: httpx.AsyncClient(
            base_url=settings.ha_url,
            headers={"Authorization": f"Bearer {settings.ha_token}"},
            timeout=8,
        )
        self.client = self.connect()
        self.restart = _no_helper           # async () -> {"ok", "error"}: restarts Home Assistant, set by Actions
        self.on_newer = lambda key: None    # a new command for this device, set by Actions
        self.on_link = lambda: None         # Home Assistant went or came back, set by the hub
        self._sleep = asyncio.sleep
        self._turns: dict[str, int] = {}    # device key -> how many commands it has had, to tell when one has been replaced
        self._fixing: asyncio.Task | None = None   # the recovery under way: everything that's waiting shares it
        self._restarted = 0.0               # when Home Assistant was last restarted (see HA_RESTART_GAP)
        self._down_until, self._down_why = 0.0, ""
        self.room = Room()
        self.states: dict[str, dict] = {}   # everything in the area as Home Assistant lists it, for room_control and plans
        self._pictures: dict[str, str] = {}   # art name -> its address in Home Assistant, for what's playing now
        self._weather: dict = {}   # the weather entity's attributes: its units, and which forecasts it offers
        self._sun: dict = {}       # sun.sun's attributes
        self._main = ""            # the speaker last played on: the one meant when he doesn't name one
        self.pair_apart = ""       # the other half of the pair, if it couldn't be joined on the last play

    # ---------- when it stops answering ----------
    async def _send(self, send, what: str, key: str = "", lost: str = "", repeat: tuple = (RECONNECTED, RESTARTED)) -> httpx.Response:
        """One request, send(client). If it times out or can't connect and George is waiting for it, Home Assistant is recovered
        and it's sent once more, unless a newer command for the same device (key) has come meanwhile. lost: what to call it if
        it never gets there. repeat: after which recoveries it may be sent again even if the first one could have arrived."""
        w, turn = WAITS.get(), 0
        if w is not None and key:
            turn = self._turns[key] = self._turns.get(key, 0) + 1
            self.on_newer(key)
        try:
            return await send(self.client)
        except httpx.HTTPError as e:  # timeouts and dropped connections count as "couldn't reach"
            failed = HomeError(f"{what}: {type(e).__name__}")
            if w is None or not isinstance(e, httpx.TransportError):
                raise failed from e
            arrived = not isinstance(e, (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout))
        how, why = await self._recover(w)
        if key and self._turns[key] != turn:
            raise Superseded(what)
        if not how:
            raise HomeDown(why, [(key, lost)] if lost else [])
        if arrived and how not in repeat:
            raise failed
        w.how = how
        try:
            return await send(self.client)
        except httpx.HTTPError as e:
            raise HomeError(f"{what}: {type(e).__name__}") from e

    async def _recover(self, w: Wait) -> tuple[str, str]:
        """(how it came back, "") or ("", why it didn't). One recovery at a time, however many requests are waiting for it."""
        if self._fixing is None or self._fixing.done():
            if time.monotonic() < self._down_until:
                return "", self._down_why
            self._fixing = asyncio.create_task(self._fix())
        w.waiting = True
        try:
            return await asyncio.shield(self._fixing)
        finally:
            w.waiting = False

    async def _fix(self) -> tuple[str, str]:
        self.reconnect()
        if await self._up(0, 1):   # only Sterling's own connection had gone stale
            return RECONNECTED, ""
        log.warning("Home Assistant isn't answering")
        self._show(False)
        how, why = "", ""
        if await self._up(*HA_WAIT):
            how = RECONNECTED
        elif time.time() - self._restarted < HA_RESTART_GAP:
            why = "it isn't answering, and I already restarted it a few minutes ago"
        elif not (r := await self.restart()).get("ok"):
            why = f"it isn't answering, and I couldn't restart it: {r.get('error', 'no reason given')}"
        else:
            log.warning("restarted Home Assistant")
            self._restarted = time.time()
            self.reconnect()
            if await self._up(*HA_BACK, running=True):
                how = RESTARTED
            else:
                why = "it isn't answering, even after I restarted it"
        if how:
            self._show(True)
        else:
            self._down_until, self._down_why = time.monotonic() + HA_DOWN_FOR, why
        return how, why

    async def _up(self, wait: float, every: float, running: bool = False) -> bool:
        """Is Home Assistant answering, within `wait` seconds? running: it answers before it has finished starting, when it
        doesn't know its lights yet, so wait for that too (but if it only ever answers, that will have to do)."""
        start, answered = time.monotonic(), False
        for i in range(int(wait // every) + 1):
            if i:
                await self._sleep(every)
            try:
                r = await self.client.get("/api/config" if running else "/api/", timeout=HA_CHECK)
                answered = r.status_code < 500
                if answered and (not running or r.status_code != 200 or r.json().get("state", "RUNNING") == "RUNNING"):
                    return True
            except (httpx.HTTPError, ValueError):
                answered = False
            if time.monotonic() - start >= wait:   # the checks themselves can be slow
                break
        return answered

    def reconnect(self) -> None:
        """A new connection and session. The old one is closed later, as slow music may still be using it."""
        old, self.client = self.client, self.connect()
        if old is not self.client:
            loop = asyncio.get_running_loop()
            loop.call_later(PLAY_TIMEOUT, lambda: loop.create_task(old.aclose()))

    def _show(self, online: bool) -> None:
        self.room.online = online
        self.on_link()

    def _about(self, domain: str, service: str, data: dict) -> dict:
        """What _send needs to know about a command: its device, what to call it, and when it can be sent twice."""
        entity, key = str(data.get("entity_id") or ""), ""
        if entity and domain not in NOT_DEVICES and data.get("enqueue", "replace") == "replace":   # adding to the queue replaces nothing
            music = domain in ("media_player", "music_assistant")   # the volume and what's playing are separate things
            key = entity if not music or service in PLAYBACK else f"{entity} {service.split('_')[0]}"
        d = self.room.find(entity)
        name = d.name if d else (self.states.get(entity, {}).get("attributes") or {}).get("friendly_name") or entity
        extra = "".join(f", {k.replace('_', ' ')} {v}" for k, v in data.items() if k not in ("entity_id", "transition"))
        repeat = ()
        if service == "play_media" and key:   # still loading, perhaps: sending it again only adds to the queue
            repeat = (RESTARTED,)
        elif (service in REPEATABLE or service.startswith("set_")) and not any("step" in k for k in data):
            repeat = (RECONNECTED, RESTARTED)
        return {"key": key, "lost": f"{name}: {service.replace('_', ' ')}{extra}" if entity else "", "repeat": repeat}

    async def _get(self, path: str, **params):
        r = await self._send(lambda c: c.get(path, params=params or None), f"GET {path}")
        if r.status_code >= 400:
            raise HomeError(f"GET {path} -> {r.status_code}")
        return r.json()

    async def _call(self, domain: str, service: str, data: dict, timeout: float | None = None) -> None:
        kw = {"timeout": timeout} if timeout else {}
        r = await self._send(lambda c: c.post(f"/api/services/{domain}/{service}", json=data, **kw), f"{domain}.{service}",
                             **self._about(domain, service, data))
        if r.status_code >= 400:
            raise HomeError(f"{domain}.{service} -> {r.status_code} {r.text[:120]}")

    MA_PLAYERS = ('{% set ns = namespace(l=[]) %}{% for e in integration_entities("music_assistant") if e.startswith("media_player.") %}'
                  '{% set fav = device_entities(device_id(e)) | select("match", "button\\..*favorite") | list %}'
                  '{% set ns.l = ns.l + [{"id": e, "entry": config_entry_id(e), "like": fav[0] if fav else ""}] %}'
                  '{% endfor %}{{ ns.l | tojson }}')

    async def _music_players(self) -> dict[str, dict]:
        """Media players that Music Assistant runs (they can play anything by name), with the config entry its
        search and library need and the player's "favorite current song" button. Empty if it isn't set up."""
        try:
            r = await self.client.post("/api/template", json={"template": self.MA_PLAYERS})
            items = json.loads(r.text) if r.status_code < 400 else []
        except (httpx.HTTPError, ValueError):
            return {}
        return {x["id"]: x for x in items if isinstance(x, dict) and str(x.get("id", "")).startswith("media_player.")}

    async def _call_response(self, domain: str, service: str, data: dict):
        """A service that answers (Music Assistant's search, library and queue)."""
        r = await self._send(lambda c: c.post(f"/api/services/{domain}/{service}?return_response", json=data), f"{domain}.{service}")
        if r.status_code >= 400:
            raise HomeError(f"{domain}.{service} -> {r.status_code} {r.text[:120]}")
        body = r.json()
        return body.get("service_response", body) if isinstance(body, dict) else body

    async def _area_entities(self) -> list[str]:
        """Every entity Home Assistant has in STERLING_AREA (by area id or name)."""
        tpl = "{{ area_entities(%s) | tojson }}" % json.dumps(self.s.area)
        r = await self.client.post("/api/template", json={"template": tpl})
        if r.status_code >= 400:
            raise HomeError(f"template -> {r.status_code}")
        try:
            ids = json.loads(r.text)
        except ValueError as e:
            raise HomeError(f"template gave {r.text[:80]!r}") from e
        return [x for x in ids if isinstance(x, str)]

    def _fallback_entities(self) -> list[str]:
        return [e for e in (self.s.light_entity, self.s.heating_entity, self.s.media_entity) if e]

    async def refresh(self) -> Room:
        """Re-discover the room from scratch, so new devices appear and vanished ones go. While Home Assistant isn't answering,
        the devices stay as they last were, so that a command still has something to reconnect for."""
        room = Room()
        try:
            await self._get("/api/")
        except (httpx.HTTPError, HomeError) as e:
            log.warning("Home Assistant unreachable: %s", e)
            if self.room.online:   # the first time: it may only be this connection
                self.reconnect()
            room.online, room.devices, room.weather_entity = False, self.room.devices, self.room.weather_entity
            self.room = room
            return room
        try:
            wanted = await self._area_entities() if self.s.area else self._fallback_entities()
            states = {st.get("entity_id"): st for st in await self._get("/api/states")}
        except (httpx.HTTPError, HomeError) as e:
            log.warning("couldn't read devices: %s", e)
            wanted, states = [], {}
        devs = [d for e in wanted if e in states and (d := device_from_state(states[e]))]
        players = await self._music_players() if any(d.kind == "media" for d in devs) else {}
        for d in devs:
            if p := players.get(d.id):
                d.search, d.ma_entry, d.like_button = True, p.get("entry") or "", p.get("like") or ""
                d.playlists = bool(self.s.ma_token)
            if d.id == self.s.pair_player:
                d.pair = True
                d.idle = d.idle and not d.track   # paused, this kind of player says idle but keeps its song
        # Music Assistant adds its own copy of a speaker (the HomePod over AirPlay). Keep that one, which can
        # also play things by name, and drop the plain one with the same name so there is one tile per speaker.
        named = {d.name.lower() for d in devs if d.search}
        devs = [d for d in devs if d.kind != "media" or d.search or d.name.lower() not in named]
        room.devices = self._order(sort_devices(devs))
        self.states = {e: states[e] for e in wanted if e in states}
        self._pictures = {d.art: states[d.id]["attributes"]["entity_picture"] for d in devs if d.art}
        self._sun = states.get("sun.sun", {}).get("attributes", {})
        up = self._sun.get("elevation")
        room.sun = round(up) if isinstance(up, (int, float)) else None

        live = lambda e: e in states and states[e].get("state") not in GONE
        # Calendar: CALENDAR_ENTITY, else one in the area, else any calendar Home Assistant has.
        cal = self.s.calendar_entity or next((e for e in wanted if e.startswith("calendar.") and live(e)), "") \
            or next((e for e in sorted(states) if e.startswith("calendar.") and live(e)), "")
        if cal:
            try:
                await self._refresh_calendar(room, cal)
                room.calendar, room.calendar_entity = True, cal
            except (httpx.HTTPError, HomeError) as e:
                log.warning("calendar refresh failed: %s", e)
        weather = getattr(self.s, "weather_entity", "") or next((e for e in sorted(states) if e.startswith("weather.") and live(e)), "")
        if weather and live(weather):
            st = states[weather]
            t, unit = st.get("attributes", {}).get("temperature"), st.get("attributes", {}).get("temperature_unit", "°C")
            room.weather = st["state"].replace("partlycloudy", "partly cloudy").replace("clear-night", "clear") + (f", {t:g}{unit}" if isinstance(t, (int, float)) else "")
            room.weather_entity, self._weather = weather, st.get("attributes", {})
        room.presence_entity, room.presence = presence_of(states, getattr(self.s, "presence_entity", ""))
        room.alarm_entity, room.next_alarm = alarm_of(states)
        room.phone = phone_of(states)
        room.todo_entity = next((e for e in sorted(states) if e.startswith("todo.") and live(e)), "")
        self.room = room
        return room

    def _order(self, devs: list[Device]) -> list[Device]:
        """With a pair, the speaker he's using comes first among the speakers, as everything that isn't told which one
        takes the first: the one playing, else the one last played on, else the plain one."""
        if any(d.pair for d in devs):
            media = sorted((d for d in devs if d.kind == "media"), key=lambda d: (not d.playing, d.id != self._main, d.pair))
            if media[0].playing:
                self._main = media[0].id
            devs = [d for d in devs if d.kind != "media"] + media
        return devs

    def _other_half(self, percent: int) -> int:
        """The volume that makes the HomePod as loud as the soundbar at this one. AirPlay's scale is even steps of 0.3 dB,
        and the soundbar's player turns sound down by the percentage to the power 1.5, which is 30 * log10(percent/100) dB:
        so 28% on the soundbar is 45% on the HomePod, not 28%. pair_boost is what his own two need on top of that."""
        if percent <= 0:
            return 0
        return max(percent, min(100, round(100 + 100 * math.log10(percent / 100) + self.s.pair_boost)))

    async def _take_over(self, entity: str) -> None:
        """Before music starts on one speaker. The pair and the plain speaker are the same soundbar, and Spotify plays one
        stream at a time, so the other is paused; and the pair's halves are joined, as a restart of either parts them. If
        one can't be, the music still plays on the soundbar and pair_apart says so."""
        if not any(d.pair for d in self.room.of("media")):
            return
        for d in [d for d in self.room.of("media") if d.playing and d.id != entity]:
            await self._call("media_player", "media_pause", {"entity_id": d.id}, timeout=MUSIC_TIMEOUT)
            d.playing = False
        self.pair_apart = ""
        if entity != self.s.pair_player or not self.s.pair_with:
            return
        try:
            st = await self._get(f"/api/states/{entity}")
            if self.s.pair_with not in (((st or {}).get("attributes") or {}).get("group_members") or []):
                await self._call("media_player", "join", {"entity_id": entity, "group_members": [self.s.pair_with]}, timeout=MUSIC_TIMEOUT)
                if (d := self.room.find(entity, "media")) and d.volume is not None:
                    await self.set_volume(entity, d.volume)   # it may have been used alone, at another volume
        except HomeError as e:
            log.warning("the speakers couldn't be joined: %s", e)
            self.pair_apart = "the other speaker"

    def _now_on(self, entity: str) -> None:
        self._main = entity
        self.room.devices = self._order(self.room.devices)

    async def picture(self, name: str) -> tuple[bytes, str] | None:
        """The picture of what's playing, by its Device.art name: (bytes, media type). Only one that's playing now."""
        if (path := self._pictures.get(name)) is None:
            return None
        if path.startswith("/"):
            return await self._picture(self.client, path)
        # Music services keep some on their own sites, and a radio station can say anything is its logo. So: without Home
        # Assistant's token, and only where the site can prove who it is, which nothing on the box or the home network can.
        if not path.startswith("https://"):
            return None
        async with httpx.AsyncClient(timeout=8) as c:
            return await self._picture(c, path)

    @staticmethod
    async def _picture(client: httpx.AsyncClient, url: str) -> tuple[bytes, str] | None:
        try:
            async with client.stream("GET", url) as r:
                kind, body = r.headers.get("content-type", "").split(";")[0].strip().lower(), b""
                if r.status_code != 200 or kind not in PICTURES:
                    return None
                async for part in r.aiter_bytes():
                    body += part
                    if len(body) > PICTURE_MAX:
                        return None
                return body, kind
        except httpx.HTTPError as e:
            log.info("no picture: %s", type(e).__name__)
            return None

    async def events(self, days: float = 1, start: dt.datetime | None = None) -> list[dict]:
        """Calendar events from `start` (default now) for `days` days: [{"summary", "start", "end", "all_day"}]."""
        if not self.room.calendar_entity:
            return []
        start = start or dt.datetime.now().astimezone()
        end = start + dt.timedelta(days=days)
        raw = await self._get(f"/api/calendars/{self.room.calendar_entity}", start=start.isoformat(), end=end.isoformat())
        return [event_of(e) for e in raw or []]

    async def add_event(self, summary: str, start: dict, end: dict, location: str = "", notes: str = "") -> None:
        """A new event on the calendar, through Home Assistant (its Google link can add and delete, not change).
        start/end: {"date": "YYYY-MM-DD"} or {"dateTime": "..."} as for Google."""
        if not self.room.calendar_entity:
            raise HomeError("no calendar")
        data = {"entity_id": self.room.calendar_entity, "summary": summary}
        if "date" in start:
            data["start_date"], data["end_date"] = start["date"], end["date"]
        else:
            data["start_date_time"], data["end_date_time"] = start["dateTime"], end["dateTime"]
        if location:
            data["location"] = location
        if notes:
            data["description"] = notes
        await self._call("calendar", "create_event", data)

    async def delete_event(self, uid: str, recurrence_id: str = "") -> None:
        """Delete one event (one occurrence of a repeating one). Only Home Assistant's WebSocket API can."""
        if not self.room.calendar_entity:
            raise HomeError("no calendar")
        import websockets
        url = self.s.ha_url.replace("https://", "wss://").replace("http://", "ws://") + "/api/websocket"
        msg = {"id": 1, "type": "calendar/event/delete", "entity_id": self.room.calendar_entity, "uid": uid}
        if recurrence_id:
            msg["recurrence_id"] = recurrence_id
        try:
            async with websockets.connect(url, open_timeout=10, close_timeout=2) as ws:
                await asyncio.wait_for(ws.recv(), 10)                          # auth_required
                await ws.send(json.dumps({"type": "auth", "access_token": self.s.ha_token}))
                if json.loads(await asyncio.wait_for(ws.recv(), 10)).get("type") != "auth_ok":
                    raise HomeError("Home Assistant refused the token")
                await ws.send(json.dumps(msg))
                r = json.loads(await asyncio.wait_for(ws.recv(), 20))
        except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as e:
            raise HomeError(f"calendar delete: {type(e).__name__}") from e
        if not r.get("success"):
            raise HomeError(f"calendar delete: {(r.get('error') or {}).get('message', 'refused')}")

    async def forecast(self) -> list[dict]:
        """The next few days from Home Assistant's weather entity: [{"date", "condition", "high", "low", "rain_mm"}]."""
        if not self.room.weather_entity:
            return []
        entity = self.room.weather_entity
        r = await self._send(lambda c: c.post("/api/services/weather/get_forecasts?return_response", json={"entity_id": entity, "type": "daily"}), "forecast")
        if r.status_code >= 400:
            raise HomeError(f"forecast -> {r.status_code}")
        data = r.json().get("service_response", {}).get(entity, {}).get("forecast", [])
        return [{"date": f.get("datetime", "")[:10], "condition": f.get("condition", ""), "high": f.get("temperature"),
                 "low": f.get("templow"), "rain_mm": f.get("precipitation")} for f in data[:5]]

    async def forecast_hours(self) -> dict:
        """The hours ahead from the same weather entity: {"type": "hourly", or "twice_daily" if that's all it has, or "" for neither,
        "hours": [see hour_of], "units": {"temp", "rain", "wind"}, "sunrise", "sunset": the next of each, "" if unknown}."""
        has = self._weather.get("supported_features") or 0
        kind = "hourly" if has & FORECAST_HOURLY else "twice_daily" if has & FORECAST_TWICE_DAILY else ""
        rows = []
        if kind and (entity := self.room.weather_entity):
            data = await self._call_response("weather", "get_forecasts", {"entity_id": entity, "type": kind})
            rows = sorted((hour_of(f) for f in data.get(entity, {}).get("forecast") or []), key=lambda h: dt.datetime.fromisoformat(h["time"]))
        return {"type": kind, "hours": rows, "sunrise": self._sun.get("next_rising") or "", "sunset": self._sun.get("next_setting") or "",
                "units": {"temp": self._weather.get("temperature_unit") or "°C", "rain": self._weather.get("precipitation_unit") or "mm",
                          "wind": self._weather.get("wind_speed_unit") or "km/h"}}

    async def _refresh_calendar(self, room: Room, entity: str) -> None:
        now = dt.datetime.now().astimezone()
        end = now + dt.timedelta(days=2)
        events = await self._get(f"/api/calendars/{entity}", start=now.isoformat(), end=end.isoformat())
        room.next_event, room.next_event_when = "", ""
        if events:
            ev = events[0]
            room.next_event = ev.get("summary", "")
            start = ev.get("start", {})
            room.next_event_when = start.get("dateTime") or start.get("date") or ""

    async def set_light(self, entity: str, on: bool, brightness: int | None = None, rgb: list[int] | None = None,
                        kelvin: int | None = None, effect: str | None = None, transition: float | None = None) -> None:
        """Any light change Home Assistant's light.turn_on can make. The values are checked by Actions."""
        d = self.room.find(entity, "light")
        fade = {"transition": transition} if transition is not None else {}
        if not on:
            await self._call("light", "turn_off", {"entity_id": entity, **fade})
            if d:
                d.on, d.brightness = False, 0
            return
        data = {"entity_id": entity, **fade}
        if brightness is not None:
            data["brightness_pct"] = max(1, min(100, int(brightness)))
        if rgb is not None:
            data["rgb_color"] = rgb
        elif kelvin is not None:
            data["color_temp_kelvin"] = kelvin
        if effect is not None:
            data["effect"] = effect
        await self._call("light", "turn_on", data)
        if d:
            d.on = True
            d.brightness = data.get("brightness_pct", d.brightness or 100)
            if rgb is not None:
                d.rgb, d.kelvin = rgb, None
            elif kelvin is not None:
                d.kelvin, d.rgb = kelvin, None
            if effect is not None:
                d.effect = "" if effect == "off" else effect

    async def set_heating(self, entity: str, temp: float) -> None:
        await self._call("climate", "set_temperature", {"entity_id": entity, "temperature": temp})
        if d := self.room.find(entity, "heating"):
            d.target = temp

    async def music(self, entity: str, action: str) -> None:
        services = {"play": "media_play", "pause": "media_pause", "stop": "media_stop", "next": "media_next_track",
                    "previous": "media_previous_track", "volume_up": "volume_up", "volume_down": "volume_down"}
        if action == "play":
            await self._take_over(entity)
        d = self.room.find(entity, "media")
        if action.startswith("volume") and d and d.pair and d.volume is not None:   # one step each would part them
            d.volume = max(0, min(100, d.volume + (VOLUME_STEP if action == "volume_up" else -VOLUME_STEP)))
            return await self.set_volume(entity, d.volume)
        await self._call("media_player", services[action], {"entity_id": entity}, timeout=MUSIC_TIMEOUT)
        if action in ("play", "pause", "stop") and (d := self.room.find(entity, "media")):
            d.playing = action == "play"
            if d.playing:
                self._now_on(entity)

    async def player_state(self, entity: str) -> str:
        """The speaker's real state from Home Assistant now ("playing", "paused", "idle", "buffering"...), not the
        guess made when a command was sent. The tile is updated to match."""
        st = await self._get(f"/api/states/{entity}")
        state = str((st or {}).get("state") or "")
        if d := self.room.find(entity, "media"):
            a = (st or {}).get("attributes") or {}
            d.playing, d.idle = state == "playing", state == "idle" and not (d.pair and a.get("media_title"))
            d.track = " - ".join(x for x in (a.get("media_title"), a.get("media_artist")) if x) or d.track
        return state

    async def play_music(self, entity: str, query: str, media_type: str | None = None, radio: bool = False,
                         enqueue: str = "replace") -> None:
        """Search and play through Music Assistant: "Arctic Monkeys", "Bohemian Rhapsody by Queen", a playlist...
        enqueue: replace (play now, drop the queue), next (after this track), add (end of the queue) or replace_next (after
        this track, instead of what was queued)."""
        data = {"entity_id": entity, "media_id": query, "enqueue": enqueue}
        if media_type:
            data["media_type"] = media_type
        if radio:
            data["radio_mode"] = True
        if enqueue == "replace":
            await self._take_over(entity)
        await self._call("music_assistant", "play_media", data, timeout=PLAY_TIMEOUT)
        if enqueue == "replace" and (d := self.room.find(entity, "media")):
            d.playing, d.idle = True, False
            self._now_on(entity)

    async def music_search(self, entry: str, query: str, media_type: str | None = None, limit: int = 5) -> dict:
        data = {"config_entry_id": entry, "name": query, "limit": limit}
        if media_type:
            data["media_type"] = [media_type]
        return await self._call_response("music_assistant", "search", data)

    async def spotify_ready(self, entry: str) -> bool:
        """Is Music Assistant's Spotify provider available? Home Assistant doesn't say, but Music Assistant leaves a provider
        that isn't connected out of its searches, so look for something Spotify always has. Not ready if it can't be asked."""
        try:
            res = await self.music_search(entry, SPOTIFY_PROBE, "track", limit=10)
        except HomeError:
            return False
        return any(str(x.get("uri") or "").startswith("spotify") for x in (res or {}).get("tracks") or [] if isinstance(x, dict))

    async def todo(self) -> list[dict]:
        """The open items on the synced reminders list: [{"summary", "due", "description"}]."""
        e = self.room.todo_entity
        if not e:
            return []
        r = await self._call_response("todo", "get_items", {"entity_id": e, "status": ["needs_action"]})
        return (r.get(e) or {}).get("items") or [] if isinstance(r, dict) else []

    async def music_library(self, entry: str, media_type: str, search: str = "", favorite: bool = False, limit: int = 25, order: str = "name") -> dict:
        data = {"config_entry_id": entry, "media_type": media_type, "limit": limit, "order_by": order}
        if search:
            data["search"] = search
        if favorite:
            data["favorite"] = True
        return await self._call_response("music_assistant", "get_library", data)

    async def music_queue(self, entity: str) -> dict:
        r = await self._call_response("music_assistant", "get_queue", {"entity_id": entity})
        return r.get(entity, {}) if isinstance(r, dict) else {}

    async def _music_api(self, command: str, **args):
        """Ask Music Assistant itself, for what its Home Assistant integration can't do. Its own token, never Home Assistant's."""
        try:
            r = await self.client.post(f"{self.s.ma_url}/api", json={"message_id": "sterling", "command": command, "args": args},
                                       headers={"Authorization": f"Bearer {self.s.ma_token}"}, timeout=MUSIC_TIMEOUT)
            if r.status_code >= 400:
                raise HomeError(f"{command} -> {r.status_code} {r.text[:120]}")
            body = r.json() if r.content else None
        except (httpx.HTTPError, ValueError) as e:
            raise HomeError(f"{command}: {type(e).__name__}") from e
        if isinstance(body, dict) and body.get("error_code"):
            raise HomeError(f"{command}: error {body['error_code']} {str(body.get('details') or '')[:120]}")
        return body.get("result", body) if isinstance(body, dict) else body

    async def song(self, uri: str) -> dict:
        """One song in full, with its id on each music service (the same song can have a library uri and a Spotify one)."""
        r = await self._music_api("music/item_by_uri", uri=uri)
        if not isinstance(r, dict):
            raise HomeError("music/item_by_uri: no song")
        return r

    async def playlist_tracks(self, playlist_id: str) -> list[dict]:
        """The songs in a library playlist, read fresh from Spotify."""
        r = await self._music_api("music/playlists/playlist_tracks", item_id=playlist_id,
                                  provider_instance_id_or_domain="library", force_refresh=True)
        if not isinstance(r, list):
            raise HomeError("music/playlists/playlist_tracks: no list")
        return [x for x in r if isinstance(x, dict)]

    async def add_to_playlist(self, playlist_id: str, uri: str) -> None:
        await self._music_api("music/playlists/add_playlist_tracks", db_playlist_id=playlist_id, uris=[uri])

    async def create_playlist(self, name: str) -> None:
        """A new, empty playlist on his Spotify (not one of Music Assistant's own)."""
        await self._music_api("music/playlists/create_playlist", name=name, provider_instance_or_domain="spotify")

    async def library_add(self, uri: str) -> None:
        """Save a song or album, or follow an artist, on Spotify."""
        await self._music_api("music/library/add_item", item=uri)

    async def library_remove(self, media_type: str, item_id: str) -> None:
        """The opposite, by its library id. For one of his own playlists this deletes it, which is how Spotify does it too.
        Never recursive: that would take an artist's songs and albums out of the library with them."""
        await self._music_api("music/library/remove_item", media_type=media_type, library_item_id=item_id, recursive=False)

    async def artist_albums(self, artist_id: str) -> list[dict]:
        """An artist's albums and singles on Spotify, by the artist's library id."""
        r = await self._music_api("music/artists/artist_albums", item_id=artist_id, provider_instance_id_or_domain="library")
        if not isinstance(r, list):
            raise HomeError("music/artists/artist_albums: no list")
        return [x for x in r if isinstance(x, dict)]

    async def queue_items(self, queue_id: str, start: int = 0) -> list[dict]:
        """The songs in a queue from this place on, QUEUE_PAGE at most. Home Assistant only gives the one playing and the next."""
        r = await self._music_api("player_queues/items", queue_id=queue_id, limit=QUEUE_PAGE, offset=start)
        if not isinstance(r, list):
            raise HomeError("player_queues/items: no list")
        return [x for x in r if isinstance(x, dict)]

    async def queue_remove(self, queue_id: str, item_id: str) -> None:
        await self._music_api("player_queues/delete_item", queue_id=queue_id, item_id_or_index=item_id)

    async def queue_move(self, queue_id: str, item_id: str, shift: int) -> None:
        """Move a queued song this many places down, or up if it's negative."""
        await self._music_api("player_queues/move_item", queue_id=queue_id, queue_item_id=item_id, pos_shift=shift)

    async def queue_play(self, queue_id: str, item_id: str) -> None:
        """Jump to a queued song now."""
        await self._music_api("player_queues/play_index", queue_id=queue_id, index=item_id)

    async def transfer_music(self, source: str, dest: str) -> None:
        """Move what's playing, and its queue, from one Music Assistant speaker to another."""
        await self._take_over(dest)
        await self._call("music_assistant", "transfer_queue", {"entity_id": dest, "source_player": source, "auto_play": True}, timeout=MUSIC_TIMEOUT)
        if d := self.room.find(source, "media"):
            d.playing = False
        if any(d.pair for d in self.room.of("media")) and (d := self.room.find(dest, "media")):
            d.playing = True
            self._now_on(dest)

    async def press(self, button: str) -> None:
        await self._call("button", "press", {"entity_id": button})

    async def set_volume(self, entity: str, percent: int) -> None:
        await self._call("media_player", "volume_set", {"entity_id": entity, "volume_level": round(percent / 100, 2)})
        if entity == self.s.pair_player and self.s.pair_with:
            try:
                await self._call("media_player", "volume_set", {"entity_id": self.s.pair_with, "volume_level": round(self._other_half(percent) / 100, 2)})
            except HomeError as e:   # it's off or gone: the soundbar's half still did as he asked
                log.warning("the other speaker's volume: %s", e)

    async def seek(self, entity: str, seconds: float) -> None:
        await self._call("media_player", "media_seek", {"entity_id": entity, "seek_position": seconds})

    async def shuffle_repeat(self, entity: str, shuffle: bool | None = None, repeat: str | None = None) -> None:
        if shuffle is not None:
            await self._call("media_player", "shuffle_set", {"entity_id": entity, "shuffle": shuffle})
        if repeat is not None:
            await self._call("media_player", "repeat_set", {"entity_id": entity, "repeat": repeat})
        if d := self.room.find(entity, "media"):
            d.shuffle = d.shuffle if shuffle is None else shuffle
            d.repeat = d.repeat if repeat is None else repeat

    async def controls(self, kind: str) -> dict:
        """Every control Home Assistant has for one kind of device: {name: {"description", "fields"}}."""
        return next((d["services"] for d in await self._get("/api/services") if d.get("domain") == kind), {})

    async def control(self, entity: str, service: str, data: dict) -> None:
        """Any of them. What's allowed is control.refuse's business, which must be asked first."""
        await self._call(entity.split(".", 1)[0], service, {**data, "entity_id": entity})

    async def notify(self, message: str) -> None:
        if not self.s.notify_service:
            return
        await self._call("notify", self.s.notify_service, {"title": "Sterling", "message": message})


class FakeHome:
    """Demo mode: a pretend room so everything works before Home Assistant is set up.
    Tests can swap `room.devices` to simulate devices coming and going."""

    def __init__(self, settings=None, devices: list[Device] | None = None):
        self.s = settings
        if devices is None:
            devices = [Device("light.demo_lamp", "light", "Demo lamp", on=True, brightness=60, colour=True, whites=True,
                              kelvin_range=(2500, 6500), effects=["Aurora", "Candlelight"]),
                       Device("climate.demo_radiator", "heating", "Demo radiator", current=19.5, target=20.0),
                       Device("media_player.demo_speaker", "media", "Demo speaker", playing=True, track="Lo-fi beats", search=True,
                              ma_entry="demo", like_button="button.demo_speaker_favorite_current_song",
                              playlists=True, can_shuffle=True, can_repeat=True, repeat="off", volume=30, duration=200)]
        tomorrow = dt.datetime.now().astimezone().replace(hour=7, minute=30, second=0, microsecond=0) + dt.timedelta(days=1)
        self.room = Room(online=True, devices=devices, calendar=True, next_event="Work", next_event_when=tomorrow.isoformat())
        self.room.weather, self.room.weather_entity = "cloudy, 8°C", "weather.demo"
        self.demo_events: list[dict] | None = None   # None: just the demo "Work" event
        self.demo_forecast = [{"date": (tomorrow.date()).isoformat(), "condition": "rainy", "high": 9, "low": 4, "rain_mm": 3.2}]
        hour = dt.datetime.now().astimezone().replace(minute=0, second=0, microsecond=0)
        self.demo_hours = {"type": "hourly", "units": {"temp": "°C", "rain": "mm", "wind": "km/h"}, "sunrise": "", "sunset": "", "hours": [
            {"time": (hour + dt.timedelta(hours=n)).isoformat(), "condition": "cloudy", "temp": 8, "rain_chance": 10, "rain": 0, "wind": 12, "gust": 20}
            for n in range(48)]}
        self.notifications: list[str] = []
        self.calls: list[tuple] = []
        self.extra: dict[str, dict] = {}
        self.stalled: set[str] = set()   # speakers that accept play but stay silent (tests)
        self.spotify_up = True           # False: Music Assistant's Spotify is still reconnecting (tests)
        self.pictures: dict[str, tuple[bytes, str]] = {}   # art name -> picture (tests)
        self.playlist_songs: dict[str, list[dict]] = {}    # playlist id -> the songs in it
        self.playlist_names = ["Chill Evenings", "Gym", "Road Trip", "Favourite Songs 🎧"]   # their ids count from 1
        self.saved: set[str] = set()                       # uris of the songs, albums and artists in his library
        self.releases: dict[str, list[dict]] = {}          # artist id -> albums
        self.queued = [{"queue_item_id": f"q{i}", "name": f"Demo Band - {n}", "media_item": {"name": n, "artists": [{"name": "Demo Band"}]}}
                       for i, n in enumerate(("Next One", "Second Song", "Third Song"), 1)]   # after the one playing, "q0"
        self.queue_now = "q0"

    @property
    def states(self) -> dict:
        """The demo room as Home Assistant would list it, plus whatever a test adds to extra."""
        def state(d):
            return ("playing" if d.playing else "paused") if d.kind == "media" else ("on" if d.on else "off") if d.kind == "light" else "heat"
        return {d.id: {"state": state(d), "attributes": {"friendly_name": d.name}} for d in self.room.devices} | self.extra

    async def controls(self, kind: str) -> dict:
        return {"turn_on": {"description": "Turns it on.", "fields": {"transition": {}}}, "turn_off": {"description": "Turns it off.", "fields": {}}}

    async def control(self, entity: str, service: str, data: dict) -> None:
        self.calls.append(("control", entity, service, data))

    async def refresh(self) -> Room:
        return self.room

    async def picture(self, name: str) -> tuple[bytes, str] | None:
        return self.pictures.get(name)

    async def events(self, days: float = 1, start: dt.datetime | None = None) -> list[dict]:
        if not self.room.calendar:
            return []
        start = start or dt.datetime.now().astimezone()
        evs = self.demo_events if self.demo_events is not None else [
            {"summary": self.room.next_event, "start": self.room.next_event_when, "end": "", "all_day": False}]
        out = []
        for e in evs:
            try:
                t = dt.datetime.fromisoformat(e["start"])
                t = t if t.tzinfo else t.astimezone()
            except ValueError:
                continue
            if start <= t < start + dt.timedelta(days=days):
                out.append(e)
        return out

    async def forecast(self) -> list[dict]:
        return list(self.demo_forecast) if self.room.weather else []

    async def forecast_hours(self) -> dict:
        return self.demo_hours

    async def add_event(self, summary: str, start: dict, end: dict, location: str = "", notes: str = "") -> None:
        s = start.get("dateTime") or start["date"]
        if self.demo_events is None:
            self.demo_events = []
        self.demo_events.append({"summary": summary, "start": s, "end": end.get("dateTime") or end.get("date"),
                                 "all_day": "date" in start, "uid": f"demo-{len(self.demo_events) + 1}", "recurrence_id": "",
                                 "location": location})
        self.calls.append(("add_event", summary, s))

    async def delete_event(self, uid: str, recurrence_id: str = "") -> None:
        before = len(self.demo_events or [])
        self.demo_events = [e for e in (self.demo_events or []) if e.get("uid") != uid]
        if len(self.demo_events) == before:
            raise HomeError("no such event")
        self.calls.append(("delete_event", uid, recurrence_id))

    def _dev(self, entity: str, kind: str) -> Device:
        d = self.room.find(entity, kind)
        if d is None:
            raise HomeError(f"{entity} not found")
        return d

    async def set_light(self, entity: str, on: bool, brightness: int | None = None, rgb: list[int] | None = None,
                        kelvin: int | None = None, effect: str | None = None, transition: float | None = None) -> None:
        d = self._dev(entity, "light")
        extra = {k: v for k, v in (("rgb", rgb), ("kelvin", kelvin), ("effect", effect), ("transition", transition)) if v is not None}
        self.calls.append(("light", entity, on, brightness) + ((extra,) if extra else ()))
        d.on = on
        if on:
            if rgb is not None:
                d.rgb, d.kelvin = rgb, None
            elif kelvin is not None:
                d.kelvin, d.rgb = kelvin, None
            if effect is not None:
                d.effect = "" if effect == "off" else effect
        d.brightness = (max(1, min(100, int(brightness))) if brightness is not None else (d.brightness or 60)) if on else 0

    async def set_heating(self, entity: str, temp: float) -> None:
        self._dev(entity, "heating").target = temp
        self.calls.append(("heating", entity, temp))

    async def music(self, entity: str, action: str) -> None:
        d = self._dev(entity, "media")
        self.calls.append(("music", entity, action))
        if action in ("play", "pause", "stop"):
            d.playing = action == "play"
        elif action == "next":
            d.track = "Next track"

    async def player_state(self, entity: str) -> str:
        if entity in self.stalled:   # tests: Music Assistant said yes, but nothing plays
            self._dev(entity, "media").playing = False
            return "paused"
        return "playing" if self._dev(entity, "media").playing else "paused"

    async def play_music(self, entity: str, query: str, media_type: str | None = None, radio: bool = False,
                         enqueue: str = "replace") -> None:
        d = self._dev(entity, "media")
        self.calls.append(("play_music", entity, query, media_type, radio) + ((enqueue,) if enqueue != "replace" else ()))
        if enqueue == "replace":
            d.playing, d.idle, d.track = True, False, query

    async def music_search(self, entry: str, query: str, media_type: str | None = None, limit: int = 5) -> dict:
        self.calls.append(("music_search", entry, query, media_type))
        art = [{"name": "Demo Band"}]
        return {"artists": art, "albums": [{"name": "Demo Album", "artists": art}],
                "tracks": [{"name": f"{query.title()} (song)", "artists": art, "album": {"name": "Demo Album"}, "uri": "spotify://track/demo"}],
                "playlists": [{"name": f"{query.title()} Mix", "owner": "Spotify"}], "radio": []}

    async def spotify_ready(self, entry: str) -> bool:
        return self.spotify_up

    async def music_library(self, entry: str, media_type: str, search: str = "", favorite: bool = False, limit: int = 25, order: str = "name") -> dict:
        self.calls.append(("music_library", entry, media_type, search, favorite) + ((order,) if order != "name" else ()))
        return {"items": [{"name": n, "uri": f"library://playlist/{i}"} for i, n in enumerate(self.playlist_names, 1) if n and search.lower() in n.lower()]}

    async def music_queue(self, entity: str) -> dict:
        d = self._dev(entity, "media")
        art = [{"name": "Demo Band"}]
        return {"queue_id": entity, "current_index": 0, "items": 12, "shuffle_enabled": d.shuffle, "repeat_mode": d.repeat or "off", "elapsed_time": 65,
                "current_item": {"queue_item_id": self.queue_now, "name": d.track, "duration": 200, "media_item": {"name": d.track, "artists": art, "album": {"name": "Demo Album"}}},
                "next_item": {"name": "Demo Band - Next One", "media_item": {"name": "Next One", "artists": art}}}

    async def song(self, uri: str) -> dict:
        if "://playlist/" in uri:
            return {"uri": uri, "is_editable": True}
        return {"uri": uri, "provider": "library", "item_id": uri} if uri in self.saved else {"uri": uri}

    async def create_playlist(self, name: str) -> None:
        self.calls.append(("create_playlist", name))
        self.playlist_names.append(name)

    async def library_add(self, uri: str) -> None:
        self.calls.append(("library_add", uri))
        self.saved.add(uri)

    async def library_remove(self, media_type: str, item_id: str) -> None:
        self.calls.append(("library_remove", media_type, item_id))
        if media_type == "playlist":
            self.playlist_names[int(item_id) - 1] = ""   # the others keep their ids
        self.saved.discard(item_id)

    async def artist_albums(self, artist_id: str) -> list[dict]:
        return list(self.releases.get(artist_id, []))

    async def queue_items(self, queue_id: str, start: int = 0) -> list[dict]:
        return ([{"queue_item_id": self.queue_now}] + self.queued)[start:start + QUEUE_PAGE]

    async def queue_remove(self, queue_id: str, item_id: str) -> None:
        self.calls.append(("queue_remove", queue_id, item_id))
        self.queued = [x for x in self.queued if x["queue_item_id"] != item_id]

    async def queue_move(self, queue_id: str, item_id: str, shift: int) -> None:
        self.calls.append(("queue_move", queue_id, item_id, shift))
        i = next(i for i, x in enumerate(self.queued) if x["queue_item_id"] == item_id)
        self.queued.insert(i + shift, self.queued.pop(i))

    async def queue_play(self, queue_id: str, item_id: str) -> None:
        self.calls.append(("queue_play", queue_id, item_id))
        i = next(i for i, x in enumerate(self.queued) if x["queue_item_id"] == item_id)
        self.queue_now, self.queued = item_id, self.queued[i + 1:]

    async def transfer_music(self, source: str, dest: str) -> None:
        a, b = self._dev(source, "media"), self._dev(dest, "media")
        self.calls.append(("transfer_music", source, dest))
        a.playing, b.playing, b.track = False, True, a.track

    async def playlist_tracks(self, playlist_id: str) -> list[dict]:
        return list(self.playlist_songs.get(playlist_id, []))

    async def add_to_playlist(self, playlist_id: str, uri: str) -> None:
        self.calls.append(("add_to_playlist", playlist_id, uri))
        self.playlist_songs.setdefault(playlist_id, []).append({"uri": uri})

    async def press(self, button: str) -> None:
        self.calls.append(("press", button))

    async def set_volume(self, entity: str, percent: int) -> None:
        self._dev(entity, "media").volume = percent
        self.calls.append(("set_volume", entity, percent))

    async def seek(self, entity: str, seconds: float) -> None:
        self.calls.append(("seek", entity, seconds))

    async def shuffle_repeat(self, entity: str, shuffle: bool | None = None, repeat: str | None = None) -> None:
        d = self._dev(entity, "media")
        self.calls.append(("shuffle_repeat", entity, shuffle, repeat))
        d.shuffle = d.shuffle if shuffle is None else shuffle
        d.repeat = d.repeat if repeat is None else repeat

    async def notify(self, message: str) -> None:
        self.notifications.append(message)
