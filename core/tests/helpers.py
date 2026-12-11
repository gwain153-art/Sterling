import dataclasses
import json
from pathlib import Path

import httpx

from sterling.config import load_settings


def settings(**kw):
    s = load_settings()
    base = dict(ha_url="", ha_token="", anthropic_key="", pin="", area="", light_entity="", heating_entity="",
                media_entity="", calendar_entity="", notify_service="",
                web_dir=Path(__file__).resolve().parents[2] / "web")
    base.update(kw)
    return dataclasses.replace(s, **base)


class FakeWS:
    def __init__(self): self.sent = []
    async def send_json(self, m): self.sent.append(m)
    def of(self, t): return [m for m in self.sent if m.get("t") == t]


def fake_ha_handler(states: dict, areas: dict, calls: list):
    """A pretend Home Assistant REST API. `states` and `areas` are read live, so tests can change them."""
    def handler(req: httpx.Request):
        p = req.url.path
        if p == "/api/":
            return httpx.Response(200, json={"message": "API running."})
        if p == "/api/template":
            tpl = json.loads(req.content)["template"]
            area = json.loads(tpl.split("area_entities(", 1)[1].split(")", 1)[0])
            return httpx.Response(200, text=json.dumps(areas.get(area, [])))
        if p == "/api/states":
            return httpx.Response(200, json=[{"entity_id": k, **v} for k, v in states.items()])
        if p.startswith("/api/calendars/"):
            return httpx.Response(200, json=[{"summary": "Work", "start": {"dateTime": "2026-12-11T07:30:00+00:00"}}])
        if p.startswith("/api/services/"):
            calls.append((p, json.loads(req.content)))
            return httpx.Response(200, json=[])
        return httpx.Response(404)
    return handler
