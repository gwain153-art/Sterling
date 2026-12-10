import dataclasses
from pathlib import Path
from sterling.config import load_settings

def settings(**kw):
    s = load_settings()
    base = dict(ha_url="", ha_token="", anthropic_key="", pin="", web_dir=Path(__file__).resolve().parents[2] / "web")
    base.update(kw)
    return dataclasses.replace(s, **base)

class FakeWS:
    def __init__(self): self.sent = []
    async def send_json(self, m): self.sent.append(m)
    def of(self, t): return [m for m in self.sent if m.get("t") == t]
