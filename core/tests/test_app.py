from fastapi.testclient import TestClient
from sterling.main import create_app
from sterling.memory import Memory
from helpers import settings

def test_pin_required_off_box_and_pages_served():
    app = create_app(settings(pin="4321"), memory=Memory(":memory:"), background=False)
    c = TestClient(app)  # TestClient's host is "testclient", i.e. not local
    h = c.get("/api/health").json()
    assert h["demo"] is True and h["version"] and h["devices"] == ["Demo lamp", "Demo radiator", "Demo speaker"]
    assert c.get("/s/wall/wall.js").headers["cache-control"] == "no-cache"
    assert c.get("/wall").status_code == 200 and c.get("/phone").status_code == 200
    with c.websocket_connect("/ws?device=phone&token=nope") as ws:
        assert ws.receive_json() == {"t": "auth", "ok": False}
    with c.websocket_connect("/ws?device=phone&token=4321") as ws:
        assert ws.receive_json() == {"t": "auth", "ok": True}
        assert ws.receive_json()["t"] == "state"
        assert ws.receive_json()["t"] == "history"
        assert [ws.receive_json()["t"] for _ in range(2)] == ["memory", "chats"]
        ws.send_json({"t": "say", "text": "lights off"})
        seen = [ws.receive_json() for _ in range(4)]
        assert any(m.get("text") == "Demo lamp off." for m in seen)

def test_volume_sliders_cannot_get_stuck_mid_drag():
    """A drag must end however the touch ends, or the slider ignores every update until the wall is reloaded."""
    app = create_app(settings(pin="", look="classic"), memory=Memory(":memory:"), background=False)
    js = TestClient(app).get("/s/classic/shared/fmt.js").text
    drag = js[js.index('box.addEventListener("pointerdown"'):js.index("let keyTimer")]
    assert 'addEventListener("pointerup", up)' in drag and 'removeEventListener("pointerup", up)' in drag
    assert 'sl.addEventListener("lostpointercapture", up)' in drag   # the browser dropping the touch
    assert "ev.pointerId === id" in drag                              # only the finger that started it
    assert "drags.get(sl)?.end(false)" in drag                        # a new touch clears an unfinished drag
    assert "DRAG_STALE_MS) drag.end(false)" in js                     # and so does time, as a backstop
    assert ".slider.drag" not in js                                   # updates skip only a live drag

def test_skip_button_is_in_the_soundbar_tile_not_by_the_music_slider():
    c = TestClient(create_app(settings(pin="", look="classic"), memory=Memory(":memory:"), background=False))
    fmt = c.get("/s/classic/shared/fmt.js").text
    assert 'class="skip"' in fmt and "d.id === s.volume.music" in fmt   # only on the speaker the slider controls
    assert ".skip" not in fmt[fmt.index("export function bindVolume"):]  # gone from the volume rows
    for page, js in (("/wall", "/s/classic/wall/wall.js"), ("/phone", "/s/classic/phone/phone.js")):
        assert "skip" not in c.get(page).text.lower()
        src = c.get(js).text
        assert "isMusic(s, d)" in src and "SKIP" in src                # drawn in the Soundbar's tile
        assert 'e.target.closest(".skip")' in src and 'link.send({t: "skip"})' in src   # same action as before
        assert 'skipOnce(() => link.send({t: "skip"}))' in src         # locked briefly after each press
    assert "export function skipOnce" in fmt and "SKIP_LOCK_MS" in fmt

def test_music_slider_is_in_the_soundbar_tile_on_wall_and_phone():
    c = TestClient(create_app(settings(pin="", look="classic"), memory=Memory(":memory:"), background=False))
    fmt = c.get("/s/classic/shared/fmt.js").text
    row = fmt[fmt.index("export const MUSIC_ROW"):fmt.index("// One press, one song")]
    assert 'data-which="music"' in row and 'role="slider"' in row and 'aria-label="Music volume"' in row
    assert 'data-nudge="volume_down"' in row and 'data-nudge="volume_up"' in row       # the down and up buttons
    assert 'send({t: "device", id: t.dataset.id, action: n.dataset.nudge})' in fmt     # the tile's own volume_up/down
    assert "holds[which]" in fmt and "row.dataset.held" not in fmt   # the value just set survives a redraw
    assert 'which !== "music"' in fmt                                # shows even before the speaker reports a volume
    assert 'hasAttribute("data-which")) return' in fmt               # patch() leaves a volume row to renderVolume
    for page, js, box in (("/wall", "/s/classic/wall/wall.js", "devs"), ("/phone", "/s/classic/phone/phone.js", "tiles")):
        html, src = c.get(page).text, c.get(js).text
        assert 'data-which="music"' not in html and 'data-which="voice"' in html   # voice stays in its panel
        assert "MUSIC_ROW" in src and "isMusic(s, d)" in src and "SKIP" in src     # slider and skip, in the same tile
        assert f'bindVolume($("{box}")' in src and "renderVolume(" in src
        assert "patch(box," in src and "box.innerHTML" not in src      # tiles change in place: a slider is never pulled from under a finger
        assert 'e.target.closest(".vrow")) return' in src              # dragging doesn't also play/pause the tile
    for css in ("/s/classic/wall/wall.css", "/s/classic/phone/phone.css"):
        s = c.get(css).text
        assert ".nudge{" in s and "background:#000;border:1px solid #fff" in s[s.index(".nudge{"):]   # Mono black and white
        assert ".vrow>span:not([class])" in s                          # label width doesn't squash the slider
    assert ".tile.music,.tile.wide{grid-column:1/-1}" in c.get("/s/classic/phone/phone.css").text


def test_weather_on_wall_and_phone_and_the_zoomed_out_wall_keeps_touch_targets_big():
    import re
    c = TestClient(create_app(settings(pin="", look="classic"), memory=Memory(":memory:"), background=False))
    fmt = c.get("/s/classic/shared/fmt.js").text
    assert "export const wxCond" in fmt and "export const wxDay" in fmt and "export const wxTemps" in fmt
    wall, phone = c.get("/wall").text, c.get("/phone").text
    assert 'id="w-wx"' in wall and 'id="fc"' in wall and 'id="wx"' not in wall   # a Weather panel, not the old line
    assert 'id="weather"' in phone and 'id="closeWeather"' in phone
    assert "s.forecast" in c.get("/s/classic/wall/wall.js").text
    pjs = c.get("/s/classic/phone/phone.js").text
    assert "s.forecast" in pjs and 'data-wx="1"' in pjs and "t.dataset.wx" in pjs
    css = c.get("/s/classic/wall/wall.css").text
    px = lambda sel, prop: int(re.search(re.escape(sel) + r"\{[^}]*?" + prop + r":(\d+)px", css).group(1))
    assert px(".slider", "height") >= 48 and px(".skip", "height") >= 40   # still easy to hit
    assert px(".time", "font-size") < 118 and px(".v", "font-size") < 34   # smaller than before


def test_wall_goes_dark_while_george_is_out():
    c = TestClient(create_app(settings(pin=""), memory=Memory(":memory:"), background=False))
    js, css = c.get("/s/wall/wall.js").text, c.get("/s/wall/wall.css").text
    assert 'toggle("away", !!s.screen_away)' in js and "if (!last?.screen_away) wake()" in js
    assert "#stage.away{filter:grayscale(1) brightness(.1)}" in css and "#stage.away.awake{filter:none}" in css


def test_wall_needs_pin_when_not_on_the_box():
    app = create_app(settings(pin="4321"), memory=Memory(":memory:"), background=False)
    with TestClient(app).websocket_connect("/ws?device=wall") as ws:
        assert ws.receive_json() == {"t": "auth", "ok": False}

def test_no_pin_means_open():
    app = create_app(settings(pin=""), memory=Memory(":memory:"), background=False)
    with TestClient(app).websocket_connect("/ws?device=phone") as ws:
        assert ws.receive_json() == {"t": "auth", "ok": True}

def test_voice_needs_pin_when_not_on_the_box_and_unknown_devices_are_refused():
    app = create_app(settings(pin="4321"), memory=Memory(":memory:"), background=False)
    c = TestClient(app)
    with c.websocket_connect("/ws?device=voice") as ws:  # TestClient isn't a local address
        assert ws.receive_json() == {"t": "auth", "ok": False}
    with c.websocket_connect("/ws?device=voice&token=4321") as ws:
        assert ws.receive_json() == {"t": "auth", "ok": True}

def test_a_failing_request_gets_a_reply_and_keeps_the_connection():
    app = create_app(settings(pin=""), memory=Memory(":memory:"), background=False)
    async def boom(client, msg):
        if msg.get("text") == "explode":
            raise RuntimeError("HA timed out")  # stands in for any unexpected failure
    app.state.hub.handle = boom
    with TestClient(app).websocket_connect("/ws?device=voice") as ws:
        ws.receive_json()  # auth
        assert ws.receive_json() == {"t": "mic", "muted": False}  # the Jabra mic's state
        assert ws.receive_json() == {"t": "voice_volume", "percent": 100}  # Sterling's own voice level
        assert ws.receive_json() == {"t": "journal", "on": False}  # no work journal entry being dictated
        ws.receive_json()  # state
        ws.send_json({"t": "say", "text": "explode"})
        reply = ws.receive_json()
        assert reply["text"].startswith("Sorry") and reply["speak"] is True
        assert ws.receive_json() == {"t": "mode", "mode": "idle"}
        ws.send_json({"t": "say", "text": "fine"})  # still connected

def test_wall_on_the_box_gets_in_over_ipv4_mapped_ipv6():
    """Sterling listens on "::", so the box's own wall arrives as ::ffff:127.0.0.1. Still the box, no PIN needed."""
    app = create_app(settings(pin="4321"), memory=Memory(":memory:"), background=False)
    with TestClient(app, client=("::ffff:127.0.0.1", 50000)).websocket_connect("/ws?device=wall", headers={"host": "localhost:8000"}) as ws:
        assert ws.receive_json() == {"t": "auth", "ok": True}
    with TestClient(app, client=("::ffff:192.168.1.20", 50000)).websocket_connect("/ws?device=wall") as ws:
        assert ws.receive_json() == {"t": "auth", "ok": False}

def test_dual_stack_socket_takes_ipv4_and_ipv6():
    import socket
    from sterling.serve import dual_stack_socket
    s = dual_stack_socket(0)
    s.listen()
    port = s.getsockname()[1]
    for addr in ("127.0.0.1", "::1"):
        c = socket.create_connection((addr, port), timeout=2)
        conn, _ = s.accept(); conn.close(); c.close()
    s.close()
