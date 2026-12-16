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

// Device tiles. Every device here was discovered from Home Assistant; nothing is assumed.
export const fmtDeg = (n) => `${Math.round(n * 10) / 10}°`;
export function devText(d) {
  if (d.kind === "light") return d.on ? `On · ${d.brightness}%` : "Off";
  if (d.kind === "media") return d.playing ? (d.track || "Playing") : "Paused";
  if (d.kind === "heating") return d.current == null ? "–" : fmtDeg(d.current);
  return "";
}
// Speakers show the last command Sterling sent (e.g. "Last sent: pause, 5 min ago"), not live speaker state.
export const devSub = (d) => (d.kind === "heating" && d.target != null ? `set to ${fmtDeg(d.target)}`
  : d.kind === "media" ? (d.last_sent || "") : "");
export const devOn = (d) => (d.kind === "light" ? d.on : d.kind === "media" ? d.playing : false);
// What a tap on a tile does (the same on the phone and the wall).
export const devAction = (d) => ({id: d.id, action: d.kind === "heating" ? "up" : "toggle"});
// Speaker tiles get a small volume pair. Spans, because the tile itself is already a button.
// What a tap on a tile does.
export const tapAction = (d) => devAction(d);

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

// The two volume sliders (the same on the phone and the wall): the music on the Soundbar, and Sterling's own
// voice. Each row is [data-which] holding a .slider and a <b> for the number. Drag or tap anywhere on the bar;
// the value is sent once, when let go. Updates never move a slider being dragged, and for a few seconds after
// a change the slider keeps George's value, so it doesn't jump back while the speaker catches up.
const HOLD_MS = 8000;
function showVol(row, v) {
  v = Math.round(Math.max(0, Math.min(100, v)));
  const sl = row.querySelector(".slider");
  sl.style.setProperty("--v", v);
  sl.setAttribute("aria-valuenow", v);
  row.querySelector("b").textContent = `${v}%`;
  return v;
}
export function renderVolume(box, s) {
  const v = s.volume || {}, d = s.room.devices.find((x) => x.id === v.music);
  const vals = {music: d && d.volume != null ? d.volume : null, voice: v.voice ?? null};
  box.querySelectorAll("[data-which]").forEach((row) => {
    const val = vals[row.dataset.which];
    row.hidden = val == null;
    if (val == null || row.querySelector(".slider.drag")) return;
    const held = Number(row.dataset.held || 0), mine = Number(row.dataset.mine);
    if (held > Date.now() && Math.abs(val - mine) > 1) return;  // the speaker hasn't caught up yet
    row.dataset.held = 0;
    row.classList.remove("held");
    showVol(row, val);
  });
  box.hidden = [...box.querySelectorAll("[data-which]")].every((r) => r.hidden);
}
export function bindVolume(box, send) {
  const commit = (row, v) => {
    row.dataset.mine = v;
    row.dataset.held = Date.now() + HOLD_MS;
    row.classList.add("held");
    send({t: "volume", which: row.dataset.which, percent: v});
  };
  const at = (sl, e) => {
    const r = sl.getBoundingClientRect();
    return ((e.clientX - r.left) / r.width) * 100;
  };
  // The skip button on the music row: the next song on the Soundbar, the same as saying "next".
  box.addEventListener("click", (e) => { if (e.target.closest(".skip")) send({t: "skip"}); });
  box.addEventListener("pointerdown", (e) => {
    const sl = e.target.closest(".slider");
    if (!sl) return;
    e.preventDefault();
    const row = sl.closest("[data-which]");
    try { sl.setPointerCapture(e.pointerId); } catch { /* a pointer the browser no longer tracks */ }
    sl.classList.add("drag");
    let v = showVol(row, at(sl, e));
    const move = (ev) => { v = showVol(row, at(sl, ev)); };
    const up = () => {
      sl.classList.remove("drag");
      sl.removeEventListener("pointermove", move);
      sl.removeEventListener("pointerup", up);
      sl.removeEventListener("pointercancel", up);
      commit(row, v);
    };
    sl.addEventListener("pointermove", move);
    sl.addEventListener("pointerup", up);
    sl.addEventListener("pointercancel", up);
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
    row.dataset.mine = v;
    row.dataset.held = Date.now() + HOLD_MS;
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
