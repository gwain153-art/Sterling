"""Browser checks for the look: the accent, the four views on the wall and the phone, and what must never happen in them.
The room is an invented one (invented_room.py) and so is everything in it (look_core.py). Started by run_look.sh.

This browser draws in software, so it can't say how fast anything is: that's measured on the box itself (docs/progress.md)."""
import json
import os
import re
import sys
import time
import traceback
import urllib.request
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE, SHOTS, PIN = os.environ["BASE"], Path(os.environ["SHOTS"]), "1234"
ONLY = sys.argv[1:]
failures, errors = [], []


OLD = [["Newest thing", "done", 90], ["Second thing", "done", 150], ["Third thing", "done", 170], ["Fourth thing", "done", 180]]   # upgrades: what, how it went, hours ago


def check(ok, what):
    print(("  ok   " if ok else "  FAIL ") + what, flush=True)
    if not ok:
        failures.append(what)


def poke(*ops):
    urllib.request.urlopen(urllib.request.Request(BASE + "/p", json.dumps(ops).encode(), {"Content-Type": "application/json"}), timeout=20).read()


class Screen:
    """A page, and a pretend voice service inside it."""
    def __init__(self, browser, kind, pin=True, clock=False, first="", **how):
        size = {"viewport": {"width": 1600, "height": 900}} if kind == "wall" else {"viewport": {"width": 390, "height": 844}, "has_touch": True, "device_scale_factor": 2}
        self.kind, self.ctx = kind, browser.new_context(**size, **how)
        if pin:
            self.ctx.add_init_script(f"try {{ localStorage.setItem('sterling.pin', '{PIN}'); }} catch {{ /* a blank page */ }}")
        if first:
            self.ctx.add_init_script(first)
        self.page = self.ctx.new_page()
        self.page.on("pageerror", lambda e: errors.append(f"{kind}: {e}"))
        if clock:
            self.page.clock.install()
        self.open()

    def open(self):
        self.page.goto(f"{BASE}/{self.kind}#debug")
        self.page.evaluate(f"""() => new Promise(ok => {{ const w = window.V = new WebSocket(`ws://${{location.host}}/ws?device=voice&token={PIN}`); window.heard = [];
            w.onmessage = e => {{ const m = JSON.parse(e.data); heard.push(m); if (m.t === 'auth') ok(); }}; }})""")
        self.coarse()
        self.wait(700)

    def coarse(self):
        """Once the room is there, draw it with a tenth of the dots: in software, a full picture takes a fifth of a second.
        sharp: how many dots to a pixel the page chose itself, or None without a picture."""
        self.sharp = None
        try:
            self.page.wait_for_function("() => sterling.scene.up?.room", timeout=9000)
            self.sharp = self.js("() => { const r = sterling.scene.up.renderer, was = r.getPixelRatio(); r.setPixelRatio(0.3); sterling.scene.resize(); return was; }")
        except Exception:
            pass                                                    # no room, no 3D or no PIN yet

    def wait(self, ms): self.page.wait_for_timeout(ms)
    def until(self, true, ms):
        """Waits for true() to be, but no longer than ms. The check after it says whether it was."""
        end = time.monotonic() + ms / 1000
        while not true() and time.monotonic() < end:
            self.wait(50)

    def js(self, code, arg=None): return self.page.evaluate(code, arg)
    def now(self): return self.js("() => sterling.views.now")
    def voice(self, m): self.js("m => V.send(JSON.stringify(m))", m)

    def spoken(self):
        """Everything the voice service has been given to say out loud."""
        return self.js("() => heard.filter(m => m.t === 'speak' || (m.t === 'msg' && m.role === 'sterling' && m.speak)).map(m => m.text)")

    def ask(self, text, reply=""):
        """He says something out loud. reply: wait until it has answered with this."""
        n = len(self.spoken())
        self.voice({"t": "mode", "mode": "listening"}); self.wait(150); self.voice({"t": "say", "text": text})
        if reply:
            self.page.wait_for_function("([n, r]) => heard.filter(m => m.t === 'speak' || (m.t === 'msg' && m.role === 'sterling' && m.speak)).slice(n).some(m => m.text.includes(r))", arg=[n, reply], timeout=9000)
    def shot(self, name): self.page.screenshot(path=str(SHOTS / f"look-{name}.png"))
    def frames(self, ms):
        """How many it draws in that time."""
        return self.js("ms => { sterling.scene.up.stats(); return new Promise(ok => setTimeout(() => ok(sterling.scene.up.stats().frames), ms)); }", ms)

    def still(self, ms=15000):
        """Wait for the room to have finished moving. (Sterling itself may go on.)"""
        self.page.wait_for_function("""() => { const u = sterling.scene.up, now = JSON.stringify([u.camera.position, u.camera.fov, u.uniforms.uLamp.value, u.uniforms.uDim.value, u.uniforms.uSat.value, u.sterling.group.position]);
            const was = window.stillAt; if (!was || was[0] !== now) window.stillAt = [now, Date.now()]; return Date.now() - window.stillAt[1] > 350; }""", timeout=ms, polling=80)

    def shows(self, sel): return self.page.locator(sel).first.is_visible()
    def close(self): self.ctx.close()

    def at(self, place, view=None, ms=6000):
        """Is he there, or on the way?"""
        try:
            self.page.wait_for_function("([p, v]) => { const n = sterling.views.now; return n.place === p && (!v || n.view === v); }", arg=[place, view], timeout=ms)
            return True
        except Exception:
            return False

    def leave(self):
        """Send Sterling away, on the phone, unless it has already gone by itself."""
        try:
            self.page.click("#talkClose", timeout=1500)
        except Exception:
            pass
        self.at("calm", "calm")

    def room(self):
        """Tap the room itself, where there's nothing."""
        x, y = self.js("""() => { for (let y = innerHeight - 160; y > 60; y -= 20) for (let x = 60; x < innerWidth - 60; x += 20) {
            const e = document.elementFromPoint(x, y); if (e && e.closest('#scene')) return [x, y]; } return [5, 5]; }""")
        self.page.mouse.click(x, y)


# ---------- the accent ----------
NINE = {"full red": [255, 0, 0], "full green": [0, 255, 0], "full blue": [0, 0, 255], "warm orange": [255, 176, 92], "purple": [150, 60, 255],
        "yellow": [255, 255, 0], "cyan": [0, 255, 255], "magenta": [255, 0, 255], "warm white": [255, 210, 154]}
WANT = {"warm orange": "#F1B77D", "purple": "#CCB6FD", "full blue": "#A3C4FF", "full green": "#9ED599", "full red": "#FEAC9F"}


def accent(b):
    w = Screen(b, "wall")
    got = w.js("""async (nine) => { const a = await import('/s/shared/accent.js'), {LOOK} = await import('/s/shared/look.js'), P = LOOK.colours;
        return Object.fromEntries(Object.entries(nine).map(([k, c]) => { const x = a.accent(`rgb(${c})`), [l, m, h] = [a.toOklch(x), a.toOklch(P.alert), 0];
            return [k, {x, on: a.contrast(x, P.panel), back: a.contrast(x, P.back), alert: Math.hypot(l[0] - m[0], l[1] * Math.cos(l[2]) - m[1] * Math.cos(m[2]), l[1] * Math.sin(l[2]) - m[1] * Math.sin(m[2]))}]; })); }""", NINE)
    least = min(v["on"] for v in got.values())
    check(least >= 9 and all(v["back"] > v["on"] for v in got.values()), f"nine lamp colours all read at 9:1 or better on a panel (the least is {least:.2f})")
    check({k: got[k]["x"] for k in WANT} == WANT, f"the five worked examples come out as they should ({ {k: got[k]['x'] for k in WANT} })")
    check(got["full red"]["alert"] > 0.2, f"a full red lamp can't be taken for an alert (this far apart, where 0.02 can just be told apart: {got['full red']['alert']:.2f})")
    root = lambda: "#" + "".join(f"{int(x):02X}" for x in re.findall(r"\d+", w.js("getComputedStyle(document.documentElement).getPropertyValue('--accent')"))[:3])
    clock = lambda: w.js("getComputedStyle(document.getElementById('bigTime')).color")
    lamp = lambda **kw: (poke(["set", "light.lamp", kw]), w.wait(1100), w.still())
    rgb = lambda h: "rgb({}, {}, {})".format(*(int(h[i:i + 2], 16) for i in (1, 3, 5)))
    lamp(rgb=[0, 0, 255], kelvin=None)
    check(root() == WANT["full blue"] and clock() == rgb(WANT["full blue"]), f"the lamp goes blue, and so do the words ({root()}, clock {clock()})")
    lit = w.js("() => sterling.scene.up.uniforms.uLamp.value.toArray()")
    check(lit[2] > 1 and lit[0] < 0.01 and lit[1] < 0.01, "but the room is lit by the lamp's true colour, not the soft one")
    lamp(brightness=10)
    dim = w.js("() => sterling.scene.up.uniforms.uLamp.value.z")
    check(0 < dim < lit[2] / 2 and root() == WANT["full blue"], "turned down, the room darkens and the words don't")
    lamp(rgb=[255, 0, 0], brightness=100)
    check(root() == WANT["full red"], f"full red gives the soft pink ({root()})")
    before = w.js("() => sterling.scene.up.renderer.info.memory.geometries")
    poke(["deep", True]); w.wait(1100); w.still()
    grey = [int(root()[i:i + 2], 16) for i in (1, 3, 5)]
    check(max(grey) - min(grey) <= 1 and w.js("() => sterling.scene.up.uniforms.uSat.value") < 0.05, f"Deep Think drains the words and the room to grey ({root()})")
    w.shot("wall-deep")
    poke(["deep", False]); lamp(on=False)
    check(root() == "#ECEAE4" and w.js("() => Math.max(...sterling.scene.up.uniforms.uLamp.value.toArray())") < 0.01, f"lamp off: plain text colour, and no light from it ({root()})")
    check(w.js("() => { const u = sterling.scene.up.uniforms; return u.uWindow.value.length() > 0 && u.uScreen.value.length() > 0; }"), "the window and the screen still light the room")
    w.shot("wall-lamp-off")
    poke(["gone", "light.lamp"]); w.wait(1200)
    check(root() == "#ECEAE4" and not w.page.locator('.spot[data-id="light"]').count(), "no lamp at all: the same, and nothing to tap where it was")
    poke(["back", "lamp"], ["back", "x", {"id": "light.hall", "kind": "light", "name": "Hall light", "on": True, "brightness": 90, "colour": True, "rgb": [0, 255, 0]}]); w.wait(1600)
    check(root() not in (WANT["full green"], "#ECEAE4"), f"with two lights it follows the first, not the hall's green ({root()})")
    poke(["gone", "light.hall"]); w.wait(300)
    check(w.js("() => sterling.scene.up.renderer.info.memory.geometries") == before, "none of that rebuilt the room")
    w.close()


# ---------- the wall's four views ----------
def wall_views(b):
    w = Screen(b, "wall")
    p, voice = w.page, w.voice
    check(w.now()["view"] == "calm" and w.shows("#bigTime") and not w.shows("#dash") and len(p.locator("#lines .now").all()) <= 2, f"it opens on Calm: a clock, and at most two lines ({p.inner_text('#lines')!r})")
    w.shot("wall-calm")
    spots = [x.inner_text() for x in p.locator(".spot").all()]
    check(sorted(spots) == ["Alarms", "Lamp", "Speaker", "Sterling", "Weather"], f"only what's connected can be tapped, and furniture can't ({spots})")
    check(p.evaluate("[...document.querySelectorAll('.spot')].every(e => e.tagName === 'BUTTON' && e.getBoundingClientRect().width >= 56 && e.getBoundingClientRect().height >= 48)"), "each is a real button, big enough to press")

    # by a tap
    w.room(); check(w.at("dash", "dash") and w.shows("#dash") and w.shows("#devs .tile"), "a tap on the room shows everything")
    check(not w.shows("#w-up"), "no upgrades yet: no empty box for them")
    poke(["upgrades", OLD]); w.wait(300)
    ups = lambda: [t.split("\n") for t in p.locator("#ups .up").all_inner_texts() if t]
    check([u[0] for u in ups()] == [u[0] for u in OLD[:3]] and all(u[1].startswith("Done, ") for u in ups()), f"the latest three upgrades are on it, however long ago they were ({ups()})")
    w.wait(900); w.shot("wall-dash")
    poke(["upgrades", [*OLD[:2], ["A thing being built", "running", 200]]]); w.wait(300)
    check(ups()[0] == ["A thing being built", "Building, " + ups()[0][1].split(", ")[1]] and p.locator("#ups .up").first.get_attribute("class") == "up busy", f"one that's being built comes first ({ups()[0]})")
    fits = lambda: w.js("() => { const c = document.getElementById('leftCol'); return c.scrollHeight <= c.clientHeight + 1; }")
    poke(["upgrades", OLD]); w.js("(a) => sterling.phoneCard('What can I cook with two eggs?', a)", "A line of the answer. " * 60); w.wait(300)
    check(fits() and w.shows("#phone"), "a long answer from his phone still fits beside it all"); w.js("sterling.hidePhone()"); w.wait(300)
    check(fits() and len(ups()) == 3, "and they're back after it")
    w.room(); check(w.at("calm", "calm"), "and another goes back")
    p.locator('.spot[data-id="light"]').click(); check(w.at("light", "zoom") and w.shows("#near") and "Brightness" in p.inner_text("#near"), "tapping the lamp goes up close, with its controls")
    w.wait(1700); w.shot("wall-light")
    w.room(); check(w.at("calm", "calm") and not w.shows("#near"), "tapping away goes back")

    # by a key
    p.keyboard.press("ArrowUp"); check(w.at("dash"), "arrow up shows the dashboard"); p.keyboard.press("Escape"); check(w.at("calm"), "Escape goes back"); w.still()
    p.locator('.spot[data-id="music"]').focus(); p.keyboard.press("Enter"); check(w.at("music", "zoom") and p.evaluate("!!document.activeElement.closest('#near')"), "a thing opens with the keyboard, which goes on to its controls")
    p.keyboard.press("Escape"); check(w.at("calm") and p.evaluate("document.activeElement.dataset.id") == "music", "and Escape closes it, back where the keyboard was")
    p.keyboard.press("ArrowUp"); w.at("dash"); w.js("sterling.views.go('light')"); p.keyboard.press("Escape"); check(w.at("dash"), "Escape goes back to where he was, not always to Calm")
    p.keyboard.press("ArrowDown"); check(w.at("calm"), "arrow down goes back too")

    # by his voice
    ask, done, said = w.ask, lambda: voice({"t": "mode", "mode": "idle"}), len(w.spoken())
    ask("show me the dashboard"); check(w.at("dash", "dash"), '"show me the dashboard" does'); done()
    ask("show me the lamp"); check(w.at("light", "zoom"), '"show me the lamp" goes up close to it'); done()
    ask("show me the music"); check(w.at("music", "zoom"), '"show me the music" goes to the speaker'); done()
    ask("go back to the room"); check(w.at("calm", "calm"), '"go back to the room" goes back'); done()
    check(not any(w.spoken()[said:]), f"moving the screen is the reply: nothing is said ({w.spoken()[said:]})")

    # the controls up close do what they say
    p.locator('.spot[data-id="music"]').click(); w.wait(1600)
    check("Blue in Green" in p.inner_text("#near") and p.locator("#near .art").evaluate("e => e.complete && e.naturalWidth > 0") and p.locator('#near [data-do="like"]').count() == 1, "the music's cover, name and buttons are there")
    w.shot("wall-music")
    p.locator('#near [data-do="play"]').click(); p.wait_for_function("() => !sterling.last.room.devices.find(d => d.kind === 'media').playing", timeout=5000); check(True, "pause pauses it")
    p.keyboard.press("Escape"); w.at("calm"); p.locator('.spot[data-id="light"]').click(); w.wait(1400)
    p.locator('#near [data-do="light"]').click(); p.wait_for_function("() => !sterling.last.room.devices.find(d => d.kind === 'light').on", timeout=5000); check(True, "the lamp's switch turns it off")
    p.locator('#near [data-do="light"]').click(); p.wait_for_function("() => sterling.last.room.devices.find(d => d.kind === 'light').on", timeout=5000)
    p.keyboard.press("Escape"); w.at("calm"); p.locator('.spot[data-id="bed"]').click(); w.wait(1400)
    p.fill("#near input[name=time]", "7.45"); p.locator("#near form button.go").click()
    p.wait_for_function("() => sterling.last.alarms.some(a => a.time === '07:45')", timeout=5000); check(True, "an alarm typed as 7.45 is set for 07:45")
    p.locator('#near [data-do="cancel"]').first.click(); p.wait_for_function("() => !sterling.last.alarms.length", timeout=5000); check(True, "and can be cancelled")
    poke(["set", "media_player.speaker", {"playing": True}])
    w.close()


# ---------- talking ----------
FIRST = """(m) => new Promise(ok => { const s = document.getElementById('stage'), t0 = performance.now();
    const seen = () => { if (s.dataset.view === 'talk' && document.getElementById('stateT').textContent === 'Listening') { o.disconnect(); requestAnimationFrame(() => ok([performance.now() - t0, Number(getComputedStyle(document.querySelector('.caps')).opacity), sterling.scene.up.sterling.state.mode])); } };
    const o = new MutationObserver(seen); o.observe(s, {attributes: true, subtree: true, childList: true, characterData: true}); V.send(JSON.stringify(m)); })"""


def talking(b):
    w = Screen(b, "wall")
    p, voice = w.page, w.voice
    ms, seen, mode = w.js(FIRST, {"t": "mode", "mode": "listening"})
    check(ms < 400 and seen == 1 and mode == "listening", f"it hears its name: that shows at once, before anything has moved ({ms:.0f} ms there and back, fully lit: {seen == 1})")
    voice({"t": "heard", "v": 60}); w.still(); w.shot("wall-listening")
    voice({"t": "hush"}); w.wait(600)
    check(p.inner_text("#stateT") == "Thinking", "he stops talking: it says it's thinking")
    drawn = w.frames(1500)
    check(drawn <= 2, f"and hardly draws while his words are worked out, which needs the whole processor ({drawn} frames)")
    w.ask("what's on tomorrow", "A quiet day")
    expect(p.locator("#cards .card")).to_have_count(2, timeout=2000)
    cards = p.inner_text("#cards")
    check("Dentist" in cards and "7" in cards, "tomorrow brings the calendar and the weather up beside it")
    check(p.inner_text("#said") == "\"what's on tomorrow\"", "with what he asked")
    voice({"t": "mode", "mode": "speaking"}); voice({"t": "level", "ms": 50, "v": [70] * 30}); w.wait(700)
    check(w.js("() => sterling.scene.up.sterling.state.mode") == "speaking" and w.js("() => sterling.scene.up.view") == "calm", "Sterling speaks in front of the room")
    w.shot("wall-talking")
    voice({"t": "mode", "mode": "idle"}); check(w.now()["view"] == "talk", "there's time to read it")
    check(w.at("calm", "calm", 9000), "then it settles back by itself")

    w.ask("what's playing", "A quiet day"); check(w.js("() => sterling.scene.up.view") == "zoom:music" and w.now()["view"] == "talk", "a question about the music glides over to the speaker")
    p.keyboard.press("Escape"); check(w.at("calm", "calm"), "Escape sends it away")
    w.wait(400); check(w.js("() => sterling.scene.up.view") == "calm", "and the room comes back"); voice({"t": "mode", "mode": "idle"})

    p.keyboard.press("ArrowUp"); w.at("dash"); voice({"t": "mode", "mode": "listening"}); w.wait(300)
    check(p.get_attribute("#stage", "data-view") == "dash" and p.inner_text("#stateT") == "Listening" and w.shows("#dash"), "asked from the dashboard, it answers there")
    voice({"t": "mode", "mode": "idle"}); check(w.at("dash", "dash", 5000), "and leaves him on it"); p.keyboard.press("Escape")

    w.js("heard.length = 0"); p.mouse.move(700, 500); p.locator("#talkB").click(); w.wait(400)
    check(any(m["t"] == "listen" for m in w.js("heard")), "the talk button starts it listening, like saying its name")
    w.js("V.close()"); w.wait(500)
    p.mouse.move(720, 500); p.locator("#talkB").click(); check(w.shows("#ask") and p.inner_text("#talkB") == "Type", "with no microphone the button says Type, and opens the typing box"); p.keyboard.press("Escape")

    p.keyboard.press("h"); p.keyboard.type("ello there"); p.keyboard.press("Enter")
    expect(p.locator("#reply")).to_contain_text("Hello there.", timeout=6000); check(w.now()["view"] == "talk", "typing asks it too")
    p.keyboard.press("Escape"); w.at("calm", "calm")
    type_it = lambda text: (p.keyboard.press(text[0]), p.keyboard.type(text[1:]), p.keyboard.press("Enter"))
    type_it("tell me a long story"); expect(p.locator("#reply")).to_contain_text("word word", timeout=6000)
    type_it("lights off"); w.wait(700)
    check("Lamp off." in p.inner_text("#note") and "Lamp off" not in p.inner_text("#reply") and p.inner_text("#said") == '"tell me a long story"', "a quick command typed while it's answering is done, and the answer carries on")
    poke(["tell", "wall", {"t": "reminder", "text": "Ring the yard"}]); w.wait(900)
    check("Ring the yard" not in p.inner_text("#reply") and p.inner_text("#reply").startswith("word"), "and a reminder in the middle of it isn't run together with it")
    p.keyboard.press("Escape"); w.at("calm", "calm"); poke(["set", "light.lamp", {"on": True, "brightness": 70}])
    w.close()


# ---------- what isn't there, and what goes away ----------
def coming_and_going(b):
    w = Screen(b, "wall")
    p = w.page
    # what's next has to be true of the song that's playing, and the queue can be a moment behind a skip
    upnext = lambda: p.evaluate("(document.querySelector('#near [data-key=next]') || {}).textContent || ''")
    poke(["set", "media_player.speaker", {"track": "Song one (Remastered) - Band"}], ["queue", "Song one", "Song two"])
    p.locator('.spot[data-id="music"]').click(); w.at("music"); w.until(lambda: upnext(), 3000)
    check(upnext() == "Next: Song two by Band", f"the speaker up close says what's next ({upnext()})")
    poke(["set", "media_player.speaker", {"track": "Song two - Band"}]); w.wait(600)
    check("Song two" in p.inner_text("#near") and not upnext(), f"he skips: it doesn't call the song that's playing the next one ({upnext()})")
    poke(["queue", "Song two", "Song three"]); w.until(lambda: upnext(), 4000)
    check(upnext() == "Next: Song three by Band", f"and finds the new one once the queue has caught up ({upnext()})")
    poke(["queue", "Song two", "Song nine"], ["set", "media_player.speaker", {"shuffle": True}]); w.until(lambda: "nine" in upnext(), 3000)
    check(upnext() == "Next: Song nine by Band", f"shuffle changes what's next too ({upnext()})")
    poke(["queue"], ["gone", "media_player.speaker"])
    check(w.at("calm", "calm") and not w.shows("#near") and not p.locator('.spot[data-id="music"]').count(), "the speaker vanishes while he's up close to it: back to the room, with no trace of it")
    p.keyboard.press("ArrowUp"); w.at("dash"); poke(["back", "speaker"]); w.wait(600)
    p.locator("#devs .tile", has_text="Speaker").locator(".more").click(); check(w.at("music", "zoom"), "it comes back, and opens from its tile")
    poke(["gone", "media_player.speaker"]); check(w.at("dash", "dash"), "gone again: back to the dashboard, where he was")
    poke(["back", "speaker"], ["back", "x", {"id": "light.new", "kind": "light", "name": "New strip", "on": True, "brightness": 40}]); w.wait(700)
    check(p.locator("#devs .tile", has_text="New strip").count() == 1 and not p.locator('.spot[data-id="light.new"]').count(), "a new light with no place in the room is on the dashboard")
    poke(["gone", "light.new"]); p.keyboard.press("Escape"); w.at("calm")

    centre = lambda i: w.js("i => { const r = document.querySelector(`.spot[data-id='${i}']`).getBoundingClientRect(); return [r.x + r.width / 2, r.y + r.height / 2]; }", i)
    w.wait(1500); a = centre("music")
    poke(["room", True, [1.2, 1.05, 4.05]]); w.wait(2500); c = centre("music")
    check(abs(a[0] - c[0]) > 60, f"moving a piece in room.json moves it on the screen, with nothing else to redo ({a[0]:.0f} to {c[0]:.0f} across)")
    check(p.locator("#scene canvas.scene:not([aria-hidden])").count() == 1, "and there's still only one 3D picture")

    poke(["room", False]); w.wait(2500)
    check(not p.locator(".spot").count() and w.js("() => !!sterling.scene.up && !sterling.scene.up.room") and w.shows("#bigTime"), "no room file: Sterling on the plain background, and nothing to tap")
    w.shot("wall-no-room")
    w.room(); check(w.at("dash") and p.locator("#devs .tile").count() == 2, "the dashboard has everything")
    p.locator("#devs .tile", has_text="Lamp").locator(".more").click(); check(w.at("light", "zoom") and w.shows("#near"), "and the lamp's controls still open")
    p.keyboard.press("Escape"); p.keyboard.press("Escape"); w.at("calm")
    w.voice({"t": "mode", "mode": "listening"}); check(w.at("calm", "talk"), "it still talks"); w.voice({"t": "mode", "mode": "idle"}); w.at("calm", "calm", 5000)
    poke(["room", True]); w.wait(2500); check(p.locator(".spot").count() == 5, "the room's files come back, and so does the room")
    w.close()

    plain = Screen(b, "wall", first="const g = HTMLCanvasElement.prototype.getContext; HTMLCanvasElement.prototype.getContext = function (k, ...a) { return String(k).startsWith('webgl') ? null : g.call(this, k, ...a); };")
    check(plain.shows("#bigTime") and not plain.page.locator("#scene canvas").count(), "a screen that can't draw in 3D still has its clock")
    plain.page.keyboard.press("ArrowUp"); check(plain.at("dash") and plain.shows("#devs .tile"), "and its dashboard")
    plain.voice({"t": "mode", "mode": "listening"}); plain.wait(300); check(plain.page.inner_text("#stateT") == "Listening", "and it talks"); plain.voice({"t": "mode", "mode": "idle"})
    plain.close()


# ---------- private mode ----------
def private(b):
    w, f = Screen(b, "wall"), Screen(b, "phone")
    poke(["ask", "Buy a new plane", "42 pounds"], ["alarm"]); w.wait(500)
    w.page.locator('#lines [data-alarm="stop"]').click(); w.wait(700)
    mine = ["Dentist", "Order the oak", "Buy a new plane"]
    everything = lambda s: s.js("document.body.textContent")
    w.page.keyboard.press("ArrowUp"); w.at("dash"); w.wait(300)
    check(all(m in w.page.inner_text("#dash") for m in mine[:2]) and w.shows("#appr"), "to begin with, the dashboard has his day on it")
    poke(["private", True]); w.wait(900)
    check(not any(m in everything(w) for m in mine) and not w.shows("#appr") and not w.shows("#chatsB") and not w.shows("#journB"), "Private mode: none of it is anywhere on the wall's page, not even hidden")
    check(w.shows("#priv") and w.shows("#devs .tile") and w.page.locator("#devs .tile").count() == 2, "it says so, and the lamp and the speaker still work")
    w.shot("wall-private-dash")
    w.page.keyboard.press("Escape"); w.at("calm"); w.wait(500)
    check(w.shows("#bigTime") and w.page.inner_text("#lines") == "" and not any(m in everything(w) for m in mine), "Calm is a clock and nothing about him")
    w.shot("wall-private-calm")
    w.ask("what's on tomorrow", "A quiet day"); w.wait(300)
    check("Dentist" not in everything(w) and "tomorrow" not in w.page.inner_text("#said") and w.page.inner_text("#reply") == "", "asked out loud, it answers out loud, and nothing is written up")
    w.voice({"t": "mode", "mode": "idle"})
    check(f.page.inner_text("#lines") == "" and f.shows("#priv"), "the phone's own Calm is plain as well")
    f.page.click("#dashB"); f.at("dash"); f.page.click("#inboxBtn"); f.wait(500)
    check("Order the oak" in f.page.inner_text("#inbox") and "Buy a new plane" in f.page.inner_text("#inbox"), "but his things are there when he opens them on his phone")
    poke(["private", False]); w.wait(800)
    w.page.keyboard.press("Escape"); w.page.keyboard.press("ArrowUp"); w.at("dash"); w.wait(300)
    check(all(m in w.page.inner_text("#dash") for m in mine[:2]), "off again, and it's all back")
    f.page.click('#inbox [data-ok="0"]'); f.wait(400)
    w.close(); f.close()


# ---------- night, stillness, reduced motion, and things browsers do ----------
def odds(b):
    w = Screen(b, "wall", clock=True)
    p = w.page
    p.add_style_tag(content="#stage{transition:none!important}")
    filt = lambda: w.js("getComputedStyle(document.getElementById('stage')).filter")
    poke(["hub", {"night_override": True}]); p.clock.fast_forward(61000); w.wait(300)
    check("0.32" in filt(), "at night the screen is dim")
    box = p.locator('.spot[data-id="light"]').bounding_box()
    p.mouse.move(5, 5); p.clock.fast_forward(61000); w.wait(200)
    w.js("""([x, y]) => { const e = document.elementFromPoint(x, y); for (const t of ['pointerdown', 'pointerup', 'click']) e.dispatchEvent(new (t === 'click' ? MouseEvent : PointerEvent)(t, {bubbles: true, cancelable: true, clientX: x, clientY: y, detail: 1})); }""", [box["x"] + box["width"] / 2, box["y"] + box["height"] / 2])
    w.wait(300)
    check(filt() == "none" and w.now()["view"] == "calm", "a tap on the lamp brightens it, and does nothing else")
    p.clock.fast_forward(1500); p.locator('.spot[data-id="light"]').click(); check(w.at("light", "zoom"), "the next one opens the lamp")
    p.clock.fast_forward(61000); w.wait(200); p.keyboard.press("Escape"); w.wait(300)
    check(filt() == "none" and w.now()["place"] == "light", "a key only wakes it too"); p.clock.fast_forward(1000); p.keyboard.press("Escape"); check(w.at("calm"), "and the next one works")
    poke(["hub", {"night_override": None}])
    p.keyboard.press("ArrowUp"); w.at("dash"); p.clock.fast_forward(299000); w.wait(100); a = w.now()["place"]
    p.clock.fast_forward(3000); check(a == "dash" and w.at("calm"), "five minutes alone, and it goes back to Calm")
    w.close()

    w = Screen(b, "wall"); w.wait(3000)
    check(w.frames(2500) == 0, "nothing happening in Calm: not one frame is drawn")
    poke(["set", "media_player.speaker", {"track": "So What - Miles Davis"}]); check(w.frames(1200) == 0, "nor for news that changes nothing in the room")
    poke(["set", "light.lamp", {"brightness": 30}]); check(w.frames(1500) > 0, "but the lamp changing is drawn"); w.still(); w.wait(500); check(w.frames(2000) == 0, "and then it's still again")
    size = lambda: w.js("() => { const m = sterling.scene.up.renderer.info; return [m.memory.geometries, m.memory.textures, m.programs.length, document.querySelectorAll('*').length]; }")
    def round_trip():
        for to in ("dash", "light", "music", "bed", "window", "sterling", "calm"):
            w.js("to => sterling.views.go(to)", to); w.wait(60)
        w.voice({"t": "mode", "mode": "listening"}); w.wait(60); w.js("sterling.talk.left(); sterling.views.back()"); w.voice({"t": "mode", "mode": "idle"}); w.wait(120)
    round_trip(); round_trip(); first = size()
    for _ in range(12):
        round_trip()
    check(size() == first, f"going round every view a dozen times leaves nothing behind ({first} to {size()})")

    # iPhones drop the 3D picture while an app is in the background
    w.js("() => { const c = sterling.scene.up.renderer.getContext(); window.old = sterling.scene.up; c.getExtension('WEBGL_lose_context').loseContext(); }"); w.wait(300)
    hide = "(v) => { Object.defineProperty(document, 'visibilityState', {value: v, configurable: true}); document.dispatchEvent(new Event('visibilitychange')); }"
    w.js(hide, "hidden"); w.wait(100); w.js(hide, "visible")
    try:
        w.page.wait_for_function("() => sterling.scene.up && sterling.scene.up !== old && !sterling.scene.up.lost()", timeout=8000); ok = True
    except Exception:
        ok = False
    w.wait(700)
    check(ok and w.page.locator("#scene canvas.scene:not([aria-hidden])").count() == 1 and w.page.locator(".spot").count() == 5, "the 3D picture is thrown away and he comes back: it's built again, in the same place")
    check(w.js("() => Math.max(...sterling.scene.up.uniforms.uLamp.value.toArray())") > 0.1, "lit as the lamp is now")

    w.js("window.before = true"); poke(["hub", {"version": "newer"}])
    try:
        w.page.wait_for_function("() => !window.before && window.sterling && sterling.last", timeout=9000); ok = True
    except Exception:
        ok = False
    check(ok and w.js("sterling.last.version") == "newer", "Sterling is updated: the page reloads itself")
    w.close()

    w = Screen(b, "wall", reduced_motion="reduce")
    cam = "() => sterling.scene.up.camera.position.toArray()"
    a = w.js(cam); w.js("sterling.views.go('light')"); w.wait(250); c = w.js(cam); w.wait(900); d = w.js(cam)
    check(a != c and c == d, "with reduced motion it cuts to the lamp rather than gliding")
    w.close()


# ---------- the phone ----------
def phone(b):
    f = Screen(b, "phone", pin=False)
    p = f.page
    check(f.shows("#pair") and not p.locator(".spot").count() and f.js("() => fetch('/room/room.json?device=phone').then(r => r.status)") == 401, "without the PIN, a phone gets a box to type it in, and no room")
    p.fill("#pin", "9999"); p.press("#pin", "Enter"); f.wait(1500); check(f.shows("#pair") and f.shows("#pinErr"), "a wrong one is refused")
    p.fill("#pin", PIN); p.press("#pin", "Enter"); f.wait(2500)
    check(not f.shows("#pair") and f.now()["view"] == "calm" and p.locator(".spot").count() == 5, "the right one opens it on Calm, in the room")
    f.shot("phone-calm")
    r = p.locator("#talkB").bounding_box()
    check(r["y"] + r["height"] / 2 > 844 * 0.8 and abs(r["x"] + r["width"] / 2 - 195) < 2 and r["width"] >= 64, f"the talk button is big, central and under his thumb ({r['width']:.0f} wide, {r['y']:.0f} down)")
    small = f.js("[...document.querySelectorAll('#keys button, .spot')].filter(e => { const r = e.getBoundingClientRect(); return r.width < 44 || r.height < 44; }).length")
    check(small == 0, "nothing to tap is smaller than a fingertip")

    p.click("#dashB"); check(f.at("dash") and p.locator("#tiles .tile").count() >= 3, "one tap shows everything"); f.wait(900); f.shot("phone-dash")
    check(f.js("sterling.last.agenda[0].summary") in p.inner_text("#tiles .tile[data-cal]"), "with the same next event as the wall")
    check(f.js("document.documentElement.scrollWidth <= innerWidth"), "nothing runs off the side")
    check(not p.locator("#tiles .tile[data-up]").count(), "no upgrades yet: no tile for them"); poke(["upgrades", OLD]); f.wait(300)
    tile = p.locator("#tiles .tile[data-up]"); check(OLD[0][0] in tile.inner_text() and "Done, " in tile.inner_text(), f"the latest upgrade has a tile ({tile.inner_text()!r})"); f.shot("phone-dash-upgrades")
    tile.click(); f.wait(600); seen = p.locator("#upWrap").bounding_box()
    check(p.locator("#upgrades .item").count() == len(OLD) and 0 <= seen["y"] < 600 and OLD[0][0] + "." in p.inner_text("#upgrades"), f"which opens the list of them all, and what each one did ({seen['y']:.0f} down)"); f.shot("phone-upgrades")
    p.click("#closeInbox"); f.wait(300); p.click("#inboxBtn"); f.wait(500); check(p.locator("#inT").bounding_box()["y"] > 0, "the inbox itself still opens at the top"); p.click("#closeInbox"); poke(["upgrades", []]); f.wait(300)
    p.click("#dashB"); check(f.at("calm"), "and another goes back")
    p.click("#inboxBtn"); f.wait(400); check(not f.shows("#modeWrap"), "no modes yet: nothing about them")
    poke(["mode", "film <b>night</b>", [{"tool": "set_lights", "args": {"on": True, "brightness": 12, "rgb": [255, 0, 0]}}]]); f.wait(400)
    b1 = p.locator("#modes button"); check(b1.inner_text() == "Film <b>night</b>" and b1.bounding_box()["height"] >= 44, "a mode he's made is a button, and its name is only words")
    b1.scroll_into_view_if_needed(); f.shot("phone-modes"); b1.click(); f.until(lambda: f.js("sterling.last.room.devices.find(d => d.id === 'light.lamp').brightness") == 12, 3000)
    check(f.js("sterling.last.room.devices.find(d => d.id === 'light.lamp').brightness") == 12, "and a tap sets it")
    poke(["set", "light.lamp", {"brightness": 70, "rgb": None, "kelvin": 2700}]); p.click("#closeInbox"); f.wait(300)
    p.locator('.spot[data-id="light"]').click(); check(f.at("light", "zoom") and f.shows("#near"), "tapping the lamp goes up close"); f.wait(1600); f.shot("phone-light")
    f.room(); check(f.at("calm"), "a tap away goes back")
    p.click("#dashB"); f.at("dash"); p.keyboard.press("Escape"); check(f.at("calm"), "Escape too, on a computer")

    # talking
    p.click("#talkB"); check(f.now()["view"] == "talk" and p.evaluate("document.activeElement.id") == "askIn", "the talk button brings Sterling forward with the keyboard up, in the same tap")
    p.click("#talkClose"); check(f.at("calm", "calm"), "and it can be sent away again")
    p.click("#talkB"); p.fill("#askIn", "what's on tomorrow"); p.press("#askIn", "Enter"); expect(p.locator("#cards .card")).to_have_count(2, timeout=6000)
    check("Dentist" in p.inner_text("#cards"), "what he asked about comes up under it"); f.wait(1200); f.shot("phone-talking")
    check(not f.spoken(), "and the bedroom stays quiet")
    f.leave()
    p.click("#talkB"); p.fill("#askIn", "show me the music"); p.press("#askIn", "Enter"); check(f.at("music", "zoom"), '"show me the music" goes there')
    upnext = lambda: p.evaluate("(document.querySelector('#near [data-key=next]') || {}).textContent || ''")
    poke(["set", "media_player.speaker", {"track": "Song four - Band"}], ["queue", "Song four", "Song five"]); f.until(lambda: "five" in upnext(), 4000)
    check(upnext() == "Next: Song five by Band", f"and what's next there follows the song ({upnext()})"); poke(["queue"]); p.keyboard.press("Escape")
    p.click("#talkB"); p.fill("#askIn", "show me the dashboard"); p.press("#askIn", "Enter"); check(f.at("dash", "dash"), '"show me the dashboard" too'); p.click("#dashB"); f.at("calm")

    # part-way through an answer
    p.click("#talkB"); p.fill("#askIn", "find my trials"); p.press("#askIn", "Enter"); expect(p.locator("#state")).to_have_text("Checking reminders", timeout=5000)
    p.fill("#askIn", "and prime"); p.press("#askIn", "Enter"); expect(p.locator("#reply")).to_contain_text("And noted.", timeout=6000); p.wait_for_function("() => !sterling.asked")
    check(p.inner_text("#said") == '"and prime"', "he can add to what he asked while it's working on it, and the answer takes it in"); f.leave()
    dot = "getComputedStyle(document.querySelector('#chatBtn .unread')).opacity !== '0' && document.querySelector('#chatBtn .unread').classList.contains('on')"
    p.click("#talkB"); p.fill("#askIn", "say hello slowly"); p.press("#askIn", "Enter"); f.wait(200); p.click("#talkClose"); f.wait(5000)
    check(f.now()["view"] == "calm" and f.js(dot), "put away before it's answered: it stays away, with a dot on the chats button")
    p.click("#chatBtn"); f.wait(300); check("Hello there." in p.inner_text("#chat") and not f.js(dot), "the answer's in there, and the dot goes"); p.click("#back"); f.wait(300)
    p.click("#talkB"); p.fill("#askIn", "tell me a long story"); p.press("#askIn", "Enter"); expect(p.locator("#reply")).to_contain_text("word word", timeout=6000)
    p.fill("#askIn", "lights off"); p.press("#askIn", "Enter"); f.wait(900)
    check("word word" in p.inner_text("#reply") and "Lamp off" in p.inner_text("#toast"), "a quick command while it's answering is done, and the answer carries on")
    f.leave(); p.click("#chatBtn"); f.wait(300)
    check(f.shows("#stop"), "it's still going in the chat, with a Stop button"); p.click("#stop")
    expect(p.locator("#chat .st").last).to_contain_text("(Stopped.)", timeout=4000); check(True, "which stops it")
    poke(["set", "light.lamp", {"on": True, "brightness": 70}])

    # his chats
    p.click("#chatsBtn"); f.wait(300); p.click("#newChat"); f.wait(400); p.fill("#inp", "hello"); p.press("#inp", "Enter"); expect(p.locator("#chat .st")).to_contain_text("Hello there.", timeout=6000)
    p.click("#ctitle"); f.wait(300); row = p.locator("#chatList .item.chat").filter(has_not_text="by voice").first
    row.locator('[data-c="rename"]').click(); p.fill("#chatList input", "Oak bench"); p.keyboard.press("Enter"); f.wait(500)
    check("Oak bench" in p.inner_text("#chatList"), "a chat can be renamed")
    p.locator("#chatList .item.chat", has_text="Oak bench").locator('[data-c="delete"]').click(); check("Delete this chat?" in p.inner_text("#chatList"), "deleting one asks first")
    p.locator('#chatList [data-c="really"]').click(); f.wait(600); check("Oak bench" not in p.inner_text("#chatList") and p.inner_text("#ctitle") == "Hey Sterling", "and then it's gone, back to Hey Sterling")
    p.click("#closeChats"); f.wait(200); p.click("#back"); f.wait(200)

    # memory
    poke(["remember", "Likes his tea strong"]); f.js("sterling.sheets.show('memory')"); f.wait(200); p.reload(); f.open(); f.js("sterling.sheets.show('memory')"); f.wait(400)
    p.once("dialog", lambda d: d.accept())
    p.locator("#facts [data-m=edit]").click(); p.fill("#facts textarea", "Likes his tea very strong"); p.locator("#facts [data-m=save]").click(); f.wait(500)
    check("very strong" in p.inner_text("#facts"), "what it remembers can be corrected")
    p.locator("#facts [data-m=delete]").click(); f.wait(500); check("strong" not in p.inner_text("#facts"), "and deleted, after asking")
    p.click("#closeMemory"); f.wait(300)

    # news while he's elsewhere, and coming back later
    p.click("#chatBtn"); p.click("#ctitle"); f.wait(300); p.click("#newChat"); f.wait(400)
    poke(["tell", "phone", {"t": "proactive", "label": "Away", "text": "I turned the **lamp** off.", "route": [], "speak": False}]); f.wait(400)
    check("I turned the lamp off." in p.inner_text("#toast"), "news while he's in another chat is a line at the edge, in plain words")
    p.click("#back"); f.wait(300)
    p.click("#dashB"); f.at("dash")
    hide = "(v) => { Object.defineProperty(document, 'visibilityState', {value: v, configurable: true}); document.dispatchEvent(new Event('visibilitychange')); }"
    f.js(hide, "hidden"); f.js("() => { const n = Date.now; Date.now = () => n() + 301000; }"); f.js(hide, "visible"); check(f.at("calm"), "back after five minutes: Calm again")
    poke(["private", False]); f.close()

    f = Screen(b, "phone", reduced_motion="reduce"); cam = "() => sterling.scene.up.camera.position.toArray()"
    f.js("sterling.views.go('music')"); f.wait(250); a = f.js(cam); f.wait(900); check(a == f.js(cam), "with reduced motion the phone cuts too")
    f.close()

    # an iPhone short of memory restarts the whole page, with no error to catch: the picture must never be what stops him using it
    f = Screen(b, "phone")
    def again(crash):
        """Open the page again: after he left it, or after it went down part-way through the picture and nothing got to say goodbye."""
        try:
            f.page.goto("chrome://crash" if crash else "about:blank")
        except Exception:
            pass                                                    # it went down
        f.page.close(); f.page = f.ctx.new_page(); f.page.on("pageerror", lambda e: errors.append(f"phone: {e}")); f.open()
    first = f.sharp; again(False); check(first == f.sharp == 2, f"leaving early isn't taken for a fall ({first}, {f.sharp})")
    again(True); check(f.sharp == 1 and f.page.locator(".spot").count() == 5, f"the page went down with the picture: next time it's drawn with fewer dots ({f.sharp})")
    again(False); check(f.sharp == 1, f"and stays that way ({f.sharp})")
    again(True); check(f.sharp is None and not f.js("() => sterling.scene.up") and not f.page.locator("canvas").count(), "down again: it's left out")
    f.page.click("#dashB"); check(f.at("dash") and f.page.locator("#tiles .tile").count() >= 3, "and everything else works without it"); f.page.click("#dashB")
    poke(["room", True, [1.2, 1.05, 4.05]]); f.coarse(); check(f.sharp == 2, f"his room is made again: so is the picture, as good as ever ({f.sharp})")
    poke(["room", True]); f.close()
    f = Screen(b, "phone", clock=True); record = "() => JSON.parse(localStorage.getItem('sterling.picture')).open"
    was = f.js(record); f.page.clock.fast_forward(6100); check(was and not f.js(record), "one that lasts is ticked off"); f.close()


def main():
    poke(["feeds"])                                                 # any part can be run on its own
    with sync_playwright() as p:
        b = p.chromium.launch(args=["--use-gl=angle", "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
        for part in (accent, wall_views, talking, coming_and_going, private, odds, phone):
            if ONLY and part.__name__ not in ONLY:
                continue
            print(f"\n== {part.__name__.replace('_', ' ')}", flush=True)
            try:
                part(b)
            except Exception as e:
                at = [t for t in traceback.extract_tb(e.__traceback__) if t.filename.endswith("run_look.py")][-1]
                check(False, f"{part.__name__} stopped at line {at.lineno}: {str(e).splitlines()[0]}")
                for c in b.contexts:
                    for pg in c.pages:
                        pg.screenshot(path=str(SHOTS / f"look-stopped-{part.__name__}.png"))
                    c.close()
        check(not errors, f"no JavaScript errors {errors[:3]}")
        b.close()
    print(f"\n{len(failures)} FAILED" if failures else "\nALL PASSED")
    sys.exit(bool(failures))


if __name__ == "__main__":
    main()
