"""Sterling with invented devices, an invented room and a scripted Claude, for run_look.py: nothing is spent and nothing
real is touched. POST /p with [[what, ...], ...] changes things part-way through a test."""
import asyncio
import copy
import datetime as dt
import json
import shutil
import sys
import time
from pathlib import Path

from fastapi import Request
from fastapi.responses import HTMLResponse

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (0, 1, 2)]   # here, helpers, sterling
import invented_room  # noqa: E402
from chat_core import Slow  # noqa: E402
from helpers import resp, settings, text, tool  # noqa: E402
from sterling.home import Device, FakeHome  # noqa: E402
from sterling.main import create_app  # noqa: E402
from sterling.memory import Memory  # noqa: E402

DATA = Path("/tmp/d")
LAMP = dict(id="light.lamp", kind="light", name="Lamp", on=True, brightness=70, colour=True, whites=True, kelvin_range=(2000, 6500), kelvin=2700)
SPEAKER = dict(id="media_player.speaker", kind="media", name="Speaker", playing=True, track="Blue in Green - Miles Davis", search=True, ma_entry="x",
               like_button="button.like", can_shuffle=True, can_repeat=True, repeat="off", volume=30, duration=337, art="cover")


class Asked(Slow):
    def pick(self, last):
        if "tool_result" in last:
            return resp("end_turn", text("A quiet day, sir.")), 0.05
        if "slowly" in last:
            return resp("end_turn", text("Hello there. " * 12)), 0.1
        if "tomorrow" in last:
            return resp("tool_use", tool("calendar_find", {"days": 2}, "a"), tool("weather_forecast", {}, "b")), 0
        if "playing" in last:
            return resp("tool_use", tool("music_queue", {}, "a")), 0
        return super().pick(last)


def get_app():
    now = dt.datetime.now().astimezone().replace(minute=0, second=0, microsecond=0)
    at = lambda days, hour: (now.replace(hour=hour) + dt.timedelta(days=days)).isoformat()
    invented_room.write(DATA / "room")
    s = settings(pin="1234", anthropic_key="x", ha_url="http://nowhere.invalid", ha_token="x", area="bedroom", data_dir=DATA)
    home = FakeHome(s, [Device(**LAMP), Device(**SPEAKER)])
    home.room.weather, home.room.sun = "cloudy, 6°C", -20
    home.pictures["cover"] = (invented_room.png((40, 80, 130, 255)), "image/png")
    home.demo_events = [{"summary": "Dentist", "start": at(1, 16), "end": at(1, 17), "all_day": False, "location": "", "uid": "1", "recurrence_id": ""}]
    home.demo_forecast = [{"date": (now + dt.timedelta(days=n)).date().isoformat(), "condition": "cloudy", "high": 7, "low": 2, "rain_mm": 0} for n in range(4)]
    memory = Memory(":memory:")
    memory.add_reminder("Order the oak", now.timestamp() + 5400)
    app = create_app(s, home=home, memory=memory, background=False)
    hub = app.state.hub
    hub.brain.client = Asked()
    hub.think_up_ideas = lambda *a: None

    busy = {"ms": 0}

    @app.get("/phone")
    def phone():
        """The real page. With ["busy", ms], one that stops for that long under every finger, as a phone does while it draws the room."""
        page = (s.web_dir / "phone/index.html").read_text()
        stop = "addEventListener('pointerdown', () => setTimeout(() => { const t = Date.now(); while (Date.now() - t < %d); }, 30), true)" % busy["ms"]
        return HTMLResponse(page.replace("<head>", f"<head><script>{stop}</script>", 1) if busy["ms"] else page)
    app.router.routes.insert(0, app.router.routes.pop())          # ahead of the one it stands in for

    @app.post("/p")
    async def poke(request: Request):
        for what, *a in await request.json():
            if what == "set":
                for k, v in a[1].items():
                    setattr(home.room.find(a[0]), k, v)
            elif what == "gone":
                home.room.devices = [d for d in home.room.devices if d.id != a[0]]
            elif what == "back":
                home.room.devices.append(Device(**{**(LAMP if a[0] == "lamp" else SPEAKER if a[0] == "speaker" else {}), **(a[1] if len(a) > 1 else {})}))
            elif what == "hub":
                for k, v in a[0].items():
                    setattr(hub, k, v)
            elif what == "queue":                                 # what Music Assistant says is playing and next, which can be behind
                home.__dict__.pop("music_queue", None)
                if a:
                    item = lambda name: {"media_item": {"name": name, "artists": [{"name": "Band"}]}}
                    async def queue(entity, now=a[0], then=a[1]):
                        return {"items": 9, "current_item": item(now), "next_item": item(then)}
                    home.music_queue = queue
            elif what == "upgrades":                              # [title, status, hours ago], newest first. [] is none
                shutil.rmtree(DATA / "upgrades", ignore_errors=True)
                for title, status, ago in a[0]:
                    then = time.time() - ago * 3600
                    hub.upgrades.save(hub.upgrades.queue(title, "") | {"status": status, "created": then, "updated": then, "summary": f"It's in: {title}."})
            elif what == "busy":
                busy["ms"] = a[0]
            elif what == "feeds":                                 # the calendar and the weather, which nothing looks up by itself here
                await hub.refresh_feeds()
            elif what == "deep":
                hub.actions.set_deep(a[0])
            elif what == "private":
                await hub.set_private(a[0])
            elif what == "tell":
                await hub.to(a[0], a[1])
            elif what == "ask":
                memory.add_approval(a[0], a[1], {"type": "nothing"})
            elif what == "remember":
                memory.add_fact(a[0])
            elif what == "alarm":
                soon = dt.datetime.now().astimezone() + dt.timedelta(minutes=1)
                hub.actions.set_alarm(soon.strftime("%H:%M"))
                await hub.check_alarms(soon + dt.timedelta(seconds=5))
            elif what == "room":                                  # its files change: gone, as they were, or with a piece moved
                shutil.rmtree(DATA / "room", ignore_errors=True)
                if a[0]:
                    invented_room.write(DATA / "room")
                if len(a) > 1:
                    room = copy.deepcopy(invented_room.ROOM)
                    room["items"]["soundbar"]["pos"] = a[1]
                    (DATA / "room/room.json").write_text(json.dumps(room))
                await hub.tick()
        await hub.push_state()
        return {"ok": True}
    return app
