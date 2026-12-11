"""Claude lane: anything the fast lane doesn't recognise goes to Claude, with tools for the room."""
from __future__ import annotations

import datetime as dt
import logging

from .actions import Actions, Result
from .fastlane import parse_when

log = logging.getLogger("sterling.brain")

PERSONA = """You are Sterling, George's home assistant, running on a small PC in his bedroom.
Personality: composed, dry British wit, loyal, brief. You are not Jarvis and never call yourself an AI model.
Your replies are often spoken aloud and shown on a wall screen, so:
- Keep it to one or two short sentences unless he asks for detail.
- Plain text only. No emojis, no markdown, no lists.
- Use the tools to act on the room; never pretend you did something you didn't.
- You cannot yet read email, browse the web or change your own code. Say so plainly if asked.
- If unsure, say you don't know."""

def tools_for(s) -> list[dict]:
    """Claude's tools, described with this room's device names from settings."""
    return [
    {"name": "set_lights", "description": f"Turn the {s.light_name} on or off, optionally at a brightness percent.",
     "input_schema": {"type": "object", "properties": {"on": {"type": "boolean"}, "brightness": {"type": "integer", "minimum": 1, "maximum": 100}}, "required": ["on"]}},
    {"name": "set_heating", "description": f"Set the {s.heating_name} target temperature in Celsius.",
     "input_schema": {"type": "object", "properties": {"temperature": {"type": "number"}}, "required": ["temperature"]}},
    {"name": "music", "description": f"Control music on the {s.media_name}.",
     "input_schema": {"type": "object", "properties": {"action": {"type": "string", "enum": ["play", "pause", "next", "previous"]}}, "required": ["action"]}},
    {"name": "add_reminder", "description": "Save a reminder. 'when' is optional plain English like 'in 20 minutes', 'at 6pm', 'tomorrow at 9'.",
     "input_schema": {"type": "object", "properties": {"text": {"type": "string"}, "when": {"type": "string"}}, "required": ["text"]}},
]


class Brain:
    def __init__(self, actions: Actions, memory, settings, client=None):
        self.a, self.mem, self.s = actions, memory, settings
        self.client = client
        if self.client is None and settings.anthropic_key:
            import anthropic
            self.client = anthropic.AsyncAnthropic(api_key=settings.anthropic_key)

    @property
    def available(self) -> bool:
        return self.client is not None

    def _history(self) -> list[dict]:
        msgs: list[dict] = []
        for m in self.mem.recent(14):
            role = "user" if m["role"] == "user" else "assistant"
            if msgs and msgs[-1]["role"] == role:
                msgs[-1]["content"] += "\n" + m["text"]
            else:
                msgs.append({"role": role, "content": m["text"]})
        while msgs and msgs[0]["role"] != "user":
            msgs.pop(0)
        return msgs

    async def _tool(self, name: str, args: dict) -> Result:
        if name == "set_lights":
            return await self.a.lights(bool(args.get("on")), args.get("brightness"))
        if name == "set_heating":
            return await self.a.heating(temp=float(args["temperature"]))
        if name == "music":
            return await self.a.music(args["action"])
        if name == "add_reminder":
            text, due = args.get("text", ""), None
            if args.get("when"):
                _, due = parse_when(args["when"], dt.datetime.now().astimezone())
            return await self.a.remind(text, due)
        return Result(f"Unknown tool {name}")

    async def respond(self, text: str) -> Result:
        """`text` has already been logged to memory as the latest user message."""
        if not self.available:
            return Result("I'm in demo mode, so there's no Claude key yet. Fixed commands like lights, music and reminders still work.", ["Claude"])
        if self.mem.tokens_this_month() >= self.s.monthly_token_cap:
            return Result("I've hit this month's API limit, so only fixed commands work until the 1st.", ["Claude"])

        now = dt.datetime.now().astimezone()
        system = f"{PERSONA}\n\nNow: {now:%A %d %B %Y, %H:%M}.\nRoom right now:\n{self.a.snapshot()}"
        messages = self._history() or [{"role": "user", "content": text}]
        route: list[str] = ["Claude"]
        changed = False
        try:
            for _ in range(4):
                resp = await self.client.messages.create(model=self.s.model, max_tokens=400, system=system,
                                                         messages=messages, tools=tools_for(self.s))
                self.mem.add_tokens(resp.usage.input_tokens + resp.usage.output_tokens)
                if resp.stop_reason != "tool_use":
                    reply = " ".join(b.text for b in resp.content if b.type == "text").strip()
                    return Result(reply or "Done.", route, changed)
                messages.append({"role": "assistant", "content": [b.model_dump(exclude_none=True) for b in resp.content]})
                results = []
                for b in resp.content:
                    if b.type == "tool_use":
                        r = await self._tool(b.name, b.input)
                        route += [x for x in r.route if x not in route]
                        changed = changed or r.changed
                        results.append({"type": "tool_result", "tool_use_id": b.id, "content": r.reply})
                messages.append({"role": "user", "content": results})
            return Result("That took more steps than I'm allowed. Try asking more simply.", route, changed)
        except Exception as e:  # network, auth, rate limits
            log.warning("Claude call failed: %s", e)
            return Result("I couldn't reach Claude just now.", route, changed)
