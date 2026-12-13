"""Browser checks for the phone and wall, against a fake Home Assistant. Started by run.sh.

Covers: tiles only for discovered devices (all, heating missing, nothing), layout with no gaps or
overlaps, devices appearing/vanishing without a reload, generated chips, and the wall's input
(pointer hiding, clickable tiles, typing to Sterling, night wake). Wall checks run at 1600x900.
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


def check_phone(page, names, absent, label):
    expect(page.locator("#tiles .tile")).to_have_count(len(names) + (0 if label == "nothing" else 1), timeout=8000)  # + calendar
    tiles = page.locator("#tiles .tile small").all_inner_texts()
    body = page.inner_text("body")
    check(all(n in " ".join(tiles) for n in names), f"phone [{label}]: tiles for {names}")
    check("Not set up" not in body, f"phone [{label}]: no 'Not set up' text")
    for a in absent:
        check(a not in body, f"phone [{label}]: '{a}' appears nowhere on the page")
    bs = boxes(page, "#tiles .tile")
    check(not overlaps(bs), f"phone [{label}]: tiles don't overlap")
    if bs:
        grid = page.eval_on_selector("#tiles", "e => {const r = e.getBoundingClientRect(); return [r.x, r.width]}")
        rows = {}
        for b in bs:
            rows.setdefault(round(b[1]), []).append(b)
        full = all(abs(sum(b[2] for b in r) + 10 * (len(r) - 1) - (grid[1] - 32)) < 3 for r in rows.values())
        check(full, f"phone [{label}]: every tile row is filled edge to edge (no empty gap)")
    chips = page.locator("#sugg button").all_inner_texts()
    check(len(chips) >= 2, f"phone [{label}]: has suggestion chips {chips}")
    for a in absent:
        check(all(a not in c for c in chips), f"phone [{label}]: no chip mentions '{a}'")
    return chips


def check_wall(page, names, absent, label):
    expect(page.locator("#devs .tile")).to_have_count(len(names), timeout=8000)
    body = page.inner_text("body")
    keys = page.locator("#devs .tile .k").evaluate_all(
        "els => els.map(e => [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.textContent).join('').trim())")
    check(keys == names, f"wall [{label}]: device tiles are exactly {names}")
    check("Not set up" not in body, f"wall [{label}]: no 'Not set up' text")
    for a in absent:
        check(a not in body, f"wall [{label}]: '{a}' appears nowhere on the wall")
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
        for label, devs, names, absent in cases:
            print(f"\n== {label}")
            scenario(*devs, calendar=label != "nothing")  # changed live: no reload, no restart
            check_phone(phone, names, absent, label)
            check_wall(wall, names, absent, label)
            time.sleep(1.5)  # let the orb settle for the screenshot
            phone.screenshot(path=str(SHOTS / f"phone-{label}.png"))
            wall.screenshot(path=str(SHOTS / f"wall-{label}.png"))
        check(phone.evaluate("performance.getEntriesByType('navigation').length") == 1, "pages were never reloaded while devices changed")

        # ---------- Part 3: chips ----------
        print("\n== chips")
        chips = phone.locator("#sugg button").all_inner_texts()
        check(any("Bedroom homepod" in c for c in chips), f"chips follow the music state: {chips}")
        CALLS.unlink(missing_ok=True)
        phone.locator("#sugg button", has_text="Pause Bedroom homepod").click()
        expect(phone.locator("#sugg button", has_text="Play on Bedroom homepod")).to_be_visible(timeout=6000)
        check(["media_player", "media_pause", "media_player.bedroom_homepod"] in calls(), "'Pause' chip paused the HomePod")
        phone.locator("#sugg button", has_text="Remind me").click()
        check(phone.input_value("#inp") == "Remind me to ", "'Remind me…' chip fills the message box")
        # Reminders are Claude's job now (no fixed phrase), and these tests have no Claude: save one directly,
        # then any command makes the phones refresh their chips.
        import sqlite3
        db = sqlite3.connect(str(SCEN.parent / "data" / "sterling.db"))
        db.execute("insert into reminders(ts,text,due) values(?,?,?)", (time.time(), "stretch", time.time() + 1200)); db.commit(); db.close()
        phone.fill("#inp", "pause"); phone.press("#inp", "Enter")
        expect(phone.locator("#sugg button", has_text="Reminder: stretch")).to_be_visible(timeout=6000)
        check(True, "a reminder due soon becomes a chip")
        phone.click("#back")
        scenario(calendar=False)
        expect(phone.locator("#tiles")).to_be_hidden(timeout=8000)
        expect(phone.locator("#sugg button", has_text="Bedroom homepod")).to_have_count(0, timeout=8000)
        chips0 = phone.locator("#sugg button").all_inner_texts()
        named = [c for c in chips0 if any(n in c for n in ("Desk lamp", "Radiator", "homepod", "Kitchen"))]
        check(not named and any("Remind" in c for c in chips0) and any("Ask Sterling" in c for c in chips0),
              f"zero devices still gives sensible chips, none naming a device: {chips0}")
        phone.screenshot(path=str(SHOTS / "phone-chips-zero-devices.png"))

        # ---------- Part 4: wall input at 1600x900 ----------
        print("\n== wall input")
        scenario(LAMP, RAD, POD, REMOTE, calendar=True)
        wall.close()
        wall = wall_ctx.new_page()
        wall.on("pageerror", lambda e: errors.append(str(e)))
        wall.clock.install()
        wall.goto(BASE + "/wall")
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
        check(filt() == "none", "a click wakes it too")
        wall.clock.fast_forward(61000)
        wall.keyboard.press("Shift")
        check(filt() == "none", "a key wakes it too")
        wall.screenshot(path=str(SHOTS / "wall-night-awake.png"))

        check(not errors, f"no JavaScript errors ({errors[:3]})")
        browser.close()
    print(f"\n{'ALL PASSED' if not failures else f'{len(failures)} FAILED'}")
    sys.exit(1 if failures else 0)


main()
