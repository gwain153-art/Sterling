#!/usr/bin/env python3
"""Sterling's hands on the mini PC: a small helper that runs on the host as George (a systemd --user service,
installed by deploy/host-helper-setup.sh).

Sterling itself lives in Docker and can't touch the host. It asks this helper, over a Unix socket in data/host/,
for one of a short fixed list of things and nothing else:
  status                       what's running, the settings below and their values
  restart {service}            restart one of Sterling's own services
  set {key, value}             change one of the settings below in .env (checked here) and apply it
  browser {open: true|false}   start or close Sterling's own Chrome window
  apps                         the apps in George's own app menu: id, name, keywords
  open_app {id}                open one of those, just as clicking it in the menu does: no file, address or option goes with it
There is deliberately no way to run a command, read another file, see a secret, install or delete anything.
An upgrade can't change this file (deploy/ is off limits to the upgrader).

Python standard library only. One JSON object per line in, one out: {"ok": bool, "text"/"error": str, ...}
"""
from __future__ import annotations

import json
import os
import re
import secrets
import shlex
import shutil
import socketserver
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

REPO = Path(os.environ.get("STERLING_REPO", Path(__file__).resolve().parents[1])).resolve()
SOCKET = Path(os.environ.get("HOST_HELPER_SOCKET", REPO / "data" / "host" / "helper.sock"))
CDP_PORT = int(os.environ.get("BROWSER_CDP_PORT", "9333"))
PROFILE = Path(os.environ.get("BROWSER_PROFILE", Path.home() / ".local/share/sterling-browser"))
CHROME = os.environ.get("BROWSER_BIN", "google-chrome")

# name -> docker compose service
CONTAINERS = {"sterling": "sterling", "voice": "voice", "soundbar": "soundbar", "both-speakers": "both-speakers", "music-assistant": "music-assistant",
              "homeassistant": "homeassistant"}
SERVICES = (*CONTAINERS, "upgrader")
BUSY = ("running", "testing", "deploying")   # an upgrade at these stages must not be interrupted


def one_of(*names):
    return lambda v: v.lower() if v.lower() in names else None


def number(lo, hi, whole=False):
    def check(v):
        try:
            n = float(v)
        except ValueError:
            return None
        return None if not lo <= n <= hi or (whole and n != int(n)) else f"{n:g}" if abs(n) < 1e5 else str(int(n))
    return check


def clock(v):
    return v if re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v) else None


# Kokoro's English voices: b British, a American; then f or m, a woman's or a man's.
VOICES = ("bm_daniel", "bm_fable", "bm_george", "bm_lewis", "bf_alice", "bf_emma", "bf_isabella", "bf_lily",
          "am_adam", "am_echo", "am_eric", "am_fenrir", "am_liam", "am_michael", "am_onyx", "am_puck", "am_santa",
          "af_alloy", "af_aoede", "af_bella", "af_heart", "af_jessica", "af_kore", "af_nicole", "af_nova", "af_river", "af_sarah", "af_sky")

# key -> (what it is, what's allowed, the check, the services that read it). Secrets are never listed here.
SETTINGS = {
    "STERLING_EFFORT": ("how hard Sterling thinks", "low, medium or high", one_of("low", "medium", "high"), ("sterling",)),
    "NIGHT_START": ("night mode starts", "HH:MM", clock, ("sterling",)),
    "NIGHT_END": ("night mode ends", "HH:MM", clock, ("sterling",)),
    "ALERT_MIN_TEMP": ("cold room alert, in °C", "5 to 25", number(5, 25), ("sterling",)),
    "PROACTIVE": ("briefings and heads-ups", "on or off", one_of("on", "off"), ("sterling",)),
    "PROACTIVE_PER_HOUR": ("most unprompted messages an hour", "0 to 10", number(0, 10, True), ("sterling",)),
    "IDEAS_AUTO": ("thinks up upgrade ideas by itself", "on or off", one_of("on", "off"), ("sterling",)),
    "WEB_SEARCH": ("web search", "on or off", one_of("on", "off"), ("sterling",)),
    "VOICE_OUT": ("where Sterling's voice comes out", "jabra or soundbar", one_of("jabra", "soundbar"), ("voice",)),
    "VOICE_NAME": ("Sterling's voice", "one of " + ", ".join(VOICES), one_of(*VOICES), ("voice",)),
    "VOICE_SPEED": ("how fast Sterling speaks", "0.7 to 1.5", number(0.7, 1.5), ("voice",)),
    # These two are safety limits: Sterling only changes them after George taps Approve (core/sterling/actions.py).
    "HEATING_MAX": ("heating above this needs approval, in °C", "15 to 28", number(15, 28), ("sterling",)),
    "MONTHLY_TOKEN_CAP": ("Claude tokens a month", "100000 to 50000000", number(100_000, 50_000_000, True), ("sterling",)),
}


class Refused(Exception):
    pass


def run(cmd: list[str], timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, timeout=timeout)


def compose(*args: str) -> subprocess.CompletedProcess:
    rev = run(["git", "rev-parse", "--short=7", "HEAD"]).stdout.strip()
    return subprocess.run(["docker", "compose", *args], cwd=REPO, capture_output=True, text=True, timeout=180,
                          env={**os.environ, "STERLING_VERSION": rev})


def check(r: subprocess.CompletedProcess, what: str) -> None:
    if r.returncode:
        print(f"{what} failed: {r.stderr.strip()[-800:]}", flush=True)
        raise Refused(f"{what} failed: {(r.stderr.strip().splitlines() or ['no reason given'])[-1][:200]}")


def later(fn, *args) -> None:
    """Sterling can't wait for its own restart: give it a few seconds to finish its answer first."""
    def go():
        time.sleep(6)
        try:
            check(fn(*args), " ".join(args))
        except (Refused, subprocess.TimeoutExpired) as e:
            print(f"later: {e}", flush=True)
    threading.Thread(target=go, daemon=True).start()


# ---------------------------------------------------------------- .env
def read_env() -> dict[str, str]:
    out = {}
    for line in (REPO / ".env").read_text(encoding="utf-8").splitlines():
        m = re.match(r"([A-Z][A-Z0-9_]*)=(.*)", line)
        if m:
            out[m[1]] = re.sub(r"\s+#.*$", "", m[2]).strip()
    return out


def write_env(key: str, value: str) -> None:
    """Change one line of .env, keeping every other line as it is."""
    path = REPO / ".env"
    lines, done = path.read_text(encoding="utf-8").splitlines(), False
    for i, line in enumerate(lines):
        if re.match(rf"{key}=", line):
            lines[i], done = f"{key}={value}", True
    if not done:
        lines.append(f"{key}={value}")
    tmp = path.with_name(f".env.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.chmod(tmp, path.stat().st_mode & 0o777)
    os.replace(tmp, path)


# ---------------------------------------------------------------- browser
def browser_up() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{CDP_PORT}/json/version", timeout=2) as r:
            return r.status == 200
    except OSError:
        return False


class Browser:
    """Sterling's own Chrome window, with its own profile: George's normal Chrome and its logins are separate."""
    proc: subprocess.Popen | None = None

    @classmethod
    def open(cls) -> str:
        if browser_up():
            return "The browser is already open."
        PROFILE.mkdir(parents=True, exist_ok=True)
        os.chmod(PROFILE, 0o700)
        cls.proc = subprocess.Popen(
            [CHROME, f"--user-data-dir={PROFILE}", f"--remote-debugging-port={CDP_PORT}", "--remote-debugging-address=127.0.0.1",
             "--no-first-run", "--no-default-browser-check", "--disable-session-crashed-bubble", "--window-size=1280,860",
             *os.environ.get("BROWSER_ARGS", "").split(), "about:blank"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        for _ in range(40):
            if browser_up():
                return "The browser is open on the mini PC."
            time.sleep(0.5)
        raise Refused("Chrome didn't start on the mini PC. Is someone logged in to its desktop?")

    @classmethod
    def close(cls) -> str:
        if cls.proc is None or cls.proc.poll() is not None:
            if browser_up():
                raise Refused("that window wasn't started by this helper run, so close it on the mini PC")
            return "The browser wasn't open."
        cls.proc.terminate()
        try:
            cls.proc.wait(10)
        except subprocess.TimeoutExpired:
            cls.proc.kill()
        cls.proc = None
        return "The browser is closed."


# ---------------------------------------------------------------- apps
SESSION = ("DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "PATH", "LANG")   # and every XDG_ one


def session_env() -> dict[str, str]:
    """George's desktop as it is now: the helper may have started before he logged in."""
    out = {k: v for k, v in os.environ.items() if not k.startswith("STERLING")}
    for line in run(["systemctl", "--user", "show-environment"], 10).stdout.splitlines():
        k, _, v = line.partition("=")
        if k in SESSION or k.startswith("XDG_"):
            out[k] = (shlex.split(v[1:]) or [""])[0] if v.startswith("$'") else v
    return out


def app_dirs(env: dict[str, str]) -> list[Path]:
    home = Path.home()
    data = [env.get("XDG_DATA_HOME") or home / ".local/share", home / ".local/share/flatpak/exports/share",
            *(env.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":"), "/var/lib/flatpak/exports/share", "/var/lib/snapd/desktop"]
    return list(dict.fromkeys(Path(d) / "applications" for d in data if d))


def read_app(path: Path, desktop: list[str]) -> dict | None:
    """One launcher, or None if it isn't something in the app menu that can be opened."""
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return None
    d, inside = {}, False
    for line in text.splitlines():
        if line.startswith("["):
            inside = line.strip() == "[Desktop Entry]"
        elif inside and "=" in line and not line.startswith("#"):
            k, _, v = line.partition("=")
            d.setdefault(k.strip(), v.strip())
    yes = lambda k: d.get(k, "").lower() == "true"
    listed = lambda k: [x.lower() for x in d.get(k, "").split(";") if x]
    if d.get("Type", "Application") != "Application" or not d.get("Name") or not (d.get("Exec") or yes("DBusActivatable")):
        return None
    if yes("NoDisplay") or yes("Hidden") or yes("Terminal"):
        return None
    if (d.get("OnlyShowIn") and not set(listed("OnlyShowIn")) & set(desktop)) or set(listed("NotShowIn")) & set(desktop):
        return None
    return {"id": path.stem, "name": d["Name"], "words": [w for w in (d.get("GenericName", ""), *d.get("Keywords", "").split(";")) if w.strip()],
            "path": str(path), "exec": d.get("Exec", "")}


def apps(env: dict[str, str]) -> dict[str, dict]:
    """id -> app. The first folder with an id decides, as on the desktop, so one he's hidden stays hidden."""
    seen, out = set(), {}
    desktop = env.get("XDG_CURRENT_DESKTOP", "ubuntu:GNOME").lower().split(":")
    for folder in app_dirs(env):
        for path in sorted(folder.glob("*.desktop")) if folder.is_dir() else []:
            if path.stem not in seen:
                seen.add(path.stem)
                app = read_app(path, desktop)
                if app:
                    out[app["id"]] = app
    return out


def app_running(app: dict) -> bool:
    """Whether a program of this app's is running: its script or program, or its Flatpak or Snap box."""
    try:
        words = [w for w in shlex.split(app["exec"]) if not w.startswith("%")]
    except ValueError:
        words = []
    program = next((w for w in words[1:] if w.startswith("/")), "") if words and re.search(r"(python[\d.]*|sh|env)$", words[0]) else (words or [""])[0]
    real = os.path.realpath(shutil.which(program) or program) if program else ""
    folder = str(Path(real).parent) + "/" if real.startswith("/opt/") else None   # Chrome's launcher starts a program beside it
    boxes = [f"app-flatpak-{app['id']}-"] if "flatpak" in program else [f"snap.{Path(program).name}."] if program.startswith("/snap/bin/") else []
    for p in Path("/proc").glob("[0-9]*"):
        try:
            if p.stat().st_uid != os.getuid():
                continue
            if boxes:
                if boxes[0] in (p / "cgroup").read_text():
                    return True
            elif program:
                args = (p / "cmdline").read_bytes().decode(errors="replace").split("\0")[:2]
                if program in args or ("/" not in program and Path(args[0]).name == program) or (folder and args[0].startswith(folder)):
                    return True
        except OSError:
            continue
    return False


def screen_locked() -> bool:
    for line in run(["loginctl", "list-sessions", "--no-legend"], 10).stdout.splitlines():
        s = run(["loginctl", "show-session", line.split()[0], "-p", "User", "-p", "Type", "-p", "LockedHint"], 10).stdout.splitlines()
        if f"User={os.getuid()}" in s and ("Type=wayland" in s or "Type=x11" in s):
            return "LockedHint=yes" in s
    raise Refused("nobody is logged in to the mini PC's desktop")


# ---------------------------------------------------------------- what Sterling may ask for
def upgrading() -> bool:
    for f in (REPO / "data" / "upgrades").glob("*.json"):
        try:
            if json.loads(f.read_text(encoding="utf-8")).get("status") in BUSY:
                return True
        except (OSError, ValueError):
            continue
    return False


def op_status(_: dict) -> dict:
    rows, names = {}, {}
    r = compose("ps", "--all", "--format", "json")
    for line in r.stdout.splitlines():
        try:
            d = json.loads(line)
        except ValueError:
            continue
        rows[d.get("Service")] = d.get("Status", "unknown")
        names[d.get("Service")] = d.get("Name")
    services = {n: rows.get(c, "not created") for n, c in CONTAINERS.items()}
    if "tailscale" in rows:
        services["remote access (tailscale)"] = rows["tailscale"]
    # How many times Docker has restarted each one since it was created: "Up 34 seconds" looks healthy even in a
    # crash loop (Tailscale restarted 5,700 times over six days in Dec 2026 and nothing said so).
    restarts = {}
    label = {**{c: n for n, c in CONTAINERS.items()}, "tailscale": "remote access (tailscale)"}
    if names:
        q = run(["docker", "inspect", "--format", "{{.Name}} {{.RestartCount}}", *[n for n in names.values() if n]])
        by_name = dict(line.lstrip("/").split(" ", 1) for line in q.stdout.splitlines() if " " in line)
        for svc, n in names.items():
            if svc in label and by_name.get(n, "").isdigit():
                restarts[label[svc]] = int(by_name[n])
    services["upgrader"] = run(["systemctl", "--user", "is-active", "sterling-upgrader"]).stdout.strip() or "unknown"
    env, st = read_env(), os.statvfs(REPO)
    mem = dict(re.findall(r"(\w+):\s+(\d+) kB", Path("/proc/meminfo").read_text()))
    return {"ok": True, "services": services, "restarts": restarts,
            "settings": {k: {"value": env.get(k, ""), "what": s[0], "allowed": s[1]} for k, s in SETTINGS.items()},
            "machine": {"disk_free_gb": round(st.f_bavail * st.f_frsize / 1e9),
                        "memory_free_gb": round(int(mem.get("MemAvailable", 0)) / 1e6, 1),
                        "load": round(os.getloadavg()[0], 1), "up_hours": round(float(Path("/proc/uptime").read_text().split()[0]) / 3600)},
            "browser": browser_up()}


def op_restart(a: dict) -> dict:
    name = str(a.get("service", "")).strip().lower()
    if name not in SERVICES:
        raise Refused(f"I can only restart: {', '.join(SERVICES)}")
    if name in ("sterling", "upgrader") and upgrading():
        raise Refused("an upgrade is being built or deployed right now; wait for it to finish")
    if name == "upgrader":
        check(run(["systemctl", "--user", "restart", "sterling-upgrader"]), "restarting the upgrader")
    elif name == "sterling":
        later(compose, "restart", "sterling")
        return {"ok": True, "text": "Sterling restarts in a few seconds and is back within about 20."}
    else:
        check(compose("restart", CONTAINERS[name]), f"restarting {name}")
    return {"ok": True, "text": f"Restarted {name}."}


def op_set(a: dict) -> dict:
    key, value = str(a.get("key", "")).strip().upper(), str(a.get("value", "")).strip()
    if key not in SETTINGS:
        raise Refused(f"that isn't a setting I can change. I can change: {', '.join(SETTINGS)}")
    what, allowed, ok, services = SETTINGS[key]
    good = ok(value)
    if good is None or "\n" in good:
        raise Refused(f"{key} ({what}) must be {allowed}")
    if upgrading():
        raise Refused("an upgrade is being built or deployed right now; wait for it to finish")
    write_env(key, good)
    up = ("up", "-d", "--no-build", "--no-deps")
    if "sterling" in services:
        later(compose, *up, *services)
        return {"ok": True, "text": f"{key} is now {good}. Sterling restarts in a few seconds to use it."}
    check(compose(*up, *services), f"applying {key}")
    return {"ok": True, "text": f"{key} is now {good}."}


def op_browser(a: dict) -> dict:
    return {"ok": True, "text": Browser.open() if a.get("open") is True else Browser.close()}


def op_apps(_: dict) -> dict:
    return {"ok": True, "apps": [{k: a[k] for k in ("id", "name", "words")} for a in apps(session_env()).values()]}


def op_open_app(a: dict) -> dict:
    env = session_env()
    app = apps(env).get(str(a.get("id", "")))
    if app is None:
        raise Refused("that isn't an app in the mini PC's menu")
    locked, was = screen_locked(), app_running(app)
    # Its own scope, so it isn't part of this helper and stays open when the helper restarts.
    unit = f"sterling-app-{secrets.token_hex(4)}.scope"
    r = subprocess.run(["systemd-run", "--user", "--scope", "--quiet", "--collect", f"--unit={unit}", "gio", "launch", app["path"]],
                       cwd=Path.home(), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=20)
    if r.returncode:
        raise Refused(f"{app['name']} didn't start")
    name, tail = app["name"], " The mini PC's screen is locked, so it's behind the lock screen." if locked else ""
    if was:
        return {"ok": True, "text": f"{name} was already running, so I asked it to open again.{tail}"}
    for _ in range(6):   # it has to still be there after a moment: one that crashes at once has gone by then
        time.sleep(0.5)
        up = run(["systemctl", "--user", "is-active", unit], 10).stdout.strip() == "active" or app_running(app)
    return {"ok": True, "text": f"{name} is running on the mini PC.{tail}" if up else
            f"I asked {name} to open and got no error, but I can't see it running. It may have closed again.{tail}"}


OPS = {"status": op_status, "restart": op_restart, "set": op_set, "browser": op_browser, "apps": op_apps, "open_app": op_open_app}
LOCK = threading.Lock()   # one change at a time


def handle(req: dict) -> dict:
    op = OPS.get(str(req.get("op"))) if isinstance(req, dict) else None
    if op is None:
        return {"ok": False, "error": "unknown request"}
    if op not in (op_status, op_apps):
        print(json.dumps({k: req[k] for k in ("op", "service", "key", "value", "open", "id") if k in req}), flush=True)
    try:
        with LOCK:
            return op(req)
    except Refused as e:
        return {"ok": False, "error": str(e)}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "that took too long"}
    except Exception as e:
        print(f"error: {e!r}", flush=True)
        return {"ok": False, "error": "something went wrong on the mini PC; see journalctl --user -u sterling-host"}


class Handler(socketserver.StreamRequestHandler):
    timeout = 10

    def handle(self):
        try:
            req = json.loads(self.rfile.readline(10_000))
        except (ValueError, OSError):
            req = {}
        self.wfile.write(json.dumps(handle(req)).encode() + b"\n")


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


def main() -> None:
    SOCKET.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(SOCKET.parent, 0o700)   # George, and root in Sterling's container
    SOCKET.unlink(missing_ok=True)
    with Server(str(SOCKET), Handler) as srv:
        os.chmod(SOCKET, 0o600)
        print(f"listening on {SOCKET}", flush=True)
        srv.serve_forever()


if __name__ == "__main__":
    sys.exit(main())
