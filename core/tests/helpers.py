import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import httpx

from sterling.config import load_settings


def settings(**kw):
    s = load_settings()
    base = dict(ha_url="", ha_token="", anthropic_key="", pin="", area="", light_entity="", heating_entity="",
                media_entity="", calendar_entity="", notify_service="", presence_entity="", weather_entity="", proactive=False, recall=False, ma_token="",
                web_dir=Path(__file__).resolve().parents[2] / "web")
    base.update(kw)
    return dataclasses.replace(s, **base)


class Block(SimpleNamespace):
    def model_dump(self, **kw): return {k: v for k, v in self.__dict__.items()}


def usage(i=100, o=20, cr=0, cw=0, searches=0):
    return SimpleNamespace(input_tokens=i, output_tokens=o, cache_read_input_tokens=cr, cache_creation_input_tokens=cw,
                           server_tool_use=SimpleNamespace(web_search_requests=searches))


def resp(stop, *blocks, **u):
    return SimpleNamespace(stop_reason=stop, content=list(blocks), usage=usage(**u))


def text(t): return Block(type="text", text=t)


def tool(name, input, id="t1"): return Block(type="tool_use", id=id, name=name, input=input)


class _Stream:
    def __init__(self, r): self.r = r
    async def __aenter__(self): return self
    async def __aexit__(self, *a): return False
    def __aiter__(self):
        async def gen():
            for b in self.r.content:
                if b.type == "text":
                    for word in b.text.split(" "):
                        yield SimpleNamespace(type="text", text=word + " ")
        return gen()
    async def get_final_message(self): return self.r


class FakeClaude:
    """Pretend Anthropic client. `script` is the list of responses, in order. Every call's kwargs are kept.
    A script item may be an Exception (raised) or a callable taking the kwargs (for checks)."""
    def __init__(self, script): self.script, self.calls = list(script), []
    @property
    def messages(self): return self
    @property
    def beta(self): return self
    def _next(self, kw):
        self.calls.append(kw)
        if not self.script:
            raise AssertionError("FakeClaude ran out of scripted replies")
        r = self.script.pop(0)
        if isinstance(r, Exception):
            raise r
        return r(kw) if callable(r) else r
    async def create(self, **kw): return self._next(kw)
    def stream(self, **kw):
        return _Stream(self._next(kw))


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
            if "integration_entities(" in tpl:  # no Music Assistant unless a test says so
                return httpx.Response(200, text="[]")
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
