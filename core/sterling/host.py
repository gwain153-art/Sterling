"""Asks the host helper (deploy/host-helper.py) to do the few things Sterling can't do from inside Docker:
see and restart its own services, change its settings, open its browser window, and open the apps in the mini PC's menu. The helper decides what's allowed."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

SERVICES = ("sterling", "voice", "soundbar", "both-speakers", "music-assistant", "homeassistant", "upgrader")
SETTINGS = ("STERLING_EFFORT", "NIGHT_START", "NIGHT_END", "ALERT_MIN_TEMP", "PROACTIVE", "PROACTIVE_PER_HOUR", "IDEAS_AUTO",
            "WEB_SEARCH", "VOICE_OUT", "VOICE_NAME", "VOICE_SPEED", "HEATING_MAX", "MONTHLY_TOKEN_CAP")
NEEDS_APPROVAL = ("HEATING_MAX", "MONTHLY_TOKEN_CAP")   # safety limits: only George can loosen them, with a tap


class Host:
    def __init__(self, socket: Path | None):
        self.socket = socket

    @property
    def available(self) -> bool:
        return self.socket is not None and self.socket.exists()

    async def ask(self, op: str, **args) -> dict:
        """One request. Always returns {"ok": bool, ...}; on failure "error" says why, plainly."""
        if not self.available:
            return {"ok": False, "error": "the helper on the mini PC isn't running"}
        writer = None
        try:
            async with asyncio.timeout(200):
                reader, writer = await asyncio.open_unix_connection(str(self.socket), limit=1 << 20)
                writer.write(json.dumps({"op": op, **args}).encode() + b"\n")
                await writer.drain()
                out = json.loads(await reader.readline())
            return out if isinstance(out, dict) else {"ok": False, "error": "the helper gave an odd answer"}
        except (OSError, ValueError, TimeoutError):
            return {"ok": False, "error": "the helper on the mini PC isn't answering"}
        finally:
            if writer is not None:
                writer.close()
