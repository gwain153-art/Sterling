"""Browser checks for the phone and wall, against a fake Home Assistant. Started by run.sh.

Covers: tiles only for discovered devices (all, heating missing, nothing), layout with no gaps or
overlaps, devices appearing/vanishing without a reload, tiles updated in place (a slider survives updates mid-drag,
meters glide rather than being rebuilt), and the wall's input
(pointer hiding, clickable tiles, typing to Sterling, night wake). Wall checks run at 1600x900.
All of it is true of both looks. The new one opens on Calm, so its dashboard is opened first; run_look.py checks the rest of it.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE, SCEN, SHOTS = os.environ["BASE"], Path(os.environ["SCENARIO"]), Path(os.environ["SHOTS"])
CALLS = SCEN.with_suffix(".calls")
PIN = "1234"
NEW = os.environ.get("LOOK", "new") != "classic"

LAMP = ("light.desk_lamp", {"state": "on", "attributes": {"friendly_name": "Desk lamp", "brightness": 153}})
RAD = ("climate.radiator", {"state": "heat", "attributes": {"friendly_name": "Radiator", "current_temperature": 17.0, "temperature": 20}})
POD = ("media_player.bedroom_homepod", {"state": "playing", "attributes": {"friendly_name": "Bedroom homepod", "media_title": "Blue in Green", "media_artist": "Miles Davis"}})
REMOTE = ("remote.bedroom_homepod", {"state": "on", "attributes": {"friendly_name": "Bedroom homepod"}})
KITCHEN = ("light.kitchen", {"state": "on", "attributes": {"friendly_name": "Kitchen light"}})

failures = []


def check(ok, what):
    print(("  ok   " if ok else "  FAIL ") + what)
    if not ok:
        failures.append(what)


def scenario(*devs, calendar=False):
    states = dict(devs + (KITCHEN,))
    area = [d[0] for d in devs]
    sc = {"areas": {"bedroom": area, "kitchen": [KITCHEN[0]]}, "states": states, "events": []}
    if calendar:
        sc["states"]["calendar.george"] = {"state": "off", "attributes": {"friendly_name": "George"}}
        sc["areas"]["bedroom"].append("calendar.george")
        sc["events"] = [{"summary": "Dentist", "start": {"dateTime": "2026-12-12T09:30:00+00:00"}}]
    SCEN.write_text(json.dumps(sc))


def calls():
    return [json.loads(x) for x in CALLS.read_text().splitlines()] if CALLS.exists() else []


def boxes(page, sel):
    return page.eval_on_selector_all(sel, "els => els.map(e => {const r = e.getBoundingClientRect(); return [r.x, r.y, r.width, r.height]})")


def overlaps(bs):
    for i, a in enumerate(bs):
        for b in bs[i + 1:]:
            if a[0] < b[0] + b[2] - 1 and b[0] < a[0] + a[2] - 1 and a[1] < b[1] + b[3] - 1 and b[1] < a[1] + a[3] - 1:
                return True
    return False


def settle(page):
    """Waits for tiles and panels to finish gliding in, so they're measured where they end up."""
    page.evaluate("Promise.all(document.getAnimations().filter(a => a.effect.getTiming().iterations !== Infinity).map(a => a.finished.catch(() => 0)))")


def dashboard(page):
    """Everything at once: what the old look always shows, and one press away in the new one."""
    if NEW:
        page.wait_for_function("() => document.querySelector('#bigTime').textContent !== '--:--'")
        page.click("#dashB") if "/phone" in page.url else page.keyboard.press("ArrowUp")
        expect(page.locator("#dash")).to_be_visible()


def check_phone(page, names, absent, label):
    expect(page.locator("#tiles .tile")).to_have_count(len(names) + (0 if label == "nothing" else 1), timeout=8000)  # + calendar
    tiles = page.locator("#tiles .tile small").all_inner_texts()
    body = page.inner_text("body")
    check(all(n.lower() in " ".join(tiles).lower() for n in names), f"phone [{label}]: tiles for {names} (shown: {tiles})")
    check("Not set up" not in body, f"phone [{label}]: no 'Not set up' text")
    for a in absent:
        check(a not in body, f"phone [{label}]: '{a}' appears nowhere on the page")
    settle(page)
    bs = boxes(page, "#tiles .tile")
    check(not overlaps(bs), f"phone [{label}]: tiles don't overlap")
    if bs:
        wide, gap = page.eval_on_selector("#tiles", "e => {const c = getComputedStyle(e), px = parseFloat; return [e.clientWidth - px(c.paddingLeft) - px(c.paddingRight), px(c.columnGap)]}")
        rows = {}
        for b in bs:
            rows.setdefault(round(b[1]), []).append(b)
        full = all(abs(sum(b[2] for b in r) + gap * (len(r) - 1) - wide) < 3 for r in rows.values())
        check(full, f"phone [{label}]: every tile row is filled edge to edge (no empty gap)")


def check_wall(page, names, absent, label):
    expect(page.locator("#devs .tile")).to_have_count(len(names), timeout=8000)
    body = page.inner_text("body")
    keys = page.locator("#devs .tile .k").evaluate_all(
        "els => els.map(e => [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join('').trim())")
    check(keys == names, f"wall [{label}]: device tiles are exactly {names}")
    check("Not set up" not in body, f"wall [{label}]: no 'Not set up' text")
    for a in absent:
        check(a not in body, f"wall [{label}]: '{a}' appears nowhere on the wall")
    settle(page)
    bs = boxes(page, "#devs .tile, .col.left > *:not([hidden]), #orb")
    check(not overlaps(boxes(page, "#devs .tile")), f"wall [{label}]: device tiles don't overlap")
    inside = all(b[0] >= 0 and b[1] >= 0 and b[0] + b[2] <= 1600 and b[1] + b[3] <= 900 for b in bs)
    check(inside, f"wall [{label}]: everything fits on the 1600x900 screen")


def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--use-gl=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist"])
        phone_ctx = browser.new_context(**p.devices["iPhone 13"])
        phone_ctx.add_init_script(f"localStorage.setItem('sterling.pin', '{PIN}')")
        wall_ctx = browser.new_context(viewport={"width": 1600, "height": 900})
        wall_ctx.add_init_script(f"localStorage.setItem('sterling.pin', '{PIN}')")
        errors = []

        # ---------- Part 2: hide what isn't connected ----------
        cases = [
            ("all", (LAMP, RAD, POD, REMOTE), ["Desk lamp", "Radiator", "Bedroom homepod"], ["Kitchen light", "Not set up"]),
            ("no-heating", (LAMP, POD, REMOTE), ["Desk lamp", "Bedroom homepod"], ["Radiator", "Kitchen light"]),
            ("nothing", (), [], ["Desk lamp", "Radiator", "Bedroom homepod", "Kitchen light"]),
            ("all-again", (LAMP, RAD, POD, REMOTE), ["Desk lamp", "Radiator", "Bedroom homepod"], ["Kitchen light"]),
        ]
        scenario(*cases[0][1], calendar=True)
        time.sleep(2)
        phone, wall = phone_ctx.new_page(), wall_ctx.new_page()
        for pg in (phone, wall):
            pg.on("pageerror", lambda e: errors.append(str(e)))
        phone.goto(BASE + "/phone"); wall.goto(BASE + "/wall")
        dashboard(phone); dashboard(wall)
        for label, devs, names, absent in cases:
            print(f"\n== {label}")
            scenario(*devs, calendar=label != "nothing")  # changed live: no reload, no restart
            check_phone(phone, names, absent, label)
            check_wall(wall, names, absent, label)
            time.sleep(1.5)  # let the orb settle for the screenshot
            phone.screenshot(path=str(SHOTS / f"phone-{label}.png"))
            wall.screenshot(path=str(SHOTS / f"wall-{label}.png"))
        check(phone.evaluate("performance.getEntriesByType('navigation').length") == 1, "pages were never reloaded while devices changed")

        # ---------- Part 3: tiles are updated in place, never rebuilt ----------
        # Every state push used to rebuild the tiles, which dropped a volume slider mid-drag ("sliders break randomly").
        print("\n== in place")
        scenario(LAMP, RAD, POD, REMOTE, calendar=True)
        expect(wall.locator("#devs .tile .slider")).to_have_count(1, timeout=8000)
        for pg in (phone, wall):
            pg.evaluate("document.querySelectorAll('.tile .slider, .tile .meter .fill').forEach(e => e.__mark = 1)")
        dim = ("light.desk_lamp", {"state": "on", "attributes": {"friendly_name": "Desk lamp", "brightness": 51}})
        sl = wall.locator("#devs .tile .slider").bounding_box()
        CALLS.unlink(missing_ok=True)
        wall.mouse.move(sl["x"] + 10, sl["y"] + sl["height"] / 2)
        wall.mouse.down()
        wall.mouse.move(sl["x"] + sl["width"] * 0.3, sl["y"] + sl["height"] / 2, steps=4)
        scenario(dim, RAD, POD, REMOTE, calendar=True)   # the room changes while the slider is held
        expect(wall.locator("#devs .tile", has_text="Desk lamp").locator(".v")).to_have_text("On · 20%", timeout=8000)
        check(True, "the lamp tile updates while the music slider is being dragged")
        check(wall.evaluate("document.querySelector('#devs .tile .slider').__mark === 1"), "the slider being dragged is still the same one")
        check(wall.evaluate("document.querySelector('#devs .tile .slider').classList.contains('drag')"), "and it is still mid-drag")
        wall.mouse.move(sl["x"] + sl["width"] * 0.6, sl["y"] + sl["height"] / 2, steps=4)
        wall.mouse.up()
        time.sleep(1)
        vol = [c for c in calls() if c[:2] == ["media_player", "volume_set"]]
        check(bool(vol), f"letting go sets the music volume ({calls()})")
        for name, pg in (("phone", phone), ("wall", wall)):
            kept = pg.evaluate("[...document.querySelectorAll('.tile .meter .fill')].some(e => e.__mark === 1)")
            check(kept, f"{name}: the lamp's meter is the same element after the change, so it glides to 20%")
        CALLS.unlink(missing_ok=True)
        phone.locator("#tiles .tile", has_text="Bedroom homepod").locator("small").click()
        time.sleep(1)
        check(["media_player", "media_pause", "media_player.bedroom_homepod"] in calls(), f"tapping the HomePod tile pauses it ({calls()})")

        # ---------- Part 4: wall input at 1600x900 ----------
        print("\n== wall input")
        scenario(LAMP, RAD, POD, REMOTE, calendar=True)
        wall.close()
        wall = wall_ctx.new_page()
        wall.on("pageerror", lambda e: errors.append(str(e)))
        wall.clock.install()
        wall.goto(BASE + "/wall")
        dashboard(wall)
        wall.add_style_tag(content="#stage{transition:none!important}")  # read the final dim level, not mid-fade
        expect(wall.locator("#devs .tile")).to_have_count(3, timeout=8000)
        cursor = lambda: wall.evaluate("getComputedStyle(document.querySelector('#devs .tile')).cursor")
        check(wall.evaluate("getComputedStyle(document.body).cursor") == "none", "pointer hidden at start")
        wall.mouse.move(800, 450); wall.mouse.move(810, 460)
        check(wall.evaluate("getComputedStyle(document.body).cursor") == "default" and cursor() == "pointer", "pointer shows when the mouse moves")
        wall.clock.fast_forward(3500)
        check(wall.evaluate("getComputedStyle(document.body).cursor") == "none", "pointer hides again after 3 s idle")

        CALLS.unlink(missing_ok=True)
        wall.locator("#devs .tile", has_text="Desk lamp").click()
        expect(wall.locator("#devs .tile", has_text="Desk lamp").locator(".v")).to_have_text("Off", timeout=6000)
        check(["light", "turn_off", "light.desk_lamp"] in calls(), "clicking the lamp tile on the wall turns it off")
        wall.locator("#devs .tile", has_text="Radiator").click()
        expect(wall.locator("#devs .tile", has_text="Radiator").locator(".sub")).to_have_text("set to 21°", timeout=6000)
        check(["climate", "set_temperature", "climate.radiator"] in calls(), "clicking the radiator tile turns it up, as on the phone")

        check(wall.locator("#ask").is_hidden(), "no text box until you type")
        wall.keyboard.press("l")
        check(wall.locator("#ask").is_visible() and wall.input_value("#askIn") == "l", "typing opens the box with that letter")
        wall.keyboard.type("ights on")
        wall.keyboard.press("Enter")
        expect(wall.locator("#reply")).to_have_text(re.compile(r"Desk lamp on\.$"), timeout=6000)
        check(wall.locator("#ask").is_hidden(), "Enter sends to Sterling as the wall, and the reply shows on the wall")
        check(wall.locator("#said").inner_text() == '"lights on"', "the question shows on the wall too")
        wall.keyboard.press("x")
        check(wall.locator("#ask").is_visible(), "box opens again")
        wall.keyboard.press("Escape")
        check(wall.locator("#ask").is_hidden(), "Esc hides the box")
        wall.keyboard.press("y")
        wall.clock.fast_forward(21000)
        check(wall.locator("#ask").is_hidden(), "the box hides by itself after 20 s idle")

        wall.evaluate(f"""new Promise(ok => {{ const w = new WebSocket(`ws://${{location.host}}/ws?device=phone&token={PIN}`);
            w.onmessage = e => {{ if (JSON.parse(e.data).t === 'auth') {{ w.send(JSON.stringify({{t: 'night', on: true}})); setTimeout(ok, 300); }} }}; }})""")
        expect(wall.locator("#stage")).to_have_class(re.compile(r"\bnight\b"), timeout=5000)
        wall.clock.fast_forward(61000)
        filt = lambda: wall.evaluate("getComputedStyle(document.getElementById('stage')).filter")
        check("brightness(0.32)" in filt(), f"night mode dims the screen ({filt()})")
        wall.screenshot(path=str(SHOTS / "wall-night-dim.png"))
        wall.mouse.move(300, 300)
        check(filt() == "none", "mouse move at night brightens the screen")
        wall.clock.fast_forward(30000)
        check(filt() == "none", "still bright after 30 s")
        wall.clock.fast_forward(31000)
        check("brightness(0.32)" in filt(), "dims again after 60 s")
        wall.mouse.down(); wall.mouse.up()
        check(filt() == "none", "a click wakes it too, even on a volume slider")
        wall.clock.fast_forward(61000)
        wall.keyboard.press("Shift")
        check(filt() == "none", "a key wakes it too")
        wall.screenshot(path=str(SHOTS / "wall-night-awake.png"))

        check(not errors, f"no JavaScript errors ({errors[:3]})")
        browser.close()
    print(f"\n{'ALL PASSED' if not failures else f'{len(failures)} FAILED'}")
    sys.exit(1 if failures else 0)


main()
