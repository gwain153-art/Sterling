"""The browser's rules: what waits for George's tap, and what may never be opened or typed."""
import pytest

from helpers import settings
from sterling import browser as b
from sterling.actions import Actions
from sterling.browser import BrowserError, check_url, describe, fingerprint, needs_yes
from sterling.home import FakeHome
from sterling.memory import Memory


def item(kind, name, **k): return {"ref": 1, "kind": kind, "name": name, "submits": False, **k}


@pytest.mark.parametrize("it", [
    item("button", "Submit"), item("button", "Save and continue"), item("button", "Buy now"), item("button", "Delete entry"),
    item("button", "Log hours"), item("button", "Continue"), item("button", ""), item("link", "Delete"), item("link", ""),
    item("button", "Cancel subscription"), item("button", "Next", submits=True), item("button", "Add", submits=True),
    item("button", "Add to basket"), item("button", "Open account"), item("tab", "Delete all"), item("button", "Sign off")])
def test_waits_for_george(it): assert needs_yes(it)


@pytest.mark.parametrize("it", [
    item("link", "Timesheets"), item("button", "Next"), item("button", "Add entry"), item("button", "Back"), item("button", "Menu"),
    item("button", "Search", submits=True), item("tab", "Hours"), item("checkbox", "I agree", value=""), item("button", "Close")])
def test_just_moves_around(it): assert not needs_yes(it)


@pytest.mark.parametrize("url", [
    "http://localhost:8000/wall", "127.0.0.1.", "file:///etc/passwd", "javascript:alert(1)", "http://homeassistant.local:8123",
    "http://router", "https://sterling.tail1234.ts.net", "http://user:pw@example.com", "chrome://settings", "data:text/html,x", ""])
async def test_never_opened(url):
    with pytest.raises(BrowserError):
        await b.allowed(url)


@pytest.mark.parametrize("url", ["http://192.168.1.1/", "http://127.0.0.1:8123", "http://[::1]/", "http://100.100.1.2:8000", "http://0x7f.1/"])
async def test_home_network_addresses_are_refused(url):
    with pytest.raises(BrowserError, match="home network"):
        await b.allowed(url)


def test_plain_addresses_get_https():
    assert check_url("live.onefile.co.uk") == "https://live.onefile.co.uk"


def test_private_fields_are_never_shown():
    s = item("text", "Password", value="", secret=True)
    assert "George fills this in" in describe(s) and b.form_state([s]) == []


def test_fingerprint_changes_with_the_form():
    btn, f = item("button", "Submit"), lambda v: item("text", "Hours", value=v)
    one = fingerprint("https://a.com/x", [f("2"), btn], btn)
    assert one == fingerprint("https://a.com/x", [f("2"), btn], btn)
    assert one != fingerprint("https://a.com/x", [f("20"), btn], btn) and one != fingerprint("https://b.com/x", [f("2"), btn], btn)


async def test_a_submit_becomes_an_approval(tmp_path):
    s = settings(data_dir=tmp_path)
    a = Actions(FakeHome(s), Memory(tmp_path / "s.db"), s)
    done = []

    class Fake:
        async def click(self, ref, label, enter=False):
            return "", {"url": "https://onefile.co.uk/log", "site": "onefile.co.uk", "page": "Log hours", "label": "Submit", "kind": "button",
                        "enter": False, "print": "abc", "fields": "Hours: 2"}
        async def approved(self, act):
            done.append(act["print"])
            return "Done."
    a.browser = Fake()
    r = await a.browse("click", ref=1, label="Submit")
    assert "Not clicked yet" in r.reply and not done
    ap = a.mem.approvals()[0]
    assert "Submit" in ap["title"] and "Hours: 2" in ap["detail"]
    await a.run_approved(a.mem.resolve_approval(ap["id"], True)["action"])
    assert done == ["abc"]


async def test_a_page_that_never_answers_cant_hold_sterling_up(monkeypatch):
    """Every browser action has an overall limit (a page restored from Chrome's cache once hung one for good)."""
    import asyncio
    from types import SimpleNamespace
    import playwright.async_api as pw

    class Stuck:
        chromium = SimpleNamespace(connect_over_cdp=lambda *a, **k: asyncio.sleep(3600))
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

    class H:
        available = True
        async def ask(self, *a, **k): return {"ok": True}
    monkeypatch.setattr(pw, "async_playwright", Stuck)
    monkeypatch.setattr(b, "WHOLE_ACTION", 0.1)
    x = b.Browser(H(), "")
    with pytest.raises(BrowserError, match="too long"):
        await asyncio.wait_for(x.look(), 5)
    assert not x.lock.locked()
