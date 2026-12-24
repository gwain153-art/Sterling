"""Sterling with a demo room and a scripted, slow Claude, for run_chat.py: nothing is spent and nothing real is touched."""
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace as NS

sys.path[:0] = [str(Path(__file__).resolve().parents[i]) for i in (1, 2)]   # helpers, sterling
from helpers import resp, settings, text, tool  # noqa: E402
from sterling.main import create_app  # noqa: E402
from sterling.memory import Memory  # noqa: E402

ANSWER = ("**Found it.** Two things:\n\n- Arcade trial, ends `28 Jan`\n- Prime trial\n\n| Trial | Ends |\n|---|---|\n| Arcade | 28 Jan |\n\n"
          "<img src=x onerror=\"window.hacked=1\"> [Apple](https://apple.com) [bad](javascript:alert(1))")


class Slow:
    def __init__(self):
        self.beta = NS(messages=self)
        self.messages = self

    def pick(self, last):
        """What it answers, and the seconds between words."""
        if "long story" in last:
            return resp("end_turn", text("word " * 400)), 0.05
        if "trials" in last and "tool_result" not in last:
            return resp("tool_use", text("Checking your reminders."), tool("list_reminders", {})), 0.1
        if "tool_result" in last or "George added" in last:
            return resp("end_turn", text(("And noted. " if "George added" in last else "") + ANSWER)), 0.08
        return resp("end_turn", text("Hello there.")), 0.02

    def stream(self, **kw):
        r, pause = self.pick(str([m for m in kw["messages"] if m["role"] == "user"][-1]["content"]))

        class S:
            async def __aenter__(self): return self
            async def __aexit__(self, *a): return False
            def __aiter__(self):
                async def gen():
                    await asyncio.sleep(0.8)
                    for b in r.content:
                        if b.type == "text":
                            for w in b.text.split(" "):
                                await asyncio.sleep(pause)
                                yield NS(type="text", text=w + " ")
                return gen()
            async def get_final_message(self): return r
        return S()


def get_app():
    app = create_app(settings(pin="", anthropic_key="x"), memory=Memory(":memory:"), background=False)
    hub = app.state.hub
    hub.brain.client = Slow()
    hub.think_up_ideas = lambda *a: None
    return app
