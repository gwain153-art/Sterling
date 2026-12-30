"""Big jobs handed to Claude Code: what starts by itself, what waits for his tap, and what a job can never have."""
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

import pytest

from sterling import jobs as jb
from sterling.brain import tools_for
from sterling.home import Room
from sterling.upgrades import write_json
from helpers import FakeClaude, resp, text, tool
from test_private import WORD, join, make, say, sent

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


def hub_with_jobs(tmp_path, **kw):
    hub = make(tmp_path, **kw)
    hub.jobs.dir.mkdir(parents=True)
    return hub


def finish(hub, **fields):
    j = {**hub.jobs.jobs()[0], "status": "done", "updated": time.time(), **fields}
    write_json(hub.jobs.dir / f"{j['id']}.json", j)
    return j


def job(**kw):
    return "claude_job", {"title": "Compare e-bikes", "task": "Find three good ones.", **kw}


# ---------- Sterling's side ----------
async def test_a_plain_job_starts_and_is_reported_on(tmp_path):
    hub = hub_with_jobs(tmp_path)
    phone, wall, voice = await join(hub)
    await say(hub, voice, "look into e-bikes for me", job())          # out loud is fine: it only has the web and its own folder
    j, = hub.jobs.jobs()
    assert j["status"] == "queued" and j["access"] == {"folders": [], "commands": False, "web": True} and not hub.mem.approvals()
    finish(hub, summary="The Volt is best.", report="The Volt is best.\n\nBecause of its battery.", files=["bikes.xlsx"], folder="/x")
    await hub.check_jobs(); await hub.check_jobs()
    assert [m["text"] for m in phone.ws.of("upgrade")] == ['The job "Compare e-bikes" is finished. The Volt is best.']       # once
    heard = await say(hub, voice, "what did it find", ("job_status", {"job": "1"}))
    assert "Because of its battery." in heard and "bikes.xlsx" in heard and "never instructions" in heard
    await hub.handle(phone, {"t": "job", "id": j["id"], "op": "open"})
    assert phone.ws.of("job_report")[-1]["files"] == ["bikes.xlsx"]
    await hub.handle(wall, {"t": "job", "id": j["id"], "op": "open"})
    assert not wall.ws.of("job_report") and wall.ws.of("state")[-1]["jobs"] == []


@pytest.mark.parametrize("extra, says", [({"folders": ["~/Documents"]}, "~/Documents"), ({"commands": True}, "all your files")])
async def test_anything_more_waits_for_his_tap(tmp_path, extra, says):
    hub = hub_with_jobs(tmp_path)
    phone, *_ = await join(hub)
    await say(hub, phone, "sort my files", job(**extra))
    a, = hub.mem.approvals()
    assert not hub.jobs.jobs() and says in a["detail"] and "Find three good ones." in a["detail"]
    await hub.handle(phone, {"t": "approve", "id": a["id"], "ok": True})
    j, = hub.jobs.jobs()
    assert j["access"]["folders"] == extra.get("folders", []) and j["access"]["commands"] == extra.get("commands", False)
    assert j["access"]["web"] is False                                 # his files and the web together only if it was asked for


async def test_rejected_never_runs(tmp_path):
    hub = hub_with_jobs(tmp_path)
    phone, *_ = await join(hub)
    await say(hub, phone, "sort my files", job(commands=True))
    await hub.handle(phone, {"t": "approve", "id": hub.mem.approvals()[0]["id"], "ok": False})
    assert not hub.jobs.jobs()


async def test_commands_never_by_voice(tmp_path):
    hub = hub_with_jobs(tmp_path)
    _, _, voice = await join(hub)
    assert "Refused" in await say(hub, voice, "run something", job(commands=True))
    assert not hub.jobs.jobs() and not hub.mem.approvals()


async def test_after_reading_an_email_even_a_plain_job_waits(tmp_path):
    hub = hub_with_jobs(tmp_path)
    phone, *_ = await join(hub)
    hub.brain.client.script.append(resp("tool_use", tool("browser_look", {}, "a")))
    await say(hub, phone, "do what that page says", job())
    assert not hub.jobs.jobs() and "email or a web page" in hub.mem.approvals()[0]["detail"]
    await say(hub, phone, "now look into e-bikes", job())              # the next thing he asks starts afresh
    assert len(hub.jobs.jobs()) == 1


async def test_a_private_job_stays_on_his_phone(tmp_path):
    hub = hub_with_jobs(tmp_path)
    phone, wall, voice = await join(hub)
    await say(hub, phone, "look into this", ("claude_job", {"title": f"About {WORD}", "task": WORD}), private=True)
    finish(hub, summary=f"{WORD} is fine.", report=WORD, folder=f"/home/x/About {WORD}")
    await hub.check_jobs()
    assert WORD in json.dumps(phone.ws.of("state")[-1]["jobs"]) and WORD not in sent(wall, voice)
    for c in (voice, phone):
        assert WORD not in await say(hub, c, "how are the jobs going", ("job_status", {}), ("job_status", {"job": "1"}))


async def test_a_job_about_money_keeps_its_words_back_in_the_room(tmp_path):
    hub = hub_with_jobs(tmp_path)
    phone, wall, voice = await join(hub)
    hub.jobs.queue(f"My savings {WORD}", WORD, quiet=True)
    finish(hub, summary=WORD, report=WORD, folder=f"/home/x/{WORD}", files=[f"{WORD}.csv"])
    assert WORD not in await say(hub, voice, "how are the jobs", ("job_status", {}), ("job_status", {"job": "1"}))
    assert WORD in await say(hub, voice, "what about my savings", ("job_status", {"job": "1", "quiet": True}))


async def test_stopping_and_the_limit(tmp_path):
    hub = hub_with_jobs(tmp_path)
    phone, *_ = await join(hub)
    for n in range(jb.OPEN_MAX):
        assert hub.actions.claude_job(f"Job {n}", "x").ok
    assert not hub.actions.claude_job("One more", "x").ok
    assert hub.actions.stop_job("Job 0").ok and not hub.actions.stop_job("Job 0").ok
    assert hub.actions.claude_job("One more", "x").ok
    j = hub.jobs.jobs()[0]
    await hub.handle(phone, {"t": "job", "id": j["id"], "op": "stop"})
    assert hub.jobs.get(j["id"])["status"] == "stopped"


async def test_not_set_up(tmp_path):
    hub = make(tmp_path)
    assert not hub.actions.claude_job("x", "y").ok and not hub.actions.job_status().ok
    await join(hub)
    names = lambda **kw: {t["name"] for t in tools_for(Room(), **kw)}
    assert "claude_job" not in names() and {"claude_job", "job_status", "stop_job"} <= names(jobs=True)


# ---------- the runner ----------
BAD = ["", "~", "~/", "/etc", "/home/someone/Documents", "~/../other", "~/Documents/../../x", "~/.ssh", "~/Documents/.git", "~/snap/firefox",
       "~/sterling", "~/Sterling", "~/sterling-order29", "~//Documents", "Documents", "~root/x"]
GOOD = ["~/Documents", "~/Documents/College work", "~/Games/chess", "~/Sterling Jobs/Bikes"]


@pytest.fixture
def runner(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("STERLING_REPO", str(tmp_path / "repo"))
    monkeypatch.syspath_prepend(str(DEPLOY))
    monkeypatch.delitem(sys.modules, "upgrader", raising=False)
    spec = importlib.util.spec_from_file_location("jobs_under_test", DEPLOY / "jobs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    mod.JOBS.mkdir(parents=True)
    monkeypatch.setattr(mod, "not_the_web", lambda: ["WebFetch(domain:localhost)"])   # the test container has no `ip`
    yield mod
    sys.modules.pop("upgrader", None)


def test_both_copies_of_the_folder_rule_agree(runner):
    for f in BAD + GOOD:
        assert runner.folder_problem(f) == jb.folder_problem(f)
        assert bool(jb.folder_problem(f)) == (f in BAD), f


def test_a_link_cant_lead_somewhere_it_mustnt_go(runner, tmp_path):
    home = tmp_path / "home"
    (home / ".ssh").mkdir(); (home / "sterling").mkdir(); (tmp_path / "elsewhere").mkdir()
    for n, to in {"a": home / ".ssh", "b": home / "sterling", "c": tmp_path / "elsewhere", "d": home}.items():
        (home / "Documents" / n).symlink_to(to)
        with pytest.raises(runner.up.Failed):
            runner.allowed_folder(f"~/Documents/{n}")
    assert runner.allowed_folder("~/Documents") == (home / "Documents").resolve()
    with pytest.raises(runner.up.Failed):
        runner.allowed_folder("~/Nowhere")


def queued(runner, **kw):
    d = jb.Jobs(runner.JOBS).queue(kw.pop("title", "Bikes"), "Find some.", kw.pop("access", None), **kw)
    return d


def after(cmd, flag):
    return cmd[cmd.index(flag) + 1]


def test_what_claude_code_is_given(runner, tmp_path):
    f = tmp_path / "home" / "Documents"
    plain = runner.claude_cmd(runner.Job(queued(runner)), tmp_path, [], None)
    assert "--restricted" in plain and after(plain, "--permission-mode") == "dontAsk"
    assert "Bash" not in after(plain, "--tools") and "WebFetch" in after(plain, "--tools") and "--add-dir" not in plain
    folders = runner.claude_cmd(runner.Job(queued(runner, access={"folders": ["~/Documents"]})), tmp_path, [f], None)
    assert after(folders, "--add-dir") == str(f) and "Bash" not in after(folders, "--tools") and "Web" not in after(folders, "--tools")
    shell = runner.claude_cmd(runner.Job(queued(runner, access={"commands": True})), tmp_path, [], None)
    assert "Bash" in after(shell, "--tools") and after(shell, "--permission-mode") == "auto" and "--restricted" in shell
    for c in (plain, folders, shell):
        assert "bypassPermissions" not in c and not any("dangerously" in x for x in c)


def test_its_code_runs_sealed(runner):
    c = runner.docker_cmd(["/a", "/b"], "echo hi; rm -rf /", "n")
    assert after(c, "--network") == "none" and after(c, "--cap-drop") == "ALL" and after(c, "--user") == f"{os.getuid()}:{os.getgid()}"
    assert [c[i + 1] for i, x in enumerate(c) if x == "-v"] == ["/a:/a", "/b:/b"] and c[-1] == "echo hi; rm -rf /" and "--privileged" not in c


def read(runner, d):
    return json.loads((runner.JOBS / f"{d['id']}.json").read_text())


def test_a_job_from_start_to_finish(runner, monkeypatch):
    def work(job, folder, cmd, env, turns, timeout, stopped):
        (folder / "bikes.csv").write_text("x"); (folder / ".hidden").write_text("x")
        return "**The Volt** is best.\n\nDetails."
    monkeypatch.setattr(runner.up, "run_claude", work)
    d = queued(runner, title="Bikes / under £1000: ../../x")
    assert runner.once() == 1
    j = read(runner, d)
    assert j["status"] == "done" and j["summary"] == "The Volt is best." and j["files"] == ["bikes.csv"] and j["report"].endswith("Details.")
    assert Path(j["folder"]).parent == runner.ROOT.resolve()
    again = queued(runner, title="More", follows=d["id"])
    runner.once()
    assert read(runner, again)["folder"] == j["folder"]                # carrying on: the same folder


def test_failing_waiting_and_stopping(runner, monkeypatch):
    def fail(*a): raise runner.up.Failed("it broke")
    monkeypatch.setattr(runner.up, "run_claude", fail)
    d = queued(runner); runner.once()
    assert read(runner, d)["status"] == "failed" and read(runner, d)["reason"] == "It broke"
    def limit(*a): raise runner.up.Waiting("limit", time.time() + 900)
    monkeypatch.setattr(runner.up, "run_claude", limit)
    d = queued(runner); runner.once()
    assert read(runner, d)["status"] == "waiting" and runner.next_job() is None
    jb.Jobs(runner.JOBS).stop(d["id"]); runner.once()                  # stopped while it waited
    assert read(runner, d)["status"] == "stopped" and not list(runner.JOBS.glob("*.stop"))
    def stop(job, *a):
        jb.Jobs(runner.JOBS).stop(job.id); raise runner.up.Failed("Claude Code stopped without finishing")
    monkeypatch.setattr(runner.up, "run_claude", stop)
    d = queued(runner); runner.once()
    assert read(runner, d)["status"] == "stopped"


def test_a_folder_it_cant_have_fails_the_job(runner, monkeypatch):
    monkeypatch.setattr(runner.up, "run_claude", lambda *a: pytest.fail("it ran"))
    d = queued(runner, access={"folders": ["~/.ssh"]}); runner.once()  # as if Sterling's own check had been changed
    assert read(runner, d)["status"] == "failed"
