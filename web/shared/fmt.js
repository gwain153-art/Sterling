// Shared formatting for the phone and the wall.
const DAY = 86400000;
/** With a capital first: names come as he typed them in Home Assistant, and the weather comes in small letters. */
export const cap = (t) => t.charAt(0).toUpperCase() + t.slice(1);

// Upgrades Sterling has built on itself: the same words, in the same order, on the phone and the wall.
const UP_STATUS = {queued: "Queued", running: "Building", testing: "Testing", deploying: "Deploying", done: "Done",
  failed: "Failed", rolled_back: "Rolled back", waiting: "Waiting (usage limit)", blocked: "Blocked", rejected: "Rejected"};
export const upBusy = (u) => ["queued", "running", "testing", "deploying", "waiting"].includes(u.status);
export const upLine = (u) => (UP_STATUS[u.status] || u.status) + (u.when ? `, ${u.when}` : "");
// Jobs Claude Code is doing for him, in his phone's inbox.
const JOB_STATUS = {queued: "Queued", running: "Working on it", waiting: "Waiting (usage limit)", done: "Finished", failed: "Didn't work", stopped: "Stopped"};
export const jobBusy = (j) => ["queued", "running", "waiting"].includes(j.status);
export const jobLine = (j) => (JOB_STATUS[j.status] || j.status) + (j.when ? `, ${j.when}` : "");
/** Any being built first, then the latest, however long ago that was. */
export const upFirst = (list) => [...list.filter(upBusy), ...list.filter((u) => !upBusy(u))];

// Thinking up upgrade ideas: the core's own record of it (ideas_job in the state), the same on the phone and the wall.
export const IDEAS_FAILED = "Couldn't finish thinking up ideas, try again";
const IDEAS_CHECK_MS = 30000;
/** Asks the core now and then whether that record is still what this screen shows, in case a message was missed. It answers only if not. */
export function checkIdeas(send, state, online) {
  setInterval(() => { if (state() && online()) send({t: "ideas_job", seen: state().ideas_job}); }, IDEAS_CHECK_MS);
}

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
  return cap(t);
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
/** The small line on a device's tile. While Home Assistant isn't answering it says so, as taps can't work until it does. */
export const tileSub = (s, d) => (s.room.online ? devSub(d) : "Home Assistant reconnecting");
export const devOn =(d) => (d.kind === "light" ? d.on : d.kind === "media" ? d.playing : false);
// What a tap on a tile does (the same on the phone and the wall).
export const devAction = (d) => ({id: d.id, action: d.kind === "heating" ? "up" : "toggle"});
// What a tap on a tile does.
export const tapAction = (d) => devAction(d);
export const isMusic = (s, d) => !!s.volume && d.id === s.volume.music;
// In the music speaker's own tile: skip to the next song, and the volume with down and up either side. Spans, because the
// tile itself is already a button; its click handler checks for these first.
export const SKIP = `<span class="skip" role="button" aria-label="Skip to the next song"><svg viewBox="0 0 24 24"><path d="M6 6l8 6-8 6zM17 6v12"/></svg></span>`;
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

// How full a device's bar is (0..1), or null when there's nothing to show.
// Lights: brightness while on. Speakers: volume. Heating: the room temperature on a 10-30° scale.
export function devLevel(d) {
  if (d.kind === "light") return d.on ? Math.max(0, Math.min(1, (d.brightness || 0) / 100)) : 0;
  if (d.kind === "media") return d.volume == null ? null : Math.max(0, Math.min(1, d.volume / 100));
  if (d.kind === "heating") return d.current == null ? null : Math.max(0, Math.min(1, (d.current - 10) / 20));
  return null;
}
/** What a white of this warmth looks like, as CSS: from candle orange through plain white to a cold blue. */
export function white(kelvin) {
  const k = Math.max(1000, Math.min(12000, kelvin)) / 100, c = (v) => Math.round(Math.max(0, Math.min(255, v)));
  const r = k <= 66 ? 255 : 329.7 * (k - 60) ** -0.1332, g = k <= 66 ? 99.47 * Math.log(k) - 161.12 : 288.12 * (k - 60) ** -0.0755;
  const b = k >= 66 ? 255 : k <= 19 ? 0 : 138.52 * Math.log(k - 10) - 305.04;
  return `rgb(${c(r)},${c(g)},${c(b)})`;
}
// The light's colour right now, as CSS (null when off or unknown).
export function devColour(d) {
  if (d.kind !== "light" || !d.on) return null;
  if (d.rgb && d.rgb.length === 3) return `rgb(${d.rgb.map((x) => Math.round(x)).join(",")})`;
  if (d.kelvin) return white(d.kelvin);
  return null;
}
// The label above a meter.
export const devMeterLabel = (d) => (d.kind === "light" ? "Brightness" : d.kind === "media" ? "Volume" : d.kind === "heating" ? "Room" : "");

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
// Children are matched by position; ones with a different tag, data-id, data-key or data-which are replaced, not reused.
// A slider's row ([data-which]) is left alone once it exists: slider.js owns its value and drag state.
const keyOf = (n) => (n.nodeType === 1 ? n.getAttribute("data-id") ?? n.getAttribute("data-key") ?? n.getAttribute("data-which") : null);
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
