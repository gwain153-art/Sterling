"""Browser checks for chatting on the phone and the wall (see chat_core.py). Started by run_chat.sh."""
import os
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE, SHOTS = os.environ["BASE"], Path(os.environ["SHOTS"])
failures = []


def check(ok, what):
    print(("  ok   " if ok else "  FAIL ") + what, flush=True)
    if not ok:
        failures.append(what)


def soon(loc, what, ms=8000):
    try:
        expect(loc).to_be_visible(timeout=ms); check(True, what)
    except AssertionError:
        check(False, what)


def talk(page, box, log, me, st, stop, name):
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.fill(box, "find my trials"); page.press(box, "Enter")
    soon(page.locator(f"{log} .steps .now"), f"{name}: shows it's working")
    soon(page.locator(f"{log} .steps", has_text="Checking reminders"), f"{name}: names the step")
    check(page.locator(stop).is_visible(), f"{name}: Stop appears while it works")
    page.screenshot(path=str(SHOTS / f"chat-{name}-working.png"))
    page.fill(box, "and prime"); page.press(box, "Enter")
    soon(page.locator(f"{log} {me}", has_text="and prime"), f"{name}: what he adds shows at once", 1000)
    soon(page.locator(f"{log} table"), f"{name}: a table is drawn")
    expect(page.locator(stop)).to_be_hidden(timeout=15000)
    last = page.locator(f"{log} {st}").last
    check("And noted." in last.inner_text(), f"{name}: the reply takes in what he added")
    check("`" not in page.locator(log).inner_text(), f"{name}: adding something doesn't cut a sentence in half")
    check(last.locator("li").count() == 2 and last.locator("b").first.inner_text() == "Found it." and "**" not in last.inner_text(), f"{name}: bold and lists are drawn")
    check(page.locator(f"{log} img").count() == 0 and page.evaluate("window.hacked") is None, f"{name}: HTML in a reply stays text")
    check(page.locator(f"{log} a[href^='javascript']").count() == 0, f"{name}: no script links")
    page.screenshot(path=str(SHOTS / f"chat-{name}-done.png"))
    page.fill(box, "line one"); page.press(box, "Shift+Enter"); page.type(box, "line two")
    check(page.input_value(box) == "line one\nline two", f"{name}: Shift+Enter starts a new line")
    page.fill(box, "tell me a long story"); page.press(box, "Enter")
    soon(page.locator(f"{log} {st}.live", has_text="word word word"), f"{name}: the reply grows as it's written")
    page.fill(box, "lights off"); page.press(box, "Enter")
    soon(page.locator(f"{log} {st}", has_text="Demo lamp off"), f"{name}: a light command doesn't wait for the story", 1500)
    page.click(stop)
    soon(page.locator(f"{log} {st}", has_text="(Stopped.)"), f"{name}: Stop ends it, keeping what was written", 2000)
    expect(page.locator(stop)).to_be_hidden(timeout=3000)
    page.fill(box, "hi"); page.press(box, "Enter")
    soon(page.locator(f"{log} {st}", has_text="Hello there."), f"{name}: the chat carries on after a stop")
    over = page.evaluate("document.documentElement.scrollWidth > innerWidth + 1")
    check(not over, f"{name}: nothing runs off the side")
    page.screenshot(path=str(SHOTS / f"chat-{name}-stopped.png"))
    check(not errors, f"{name}: no page errors {errors}")


with sync_playwright() as p:
    b = p.chromium.launch()
    phone = b.new_context(viewport={"width": 390, "height": 844}, has_touch=True).new_page()
    phone.goto(BASE + "/phone"); phone.wait_for_timeout(800)
    phone.click("#chatBtn")
    talk(phone, "#inp", "#chat", ".me", ".st", "#stop", "phone")
    phone.click("#ctitle"); phone.wait_for_timeout(500)
    phone.screenshot(path=str(SHOTS / "chat-phone-list.png"))
    wall = b.new_context(viewport={"width": 1600, "height": 900}).new_page()
    wall.goto(BASE + "/wall"); wall.wait_for_timeout(800)
    if os.environ.get("LOOK", "new") != "classic":
        wall.keyboard.press("ArrowUp")                                               # the button is on its dashboard
    wall.click("#chatsB"); wall.click("#cNew"); wall.wait_for_timeout(400)
    talk(wall, "#cIn", "#cLog", ".me", ".st", "#cStop", "wall")
    b.close()
print(f"\n{len(failures)} failed" if failures else "\nall passed")
sys.exit(bool(failures))
