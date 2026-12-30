// Shared formatting for both apps.
const DAY = 86400000;

export function when(iso) {
  if (!iso) return "";
  const t = new Date(iso);
  if (isNaN(t)) return "";
  const dateOnly = !String(iso).includes("T");
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const d = new Date(t); d.setHours(0, 0, 0, 0);
  const diff = Math.round((d - today) / DAY);
  const day = diff === 0 ? "Today" : diff === 1 ? "Tomorrow" : t.toLocaleDateString("en-GB", {weekday: "short", day: "numeric", month: "short"});
  return dateOnly ? day : `${day} ${t.toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"})}`;
}

// Weather (the same on the phone and the wall): Home Assistant's daily forecast, [{date, condition, high, low, rain_mm}].
export const wxCond = (c) => {
  const t = String(c || "").replace("partlycloudy", "partly cloudy").replace("clear-night", "clear").replace(/-/g, " ");
  return t.charAt(0).toUpperCase() + t.slice(1);
};
export const wxDay = (date) => { const w = when(date); return w.length > 9 ? w.slice(0, 3) : w; };  // "Today", "Tomorrow", "Fri"
export const wxTemps = (d) => `${d.high == null ? "–" : Math.round(d.high)}° / ${d.low == null ? "–" : Math.round(d.low)}°`;
export const wxRain = (d) => (d.rain_mm ? `${Math.round(d.rain_mm * 10) / 10} mm` : "");
/** The next few hours as a small strip, [{time, temp, rain_chance, rain}]: the time, the temperature and the rain. "" if there are none. */
export const wxHours = (hours) => (hours.length ? `<ul class="hours" data-key="hours">${hours.map((h) => `<li><small>${new Date(h.time).toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"})}</small>`
  + `<b>${h.temp == null ? "–" : Math.round(h.temp)}°</b><em>${h.rain_chance != null ? `${Math.round(h.rain_chance)}%` : wxRain({rain_mm: h.rain})}</em></li>`).join("")}</ul>` : "");

// Device tiles. Every device here was discovered from Home Assistant; nothing is assumed.
export const fmtDeg = (n) => `${Math.round(n * 10) / 10}°`;
export function devText(d) {
  if (d.kind === "light") return d.on ? `On · ${d.brightness}%` : "Off";
  if (d.kind === "media") return d.playing ? (d.track || "Playing") : "Paused";
  if (d.kind === "heating") return d.current == null ? "–" : fmtDeg(d.current);
  return "";
}
// Speakers show the last command Sterling sent (e.g. "Last sent: pause, 5 min ago"), not live speaker state.
// A light that Sterling turned off because George was out says so.
export const devSub = (d) => (d.kind === "heating" && d.target != null ? `set to ${fmtDeg(d.target)}`
  : d.kind === "media" ? (d.last_sent || "") : (d.note || ""));
export const devOn = (d) => (d.kind === "light" ? d.on : d.kind === "media" ? d.playing : false);
// What a tap on a tile does (the same on the phone and the wall).
export const devAction = (d) => ({id: d.id, action: d.kind === "heating" ? "up" : "toggle"});
// What a tap on a tile does.
export const tapAction = (d) => devAction(d);
// The skip button in the Soundbar's tile (the speaker the music slider controls): the next song, the same as
// saying "next". A span, because the tile itself is already a button; the tile's click handler checks it first.
export const SKIP = `<span class="skip" role="button" aria-label="Skip to the next song">SKIP</span>`;
export const isMusic = (s, d) => !!s.volume && d.id === s.volume.music;
// The music volume slider, in the Soundbar's tile, with volume down and up either side (see bindVolume).
// Spans, because the tile itself is already a button; the tile's click handler leaves the row alone.
export const MUSIC_ROW = `<span class="vrow" data-which="music"><span class="nudge" data-nudge="volume_down" role="button" aria-label="Music volume down">−</span>`
  + `<span class="slider" role="slider" tabindex="0" aria-label="Music volume" aria-valuemin="0" aria-valuemax="100"><i class="fill"></i><i class="knob"></i></span>`
  + `<span class="nudge" data-nudge="volume_up" role="button" aria-label="Music volume up">+</span><b></b></span>`;
// One press, one song: after a press the button ignores taps for SKIP_LOCK_MS, so a double-fired touch and
// click, a bounce or impatient extra taps can't send "next" again. Sterling holds its own lock too.
const SKIP_LOCK_MS = 1500;
let skipAt = 0;
export function skipOnce(send) {
  const now = Date.now();
  if (now - skipAt < SKIP_LOCK_MS) return false;
  skipAt = now;
  send();
  return true;
}

export function statusText(link, s) {
  if (link === "offline" || link === "connecting") return "Reconnecting…";
  if (!s) return "Connecting…";
  if (s.demo) return "Demo mode";
  if (!s.room.online) return "Home Assistant offline";
  return "Room online";
}

// HUD meters: how full a device's bar is (0..1), or null when there's nothing to show.
// Lights: brightness while on. Speakers: volume. Heating: the room temperature on a 10-30° scale.
export function devLevel(d) {
  if (d.kind === "light") return d.on ? Math.max(0, Math.min(1, (d.brightness || 0) / 100)) : 0;
  if (d.kind === "media") return d.volume == null ? null : Math.max(0, Math.min(1, d.volume / 100));
  if (d.kind === "heating") return d.current == null ? null : Math.max(0, Math.min(1, (d.current - 10) / 20));
  return null;
}
// The light's colour right now, as CSS, for a small swatch (null when off or unknown).
export function devColour(d) {
  if (d.kind !== "light" || !d.on) return null;
  if (d.rgb && d.rgb.length === 3) return `rgb(${d.rgb.map((x) => Math.round(x)).join(",")})`;
  if (d.kelvin) return d.kelvin < 3500 ? "#ffd29a" : d.kelvin < 5000 ? "#fff1dc" : "#eaf4ff";
  return null;
}
// The label above a meter.
export const devMeterLabel = (d) => (d.kind === "light" ? "Brightness" : d.kind === "media" ? "Volume" : d.kind === "heating" ? "Room" : "");

// The two volume sliders (the same on the phone and the wall): the music, in the Soundbar's tile, and
// Sterling's own voice, in the Volume panel. Each row is [data-which] holding a .slider and a <b> for the number.
// Drag or tap anywhere on the bar; the value is sent once, when let go. Updates never move a slider being
// dragged (and the tiles aren't redrawn under one, see midDrag), and for a few seconds after a change the
// slider keeps George's value, so it doesn't jump back while the speaker catches up.
// A drag ends however the touch ends: lifted (on or off the bar), cancelled, or dropped by the browser
// (lostpointercapture, e.g. when the row is hidden mid-drag). As a backstop, a drag with no touch for
// DRAG_STALE_MS is let go, so a lost event can never leave a slider stuck until the screen is reloaded.
const HOLD_MS = 8000, DRAG_STALE_MS = 10000;
const drags = new WeakMap();  // slider -> {end, at} while it's being dragged
const holds = {};  // which -> {mine, until}: kept here, not on the row, so it survives the tile being redrawn
function showVol(row, v) {
  const sl = row.querySelector(".slider");
  if (v == null) {  // the speaker hasn't reported a volume (yet): the slider still sets one
    sl.style.setProperty("--v", 0);
    sl.removeAttribute("aria-valuenow");
    row.querySelector("b").textContent = "–";
    return null;
  }
  v = Math.round(Math.max(0, Math.min(100, v)));
  sl.style.setProperty("--v", v);
  sl.setAttribute("aria-valuenow", v);
  row.querySelector("b").textContent = `${v}%`;
  return v;
}
/** True while a slider in box is being dragged: don't redraw it then. Lets go of any drag gone stale. */
export function midDrag(box) {
  let live = false;
  box.querySelectorAll(".slider").forEach((sl) => {
    const drag = drags.get(sl);
    if (drag && Date.now() - drag.at > DRAG_STALE_MS) drag.end(false);  // a drag the browser never finished
    else if (drag) live = true;
  });
  return live;
}
/** Shows the current volumes in box's rows. True if any row is showing. */
export function renderVolume(box, s) {
  const v = s.volume || {}, d = s.room.devices.find((x) => x.id === v.music);
  const vals = {music: d && d.volume != null ? d.volume : null, voice: v.voice ?? null};
  midDrag(box);
  let shown = false;
  box.querySelectorAll("[data-which]").forEach((row) => {
    const which = row.dataset.which, val = vals[which];
    row.hidden = val == null && which !== "music";  // the music row is only ever in the Soundbar's tile
    shown ||= !row.hidden;
    if (row.hidden || drags.has(row.querySelector(".slider"))) return;
    const h = holds[which];
    if (h && h.until > Date.now() && (val == null || Math.abs(val - h.mine) > 1)) {  // the speaker hasn't caught up yet
      row.classList.add("held");
      showVol(row, h.mine);
      return;
    }
    delete holds[which];
    row.classList.remove("held");
    showVol(row, val);
  });
  return shown;
}
export function bindVolume(box, send) {
  const hold = (row, v) => { holds[row.dataset.which] = {mine: v, until: Date.now() + HOLD_MS}; };
  const commit = (row, v) => {
    hold(row, v);
    row.classList.add("held");
    send({t: "volume", which: row.dataset.which, percent: v});
  };
  // Volume down and up beside the music slider: the same as the speaker's own buttons, or saying "volume up".
  box.addEventListener("click", (e) => {
    const n = e.target.closest("[data-nudge]"), t = n && n.closest("[data-id]");
    if (!t) return;
    delete holds[n.closest("[data-which]").dataset.which];  // follow the speaker again, not the last value dragged to
    send({t: "device", id: t.dataset.id, action: n.dataset.nudge});
  });
  const at = (sl, e) => {
    const r = sl.getBoundingClientRect();
    return ((e.clientX - r.left) / r.width) * 100;
  };
  box.addEventListener("pointerdown", (e) => {
    const sl = e.target.closest(".slider");
    if (!sl) return;
    e.preventDefault();
    drags.get(sl)?.end(false);  // an earlier drag that never got its pointerup
    const row = sl.closest("[data-which]"), id = e.pointerId;
    try { sl.setPointerCapture(id); } catch { /* a pointer the browser no longer tracks */ }
    sl.classList.add("drag");
    let v = showVol(row, at(sl, e));
    // Moves and lifts are heard on the window, so a finger lifted off the bar still ends the drag;
    // only this pointer counts, so a second finger or the palm can't confuse it.
    const move = (ev) => { if (ev.pointerId === id) { drag.at = Date.now(); v = showVol(row, at(sl, ev)); } };
    const up = (ev) => { if (ev.pointerId === id) end(true); };
    const end = (keep) => {
      if (drags.get(sl) !== drag) return;  // already ended (lostpointercapture follows pointerup)
      drags.delete(sl);
      sl.classList.remove("drag");
      removeEventListener("pointermove", move);
      removeEventListener("pointerup", up);
      removeEventListener("pointercancel", up);
      sl.removeEventListener("lostpointercapture", up);
      if (keep) commit(row, v);
    };
    const drag = {end, at: Date.now()};
    drags.set(sl, drag);
    addEventListener("pointermove", move);
    addEventListener("pointerup", up);
    addEventListener("pointercancel", up);
    sl.addEventListener("lostpointercapture", up);
  });
  let keyTimer;
  box.addEventListener("keydown", (e) => {
    const sl = e.target.closest(".slider");
    const step = {ArrowRight: 5, ArrowUp: 5, ArrowLeft: -5, ArrowDown: -5}[e.key];
    if (!sl || !step) return;
    e.preventDefault();
    e.stopPropagation();  // the wall opens its ask box on other keys
    const row = sl.closest("[data-which]");
    const v = showVol(row, Number(sl.getAttribute("aria-valuenow") || 0) + step);
    hold(row, v);
    clearTimeout(keyTimer);
    keyTimer = setTimeout(() => commit(row, v), 400);
  });
}

/** How long a caption stays up: long enough to read it, at about the pace Sterling speaks. */
export function readMs(text, min = 10000) {
  return Math.min(90000, Math.max(min, (text || "").length * 75));
}

/** Shows a caption that may be taller than its box. Live (still being written): keep the newest words in view.
 * Finished: start at the top and scroll gently through to the end over the time it stays up. */
export function roll(el, live, ms) {
  cancelAnimationFrame(el._roll);
  const max = el.scrollHeight - el.clientHeight;
  el.classList.toggle("over", max > 2);
  if (max <= 2) { el.scrollTop = 0; return; }
  if (live) { el.scrollTop = max; return; }
  el.scrollTop = 0;
  const wait = 2000, dur = Math.max(1500, ms - wait - 3000), t0 = performance.now();
  const step = (t) => {
    const p = Math.min(1, Math.max(0, (t - t0 - wait) / dur));
    el.scrollTop = max * p;
    if (p < 1) el._roll = requestAnimationFrame(step);
  };
  el._roll = requestAnimationFrame(step);
}

// ---------- updating the screen in place ----------
// Every state push used to throw a list away and build it again (innerHTML). That lost a slider mid-drag, stopped
// meters gliding to their new value and flickered. patch() takes the same HTML but changes only what differs, so
// the elements on screen stay the same ones: a meter's width transitions, a slider keeps its drag.
// Children are matched by position; ones with a different tag or data-id/data-key are replaced, not reused.
// A volume row ([data-which]) is left alone once it exists: renderVolume owns its value and drag state.
const keyOf = (n) => (n.nodeType === 1 ? n.getAttribute("data-id") ?? n.getAttribute("data-key") : null);
function morphAttrs(from, to) {
  for (const a of [...from.attributes]) if (!to.hasAttribute(a.name)) from.removeAttribute(a.name);
  for (const a of to.attributes) if (from.getAttribute(a.name) !== a.value) from.setAttribute(a.name, a.value);
}
function morphChildren(from, to) {
  const a = [...from.childNodes], b = [...to.childNodes];
  b.forEach((y, i) => {
    const x = a[i];
    if (!x) return from.appendChild(y);
    if (x.nodeType !== y.nodeType || x.nodeName !== y.nodeName || keyOf(x) !== keyOf(y)) return from.replaceChild(y, x);
    if (x.nodeType !== 1) { if (x.nodeValue !== y.nodeValue) x.nodeValue = y.nodeValue; return; }
    if (x.hasAttribute("data-which")) return;
    if (x.isEqualNode(y)) return;
    morphAttrs(x, y);
    morphChildren(x, y);
  });
  for (let i = a.length - 1; i >= b.length; i--) a[i].remove();
}
/** Makes box's contents match html, touching only what changed. */
export function patch(box, html) {
  const t = document.createElement("template");
  t.innerHTML = html;
  morphChildren(box, t.content);
}
