"""Sterling core: serves the wall and phone apps and the WebSocket they share."""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import logging
import os
from pathlib import Path
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

from .config import load_settings
from .home import FakeHome, HomeAssistant
from .hub import Client, Hub
from .memory import Memory

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # one line per HA request every 10 s is just noise
LOCAL = {"127.0.0.1", "::1", "localhost"}
PROXY_HEADERS = ("x-forwarded-for", "forwarded", "cf-connecting-ip", "x-real-ip", "tailscale-user-login")


def page(title: str, text: str) -> str:
    """A plain page in the wall's colours, for the Gmail sign-in steps."""
    return (f"<!DOCTYPE html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>{html.escape(title)}</title>"
            "<body style='background:#000;color:#EAF8FD;font:18px system-ui;display:grid;place-items:center;min-height:90vh'>"
            f"<div style='max-width:560px;border:1px solid rgba(111,227,255,.4);padding:28px 32px'><h1 style='color:#6FE3FF;"
            f"font:500 18px monospace;letter-spacing:.2em;text-transform:uppercase'>{html.escape(title)}</h1><p>{text}</p></div>")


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
