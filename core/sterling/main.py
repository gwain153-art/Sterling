"""Sterling core: serves the wall and phone apps and the WebSocket they share."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
import os
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .config import load_settings
from .home import FakeHome, HomeAssistant
from .hub import Client, Hub
from .memory import Memory

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per HA request every 10 s is just noise
LOCAL = {"127.0.0.1", "::1", "localhost"}
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "cf-connecting-ip", "x-real-ip", "tailscale-user-login")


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

    def allowed(socket: WebSocket, device: str, token: str) -> bool:
        """Phones always need the PIN. Only the wall screen and the voice service on the box itself get in
        without it, and never through a proxy or tunnel (those add forwarding headers)."""
        if not s.pin or hmac.compare_digest(token or "", s.pin):
            return True
        host = socket.client.host if socket.client else None
        if host and host.startswith("::ffff:"):  # IPv4 arriving on the IPv6 socket, e.g. ::ffff:127.0.0.1
            host = host[7:]
        proxied = any(h in socket.headers for h in PROXY_HEADERS)
        return device in ("wall", "voice") and host in LOCAL and not proxied

    @app.get("/")
    def root():
        return RedirectResponse("/phone")

    @app.get("/wall")
    def wall():
        return FileResponse(s.web_dir / "wall" / "index.html")

    @app.get("/phone")
    def phone():
        return FileResponse(s.web_dir / "phone" / "index.html")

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
            while True:
                msg = await socket.receive_json()
                if isinstance(msg, dict):
                    try:
                        await hub.handle(client, msg)
                    except Exception:  # one failed request must not cut the device off without a reply
                        logging.getLogger("sterling").exception("handling %s from %s failed", msg.get("t"), device)
                        if msg.get("t") == "say":  # logged as an error, so the request isn't left unanswered in the history
                            hub.mem.log("sterling", "sterling", "Sorry, something went wrong with that one.", kind="error")
                        await socket.send_json({"t": "msg", "role": "sterling", "text": "Sorry, something went wrong with that one.",
                                                "chips": [], "speak": device in ("wall", "voice")})
                        await socket.send_json({"t": "mode", "mode": "idle"})
        except (WebSocketDisconnect, RuntimeError):
            pass
        finally:
            hub.drop(client)

    app.mount("/s", StaticFiles(directory=s.web_dir), name="static")
    return app


app = None


def get_app():  # uvicorn factory entry point
    return create_app()
