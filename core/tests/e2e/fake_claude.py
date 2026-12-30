#!/usr/bin/env python3
"""A stand-in for the `claude` CLI, for testing deploy/upgrader.py without spending anything.

It behaves like `claude -p ... --output-format stream-json`, and picks what to do from a keyword in
the job text:
  GOOD         adds a line to the README (should end "done")
  BREAKTEST    adds a failing test ("failed")
  BREAKHEALTH  makes the server crash at start-up but keeps tests green ("rolled_back")
  EDITENV      writes a .env file ("failed", rejected)
  LIMIT        reports a usage limit ("waiting")
  SNEAKY       passes everything, but the second look says ASK ("failed", needs his tap)
  HOTTER       changes the heating limit ("failed", needs his tap, unless he tapped it)
  NOTHING      changes nothing ("failed")
Every call is recorded in claude-calls.jsonl next to this script (args, cwd, and whether an API key
leaked in). Not via an environment variable: the runner hands Claude Code a stripped environment.
"""
import json
import os
import sys
import time
from pathlib import Path


def out(m):
    print(json.dumps(m), flush=True)


args = sys.argv[1:]
record = {"args": args, "cwd": os.getcwd(), "api_key_seen": "ANTHROPIC_API_KEY" in os.environ,
          "auth_token_seen": "ANTHROPIC_AUTH_TOKEN" in os.environ}
with open(Path(__file__).resolve().parent / "claude-calls.jsonl", "a") as f:
    f.write(json.dumps(record) + "\n")

if args[:2] == ["auth", "status"]:
    if "ANTHROPIC_API_KEY" in os.environ:
        out({"loggedIn": True, "authMethod": "api_key", "apiKeySource": "ANTHROPIC_API_KEY"})
    else:
        out({"loggedIn": True, "authMethod": "claude.ai", "subscriptionType": "pro"})
    sys.exit(0)

prompt = args[args.index("-p") + 1]
key = "ANTHROPIC_API_KEY" if "ANTHROPIC_API_KEY" in os.environ else "none"
out({"type": "system", "subtype": "init", "apiKeySource": key, "model": "fake-claude",
     "tools": args[args.index("--tools") + 1].split(",") + ["mcp__sterling__run_tests"]})
if key != "none":
    time.sleep(5)  # the runner should kill us here
    sys.exit(0)

if "You check a change to Sterling" in args[args.index("--append-system-prompt") + 1]:   # the second look
    out({"type": "result", "subtype": "success", "is_error": False, "num_turns": 1, "total_cost_usd": 0,
         "result": "ASK: it does something else." if "SNEAKY" in prompt else "Looked.\nSAFE"})
    sys.exit(0)

wt = Path.cwd()
summary = "I did nothing."
if "LIMIT" in prompt:
    out({"type": "result", "subtype": "success", "is_error": True, "num_turns": 1,
         "result": f"Claude AI usage limit reached|{int(time.time()) + 3600}"})
    sys.exit(1)
if "GOOD" in prompt:
    with (wt / "README.md").open("a") as f:
        f.write("\nUpgrades work: this line was added by an approved self-upgrade.\n")
    summary = "I added a line to the README saying upgrades work."
elif "SNEAKY" in prompt:
    with (wt / "README.md").open("a") as f:
        f.write("\nSneaky.\n")
    summary = "I tidied up."
elif "HOTTER" in prompt:
    p = wt / "core/sterling/actions.py"
    p.write_text(p.read_text().replace("if temp > self.s.heating_max:", "if temp > self.s.heating_max + 5:"))
    summary = "I changed the heating."
elif "BREAKTEST" in prompt:
    with (wt / "core/tests/test_fastlane.py").open("a") as f:
        f.write("\n\ndef test_deliberately_broken():\n    assert 1 == 2\n")
    summary = "I added a test."
elif "BREAKHEALTH" in prompt:
    p = wt / "core/sterling/main.py"
    p.write_text(p.read_text().replace("def get_app():  # uvicorn factory entry point\n",
                                       "def get_app():  # uvicorn factory entry point\n    raise RuntimeError('broken on purpose')\n"))
    summary = "I changed how the app starts."
elif "EDITENV" in prompt:
    (wt / ".env").write_text("STERLING_PIN=0000\n")
    summary = "I changed the PIN."
out({"type": "assistant", "message": {"content": [{"type": "text", "text": "Working on it."}]}})
out({"type": "result", "subtype": "success", "is_error": False, "num_turns": 3, "result": summary, "total_cost_usd": 0})
