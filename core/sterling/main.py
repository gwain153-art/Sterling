"""Sterling core: serves the wall and phone apps and the WebSocket they share."""
from __future__ import annotations

import asyncio
import gzip
import hashlib
import hmac
import html
import logging
import ipaddress
import os
import time
from pathlib import Path
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

from .config import load_settings
from .home import FakeHome, HomeAssistant
from .hub import Client, Hub
from .memory import Memory

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per HA request every 10 s is just noise
LOCAL = {"127.0.0.1", "::1", "localhost"}
ROOM_FILES = {"room.json": "application/json", "room.glb": "model/gltf-binary", "light_lamp.png": "image/png", "light_rest.png": "image/png"}
PRIVATE = {"Cross-Origin-Resource-Policy": "same-origin", "X-Content-Type-Options": "nosniff"}   # for his own files
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "cf-connecting-ip", "x-real-ip", "tailscale-user-login")


WRONG_PINS, LOCK_FOR, LOCK_MOST = 10, 15 * 60, 24 * 3600


class Guesses:
    """Wrong PINs from each address. After WRONG_PINS different ones it's locked out for a while, longer each time, so
    trying them all takes years. The same wrong one again doesn't count: that's a phone with an old PIN, not somebody guessing."""

    def __init__(self, clock=time.monotonic):
        self.clock, self._by = clock, {}

    @staticmethod
    def _who(host: str | None) -> str:
        try:
            ip = ipaddress.ip_address((host or "").split("%")[0])
        except ValueError:
            return host or ""
        return str(ipaddress.ip_network(f"{ip}/64", strict=False)) if ip.version == 6 else str(ip)   # one device can have many IPv6 addresses

    def locked(self, host: str | None) -> bool:
        return self.clock() < self._by.get(self._who(host), {}).get("until", 0)

    def wrong(self, host: str | None, pin: str) -> None:
        if len(self._by) > 1000:
            self._by = {k: v for k, v in self._by.items() if v["locks"]}
        g = self._by.setdefault(self._who(host), {"pins": set(), "locks": 0, "until": 0})
        g["pins"].add(hashlib.sha256(pin.encode()).digest())
        if len(g["pins"]) >= WRONG_PINS:
            g["until"] = self.clock() + min(LOCK_FOR * 2 ** g["locks"], LOCK_MOST)
            g["locks"] = min(g["locks"] + 1, 20)
            g["pins"] = set()
            logging.getLogger("sterling").warning("too many wrong PINs from %s: locked out for a while", host)

    def right(self, host: str | None) -> None:
        self._by.pop(self._who(host), None)


def own_page(headers) -> bool:
    """Is this from the box's own screen or voice, not a website open in a browser on the box? A browser says which page is
    asking (Origin), and the address it thinks it's talking to (Host): a website can't fake either as localhost."""
    try:
        names = [urlsplit(f"//{headers.get('host', '')}").hostname]
        if "origin" in headers:
            names.append(urlsplit(headers["origin"]).hostname)
            if urlsplit(headers["origin"]).netloc != headers.get("host", ""):
                return False
    except ValueError:
        return False
    return all(n in LOCAL for n in names)


def page(title: str, text: str) -> str:
    """A plain page in the screens' colours, for the Gmail sign-in steps."""
    return (f"<!DOCTYPE html><html lang=en-GB><meta charset=utf-8><meta name=viewport content='width=device-width'><title>{html.escape(title)}</title>"
            "<link rel=stylesheet href=/s/shared/theme.css>"
            "<body style='background:#121416;color:#ECEAE4;font:18px/1.5 var(--type,system-ui);display:grid;place-items:center;min-height:90vh;margin:0'>"
            f"<main style='max-width:520px;background:#1C1F22;border-radius:16px;padding:28px 32px;margin:16px'><h1 style='font-size:24px;font-weight:500;margin:0 0 8px'>"
            f"{html.escape(title)}</h1><p style='margin:0;color:#9A9FA3'>{text}</p></main>")


def code_version(web_dir: Path) -> str:
    """STERLING_VERSION (the git commit, set at build) plus a hash of the code actually being served,
    so the screens can tell when Sterling has been updated."""
    h = hashlib.sha1()
    for root in (Path(__file__).resolve().parent, Path(web_dir)):
        for f in sorted(root.rglob("*")):
            if f.is_file() and f.suffix in (".py", ".js", ".css", ".html"):
                h.update(f.name.encode()); h.update(f.read_bytes())
    tag = os.getenv("STERLING_VERSION", "").strip()
    return f"{tag}-{h.hexdigest()[:6]}" if tag else h.hexdigest()[:8]


def create_app(settings=None, home=None, memory=None, brain=None, background: bool = True) -> FastAPI:
    s = settings or load_settings()
    home = home or (FakeHome(s) if s.demo else HomeAssistant(s))
    memory = memory or Memory(s.data_dir / "sterling.db")
    version = code_version(s.web_dir)
    hub = Hub(s, home, memory, brain, version=version)

    @asynccontextmanager
    async def lifespan(app):
        task = asyncio.create_task(hub.run_forever(float(os.getenv("STERLING_TICK", "10")))) if background else None
        yield
        if task:
            task.cancel()

    app = FastAPI(title="Sterling", lifespan=lifespan)
    app.state.hub = hub

    @app.middleware("http")
    async def no_stale_pages(request, call_next):
        """Always revalidate pages and scripts, so a refresh after an update gets the new version."""
        resp = await call_next(request)
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    guesses = Guesses()

    def allowed(socket: WebSocket | Request, device: str, token: str) -> bool:
        """Phones always need the PIN. Only the wall screen and the voice service on the box itself get in
        without it, never through a proxy or tunnel (those add forwarding headers), and never for another website's page."""
        if not s.pin:
            return True
        host = socket.client.host if socket.client else None
        if host and host.startswith("::ffff:"):  # IPv4 arriving on the IPv6 socket, e.g. ::ffff:127.0.0.1
            host = host[7:]
        proxied = any(h in socket.headers for h in PROXY_HEADERS)
        if device in ("wall", "voice") and host in LOCAL and not proxied and own_page(socket.headers):
            return True
        if guesses.locked(host):   # even the right PIN: otherwise a guesser would still find out which it is
            return False
        if hmac.compare_digest((token or "").encode(), s.pin.encode()):
            guesses.right(host)
            return True
        if token:
            guesses.wrong(host, token)
        return False

    @app.get("/")
    def root():
        return RedirectResponse("/phone")

    screens = s.web_dir / "classic" if s.look == "classic" else s.web_dir   # LOOK=classic: the screens before the 3D room

    @app.get("/wall")
    def wall():
        return FileResponse(screens / "wall" / "index.html")

    @app.get("/phone")
    def phone():
        return FileResponse(screens / "phone" / "index.html")

    packed: dict[str, tuple[str, bytes]] = {}

    @app.get("/room/{name}")
    def room_file(request: Request, name: str, device: str = "phone"):
        """George's room for the 3D view (data/room, made by room/build.py). It's private, so it takes the same check as the
        WebSocket: the PIN (in a header, so it's never in a log) or the wall screen on the box itself. No file: no room."""
        if not allowed(request, device, request.headers.get("x-sterling-pin", "")):
            return Response(status_code=401)
        path = s.data_dir / "room" / name
        if name not in ROOM_FILES or not path.is_file():
            return Response(status_code=404)
        st = path.stat()
        tag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
        headers = {"ETag": tag, "Vary": "Accept-Encoding", **PRIVATE}
        if request.headers.get("if-none-match") == tag:   # the screen still has it from last time
            return Response(status_code=304, headers=headers)
        if name.endswith(".png") or "gzip" not in request.headers.get("accept-encoding", ""):
            return FileResponse(path, media_type=ROOM_FILES[name], headers=headers)
        if packed.get(name, ("",))[0] != tag:   # the shapes are half the size packed, which his phone notices
            packed[name] = (tag, gzip.compress(path.read_bytes(), 6))
        return Response(packed[name][1], media_type=ROOM_FILES[name], headers={**headers, "Content-Encoding": "gzip"})

    @app.get("/art/{name}")
    async def art(request: Request, name: str, device: str = "phone"):
        """The picture of what's playing now, fetched from Home Assistant: its address there has a key in it, so the screens
        only ever know the name. The same check again."""
        if not allowed(request, device, request.headers.get("x-sterling-pin", "")):
            return Response(status_code=401)
        got = await home.picture(name)
        return Response(got[0], media_type=got[1], headers=PRIVATE) if got else Response(status_code=404)

    def local_request(request: Request) -> bool:
        host = request.client.host if request.client else None
        if host and host.startswith("::ffff:"):
            host = host[7:]
        return host in LOCAL and not any(h in request.headers for h in PROXY_HEADERS)

    gmail = hub.actions.gmail
    redirect = lambda request: f"http://localhost:{request.url.port or 8000}/gmail/callback"

    @app.get("/gmail/connect")
    def gmail_connect(request: Request):
        """Sign Sterling in to George's Gmail. Only from a browser on the box itself (the redirect is localhost)."""
        if not local_request(request):
            return HTMLResponse(page("Open this on the Sterling box itself", "Use the browser on the mini PC: http://localhost:8000/gmail/connect"), 403)
        if not gmail.configured:
            return HTMLResponse(page("Google isn't set up", "Save the client file from Google Cloud as ~/sterling/data/gmail_client.json first."), 400)
        if request.url.hostname != "localhost":
            return RedirectResponse(f"http://localhost:{request.url.port or 8000}/gmail/connect")
        return RedirectResponse(gmail.auth_url(redirect(request)))

    @app.get("/gmail/callback")
    async def gmail_callback(request: Request, code: str = "", state: str = "", error: str = ""):
        if not local_request(request):
            return HTMLResponse(page("Not here", "Gmail is only connected from the box itself."), 403)
        if error or not code:
            return HTMLResponse(page("Google wasn't connected", f"Google said: {html.escape(error or 'no code')}. Try again: /gmail/connect"), 400)
        try:
            await gmail.finish(code, state, redirect(request))
        except Exception as e:
            return HTMLResponse(page("Google wasn't connected", html.escape(str(e))), 400)
        await hub.refresh_feeds()   # the wall's mail panel fills straight away
        return HTMLResponse(page("Google connected", "Sterling can now read your mail, write drafts and edit your calendar. Sending an email always waits for your OK. You can close this tab."))

    @app.get("/api/health")
    def health():
        return {"ok": True, "version": version, "demo": s.demo, "claude": hub.brain.available,
                "clients": len(hub.clients), "home_online": home.room.online,
                "area": s.area, "devices": [d.name for d in home.room.devices]}

    @app.websocket("/ws")
    async def ws(socket: WebSocket, device: str = "phone", token: str = ""):
        if device not in ("wall", "phone", "voice"):
            await socket.close(code=4400)
            return
        if not allowed(socket, device, token):
            await socket.accept()
            await socket.send_json({"t": "auth", "ok": False})
            await socket.close(code=4401)
            return
        await socket.accept()
        await socket.send_json({"t": "auth", "ok": True})
        client = Client(socket, device)
        await hub.join(client)
        try:
            async def handle(msg: dict) -> None:
                    try:
                        await hub.handle(client, msg)
                    except Exception:  # one failed request must not cut the device off without a reply
                        logging.getLogger("sterling").exception("handling %s from %s failed", msg.get("t"), device)
                        if msg.get("t") == "say":  # logged as an error, so the request isn't left unanswered in the history
                            hub.mem.log("sterling", "sterling", "Sorry, something went wrong with that one.", kind="error")
                        await hub._send(client, {"t": "msg", "role": "sterling", "text": "Sorry, something went wrong with that one.",
                                                 "chips": [], "speak": device in ("wall", "voice")})
                        await hub._send(client, {"t": "mode", "mode": "idle"})

            while True:
                msg = await socket.receive_json()
                if not isinstance(msg, dict):
                    continue
                if msg.get("t") == "say" and device != "voice":
                    hub._background(handle(msg))   # so he can stop it, add to it or use the room while it's answered
                else:
                    await handle(msg)
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            hub.drop(client)

    app.mount("/s", StaticFiles(directory=s.web_dir), name="static")
    return app


app = None


def get_app():  # uvicorn factory entry point
    return create_app()
