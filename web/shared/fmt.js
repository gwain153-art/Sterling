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
export const volButtons = (d) => (d.kind === "media"
  ? `<span class="vol"><span role="button" data-vol="volume_down" aria-label="Volume down">−</span><span role="button" data-vol="volume_up" aria-label="Volume up">+</span></span>`
  : "");
// What a tap does, including a tap on the volume pair.
export const tapAction = (d, target) => {
  const v = target.closest("[data-vol]");
  return v ? {id: d.id, action: v.dataset.vol} : devAction(d);
};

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
// voice. Each row is [data-which] with an <input type=range> and a <b> for the number. A slider being dragged
// isn't moved by an update; it's sent once, when let go.
export function renderVolume(box, s) {
  const v = s.volume || {}, d = s.room.devices.find((x) => x.id === v.music);
  const vals = {music: d && d.volume != null ? d.volume : null, voice: v.voice ?? null};
  box.querySelectorAll("[data-which]").forEach((row) => {
    const val = vals[row.dataset.which], inp = row.querySelector("input");
    row.hidden = val == null;
    if (val != null && !inp.matches(":active")) { inp.value = val; row.querySelector("b").textContent = `${Math.round(val)}%`; }
  });
  box.hidden = [...box.querySelectorAll("[data-which]")].every((r) => r.hidden);
}
export function bindVolume(box, send) {
  box.addEventListener("input", (e) => { const r = e.target.closest("[data-which]"); if (r) r.querySelector("b").textContent = `${e.target.value}%`; });
  box.addEventListener("change", (e) => {
    const r = e.target.closest("[data-which]");
    if (r) send({t: "volume", which: r.dataset.which, percent: Number(e.target.value)});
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
