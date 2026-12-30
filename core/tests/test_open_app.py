"""Opening apps on the mini PC: which one he means, and that the helper opens what's in the app menu and nothing else."""
import json

import pytest

from helpers import settings
from sterling import apps
from sterling.brain import tools_for
from sterling.home import FakeHome
from sterling.memory import Memory
from test_system import FakeHost, helper, hub  # noqa: F401 (helper is a fixture)

APPS = [{"id": "org.vinegarhq.Sober", "name": "Sober", "words": ["roblox", "vinegar", "game", "gaming"]},
        {"id": "google-chrome", "name": "Google Chrome", "words": ["Web Browser"]},
        {"id": "firefox", "name": "Firefox", "words": ["Internet", "Browser", "Web"]},
        {"id": "chess", "name": "Chess with Claude", "words": ["chess", "board"]},
        {"id": "arena", "name": "Creature Arena", "words": ["game"]},
        {"id": "teach", "name": "Teach Claude", "words": ["record"]}]


@pytest.mark.parametrize("said, app", [("Roblox", "org.vinegarhq.Sober"), ("sober", "org.vinegarhq.Sober"), ("chrome", "google-chrome"), ("the Chess app", "chess"),
                                       ("creature arina", "arena"), ("fire fox", "firefox"), ("my board game", "chess"), ("racer", "arena")])
def test_the_app_he_means(said, app):
    assert apps.match(said, APPS, {"racer": "arena"})[0]["id"] == app


@pytest.mark.parametrize("said, could", [("claude", {"chess", "teach"}), ("game", set()), ("gaming thing", None), ("roadblocks", {"org.vinegarhq.Sober"}), ("minecraft", None), ("", set())])
def test_unsure_opens_nothing(said, could):
    app, near = apps.match(said, APPS, {"gone": "uninstalled"})
    assert app is None and (could is None or not could or could <= {a["id"] for a in near})


def test_a_name_for_an_app_thats_gone_opens_nothing():
    assert apps.match("gone", APPS, {"gone": "uninstalled"})[0] is None


async def test_sterling_opens_names_and_lists(tmp_path):
    h = hub(tmp_path)
    h.actions.host = fake = FakeHost(apps={"ok": True, "apps": APPS}, open_app={"ok": True, "text": "Sober is running on the mini PC."})
    r = await h.brain._tool("open_app", {"name": "roblox"})
    assert r.ok and r.reply == "Sober is running on the mini PC." and fake.asked[-1] == ("open_app", {"id": "org.vinegarhq.Sober"})
    r = await h.brain._tool("open_app", {"name": "minecraft"})
    assert not r.ok and "Nothing was opened" in r.reply and fake.asked[-1][0] == "apps"
    r = await h.brain._tool("open_app", {"name": "Creature Arena", "also_called": "the monster game"})
    assert r.ok and "Nothing was opened" in r.reply and fake.asked[-1][0] == "apps"
    await h.brain._tool("open_app", {"name": "monster game"})
    assert fake.asked[-1] == ("open_app", {"id": "arena"})
    r = await h.brain._tool("open_app", {})
    assert "Google Chrome" in r.reply and "monster = Creature Arena" in r.reply
    fake.answers["open_app"] = {"ok": False, "error": "Sober didn't start"}
    assert not (await h.brain._tool("open_app", {"name": "roblox"})).ok


def test_only_offered_with_the_helper_and_spoken_too():
    room = FakeHome(settings()).room
    names = lambda **k: {t["name"] for t in tools_for(room, system=True, **k)}
    assert "open_app" not in names() and "open_app" in names(host=True) and "open_app" in names(host=True, upgrades=False)


# ---------- the helper ----------
@pytest.fixture
def menu(helper, tmp_path, monkeypatch):
    mine, theirs = tmp_path / "mine" / "applications", tmp_path / "theirs" / "applications"
    mine.mkdir(parents=True), theirs.mkdir(parents=True)
    put = lambda d, i, *lines: (d / f"{i}.desktop").write_text("[Desktop Entry]\nType=Application\n" + "\n".join(lines) + "\n[Desktop Action new]\nName=Wrong\nExec=wrong\n")
    put(mine, "game", "Name=My Game", "Exec=/usr/bin/python3 /games/play.py", "Keywords=fun;play;")
    put(mine, "gone", "Name=Hidden By Him", "Exec=x", "Hidden=true")
    put(theirs, "gone", "Name=Hidden By Him", "Exec=x")
    put(theirs, "game", "Name=Someone Else's", "Exec=y")
    put(theirs, "inner", "Name=Inner", "Exec=x", "NoDisplay=true")
    put(theirs, "vim", "Name=Vim", "Exec=vim", "Terminal=true")
    put(theirs, "kde", "Name=KDE only", "Exec=x", "OnlyShowIn=KDE;")
    put(theirs, "gnome", "Name=Files", "Exec=files %U", "OnlyShowIn=GNOME;Unity;")
    env = {"HOME": str(tmp_path), "XDG_DATA_HOME": str(mine.parent), "XDG_DATA_DIRS": str(theirs.parent), "XDG_CURRENT_DESKTOP": "ubuntu:GNOME"}
    monkeypatch.setattr(helper, "session_env", lambda: env)
    monkeypatch.setattr(helper, "app_dirs", lambda e: [mine, theirs])
    monkeypatch.setattr(helper, "screen_locked", lambda: False)
    monkeypatch.setattr(helper.time, "sleep", lambda s: None)
    helper.ran, helper.code, helper.alive = [], 0, "active"
    real = helper.subprocess.CompletedProcess
    monkeypatch.setattr(helper.subprocess, "run", lambda cmd, **k: (helper.ran.append(cmd), real(cmd, helper.code, helper.alive, ""))[1])
    monkeypatch.setattr(helper, "app_running", lambda app: False)
    return helper


def test_helper_lists_only_whats_in_the_menu(menu):
    r = menu.handle({"op": "apps"})
    assert r["apps"] == [{"id": "game", "name": "My Game", "words": ["fun", "play"]}, {"id": "gnome", "name": "Files", "words": []}]


def test_helper_opens_one_by_its_own_launcher(menu, tmp_path):
    r = menu.handle({"op": "open_app", "id": "game", "args": ["--evil"], "path": "/tmp/x"})
    assert r == {"ok": True, "text": "My Game is running on the mini PC."}
    assert menu.ran[0][-3:] == ["gio", "launch", str(tmp_path / "mine/applications/game.desktop")] and "--evil" not in json.dumps(menu.ran)


@pytest.mark.parametrize("app", ["gone", "inner", "vim", "kde", "../mine/applications/game", "/usr/bin/bash", "game; ls", "", None, ["game"], "My Game"])
def test_helper_opens_nothing_else(menu, app):
    r = menu.handle({"op": "open_app", "id": app})
    assert not r["ok"] and menu.ran == []


def test_helper_says_only_what_it_saw(menu, monkeypatch):
    menu.alive = "inactive"
    assert "can't see it running" in menu.handle({"op": "open_app", "id": "game"})["text"]
    monkeypatch.setattr(menu, "screen_locked", lambda: True)
    monkeypatch.setattr(menu, "app_running", lambda app: True)
    r = menu.handle({"op": "open_app", "id": "game"})["text"]
    assert "already running" in r and "locked" in r
    menu.code = 1
    assert menu.handle({"op": "open_app", "id": "game"}) == {"ok": False, "error": "My Game didn't start"}
