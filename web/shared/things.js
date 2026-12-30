// The things in the room he can go up close to, and their controls: the same on the wall and the phone. A thing is only
// here if it's really connected, and only has the buttons it really has.
import {esc} from "./link.js";
import {cap, devColour, fmtDeg, isMusic, skipOnce, wxHours} from "./fmt.js";
import {wxDays} from "./cards.js";
import {bindSliders, renderSliders, sliderRow} from "./slider.js";
import {roomLight} from "./accent.js";
import {own} from "./scene.js";
import {CALM, DASH} from "./views.js";

export const ICON = {
  close: '<svg viewBox="0 0 24 24"><path d="M6 6l12 12M18 6L6 18"/></svg>', play: '<svg viewBox="0 0 24 24"><path d="M8 5l11 7-11 7z"/></svg>',
  pause: '<svg viewBox="0 0 24 24"><path d="M8 5v14M16 5v14"/></svg>', next: '<svg viewBox="0 0 24 24"><path d="M6 6l9 6-9 6zM18 6v12"/></svg>',
  back: '<svg viewBox="0 0 24 24"><path d="M18 6l-9 6 9 6zM6 6v12"/></svg>', heart: '<svg viewBox="0 0 24 24"><path d="M12 20S4 15 4 9.2A4.2 4.2 0 0112 7a4.2 4.2 0 018 2.2C20 15 12 20 12 20z"/></svg>',
  shuffle: '<svg viewBox="0 0 24 24"><path d="M4 7h3l9 10h4M4 17h3l3-3.300M13 10.300L16 7h4M18 5l2 2-2 2M18 15l2 2-2 2"/></svg>',
  repeat: '<svg viewBox="0 0 24 24"><path d="M5 11V9a2 2 0 012-2h11M16 5l2 2-2 2M19 13v2a2 2 0 01-2 2H6M8 19l-2-2 2-2"/></svg>',
  chats: '<svg viewBox="0 0 24 24"><path d="M4 5h16v11H9l-5 4z"/></svg>', journal: '<svg viewBox="0 0 24 24"><path d="M6 3h11a1 1 0 011 1v16a1 1 0 01-1 1H6zM9.5 8H15M9.5 12H15"/></svg>',
  mic: '<svg viewBox="0 0 24 24"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0014 0M12 18v3"/></svg>',
  grid: '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="4.5" height="16" rx="1.5"/><rect x="15.5" y="4" width="4.5" height="16" rx="1.5"/><circle cx="12" cy="12" r="1.8"/></svg>',
  tiles: '<svg viewBox="0 0 24 24"><rect x="4" y="4" width="6.5" height="6.5" rx="1.8"/><rect x="13.5" y="4" width="6.5" height="6.5" rx="1.8"/><rect x="4" y="13.5" width="6.5" height="6.5" rx="1.8"/><rect x="13.5" y="13.5" width="6.5" height="6.5" rx="1.8"/></svg>',
  room: '<svg viewBox="0 0 24 24"><path d="M4 11l8-7 8 7v9H4z"/><path d="M10 20v-6h4v6"/></svg>',
  tick: '<svg viewBox="0 0 24 24"><path d="M5 12.500l4.5 4.500L19 7.5"/></svg>', on: '<svg viewBox="0 0 24 24"><path d="M9 5l7 7-7 7"/></svg>',
};

/** Everything that's really here, as [{id, name, device}]. The ids are the room's (room.js, SPOT) or a device's own. */
export function thingsOf(s) {
  const r = s.room, out = [], taken = new Set();
  const add = (id, name, device = null) => { out.push({id, name: cap(name), device}); if (device) taken.add(device.id); };
  const light = roomLight(s), music = r.devices.find((d) => isMusic(s, d)), heat = r.devices.find((d) => d.kind === "heating");
  if (light) add("light", light.name, light);
  if (music) add("music", music.name, music);
  if (heat) add("heating", heat.name, heat);
  add("sterling", "Sterling");
  if (s.alarms) add("bed", "Alarms");
  if (r.weather || (s.forecast || []).length) add("window", "Weather");
  for (const d of r.devices) if (!taken.has(d.id)) add(d.id, d.name, d);
  return out;
}

/** What to call it when Claude is told what this screen can show. */
const placeName = (t) => ({music: `the music, on ${t.name}`, light: `the light (${t.name})`, heating: `the heating (${t.name})`, sterling: "Sterling's own controls", bed: "his alarms", window: "the weather"}[t.id] || t.name).slice(0, 60);

/** Everywhere this screen can go, for "show me the music". */
export const placesOf = (things) => ({[DASH]: "the dashboard", [CALM]: "the whole room", ...Object.fromEntries(things.map((t) => [t.id, placeName(t)]))});

// ---------- the picture of what's playing ----------
let art = {name: "", url: ""};
/** Its address on this page, or "" until it's here (then again() is called). Only the newest one is kept. */
function picture(name, device, again) {
  if (name !== art.name) {
    if (art.url) URL.revokeObjectURL(art.url);
    art = {name, url: ""};
    if (name) own(`/art/${name}`, device).then(async (r) => { if (r.ok && art.name === name) { art.url = URL.createObjectURL(await r.blob()); again(); } }).catch(() => {});
  }
  return art.url;
}

// ---------- colour, as a slider has it ----------
export function hueOf([r, g, b]) {
  const hi = Math.max(r, g, b), d = hi - Math.min(r, g, b);
  if (d < 8) return null;                                    // as good as white
  return Math.round((60 * (hi === r ? ((g - b) / d + 6) % 6 : hi === g ? (b - r) / d + 2 : (r - g) / d + 4)) % 360);
}
export const hueRgb = (h) => [5, 3, 1].map((n) => { const k = (n + h / 60) % 6; return Math.round(255 * (1 - Math.max(0, Math.min(k, 4 - k, 1)))); });

// ---------- what each one shows ----------
const pressed = (on) => `aria-pressed="${on ? "true" : "false"}"`;
const flip = (act, words, on, sub = "") => `<button class="switch" role="switch" aria-checked="${!!on}" data-do="${act}"><span>${words}${sub ? `<em>${sub}</em>` : ""}</span><i></i></button>`;
const song = (d) => { const i = (d.track || "").lastIndexOf(" - "); return i > 0 ? [d.track.slice(0, i), d.track.slice(i + 3)] : [d.track || "", ""]; };
// What's next. The queue is only worth showing if it was looked up during this song: it can be a moment behind a skip, and then
// it names the song that's playing. Its own name for a song may lack a "(Remastered)", so either may be the longer.
const AGAIN_MS = 1500, TRIES = 5;
const about = (q, d) => { const mine = song(d)[0].toLowerCase(), its = (q?.id === d.id && q.now || "").toLowerCase(); return !!mine && !!its && (its.startsWith(mine) || mine.startsWith(its.split(" by ")[0])); };
/** Keeps x.queue true while the music speaker (d) is up close: ask() looks it up, now and whenever the song, shuffle or
 *  repeat changes, and again if the answer was still about the last song. Clear x.asked to have it looked up afresh. */
export function keepNext(x, d, ask) {
  const key = d ? [d.id, d.track, d.shuffle, d.repeat].join("|") : null, fresh = key !== x.asked;
  if (!d || fresh || about(x.queue, d)) { clearTimeout(x.timer); x.timer = 0; }
  if (!d) x.asked = null;
  else if (fresh) { x.asked = key; x.tries = TRIES; ask(); }
  else if (!about(x.queue, d) && x.tries > 0 && !x.timer) x.timer = setTimeout(() => { x.timer = 0; x.tries -= 1; ask(); }, AGAIN_MS);
}

const PANEL = {
  music(d, s, x) {
    const [title, by] = song(d), main = isMusic(s, d), pic = d.art ? picture(d.art, x.device, x.again) : "", next = about(x.queue, d) ? x.queue.next : "";
    return `<div class="playing" data-key="now">${pic ? `<img class="art" src="${pic}" alt="">` : ""}<div><b>${esc(title || (d.playing ? "Playing" : "Nothing playing"))}</b>${by ? `<span>${esc(by)}</span>` : ""}</div></div>`
      + `<div class="keys" data-key="keys"><button class="btn round big go" data-do="play" aria-label="${d.playing ? "Pause" : "Play"}">${d.playing ? ICON.pause : ICON.play}</button>`
      + `<button class="btn round" data-do="next" aria-label="Skip to the next song">${ICON.next}</button>`
      + (d.like_button && d.playing ? `<button class="btn round" data-do="like" aria-label="Save this song">${ICON.heart}</button>` : "")
      + (d.can_shuffle ? `<button class="btn round${d.shuffle ? " on" : ""}" data-do="shuffle" aria-label="Shuffle" ${pressed(d.shuffle)}>${ICON.shuffle}</button>` : "")
      + (d.can_repeat ? `<button class="btn round${d.repeat && d.repeat !== "off" ? " on" : ""}" data-do="repeat" aria-label="Repeat: ${{all: "everything", one: "this song"}[d.repeat] || "off"}">${ICON.repeat}${d.repeat === "one" ? "<sub>1</sub>" : ""}</button>` : "") + "</div>"
      + (main ? `<div class="set" data-key="vol" data-id="${esc(d.id)}">${sliderRow("music", "Music volume").replace('<div class="slider"', '<button class="nudge" data-nudge="volume_down" aria-label="Music volume down">−</button><div class="slider"').replace("<b></b>", '<button class="nudge" data-nudge="volume_up" aria-label="Music volume up">+</button><b></b>')}</div>`
        : `<div class="keys" data-key="vol"><button class="btn" data-do="volume_down">Volume down</button><button class="btn" data-do="volume_up">Volume up</button></div>`)
      + (next ? `<p class="quiet" data-key="next">Next: ${esc(next)}</p>` : "");
  },
  light(d) {
    return flip("light", d.on ? "On" : "Off", d.on, esc(d.note || ""))
      + (d.dims !== false ? `<div class="set" data-key="bright"><h3>Brightness</h3>${sliderRow(`bright:${d.id}`, "Brightness", {min: 1})}</div>` : "")
      + (d.colour ? `<div class="set" data-key="hue"><h3>Colour</h3>${sliderRow(`hue:${d.id}`, "Colour", {max: 359, number: false, cls: "hue"})}</div>` : "")
      + (d.whites ? `<div class="set" data-key="white"><h3>White, warm to cool</h3>${sliderRow(`white:${d.id}`, "White, warm to cool", {min: d.kelvin_range?.[0] || 2000, max: d.kelvin_range?.[1] || 6500, number: false, cls: "white"})}</div>` : "");
  },
  heating(d) {
    return `<p class="lead" data-key="now">${d.current == null ? "–" : fmtDeg(d.current)}<small> now</small></p>`
      + (d.target == null ? "" : `<div class="step" data-key="set"><button class="btn round" data-do="down" aria-label="A degree cooler">−</button><b>${fmtDeg(d.target)}</b><button class="btn round" data-do="up" aria-label="A degree warmer">+</button></div>`);
  },
  sterling(_, s, x) {
    const j = s.jabra || {}, n = (s.approvals || []).length;
    return (j.on ? flip("mic", "Microphone", !j.muted, j.muted ? "Off: it can't hear its name" : "Listening for its name") : "")
      + flip("deep", "Deep Think", s.deep, "Slower, better answers, at about twice the cost")
      + (x.phone ? flip("private", "Private mode", s.private, "Nothing about you on the wall, and chats stay here") : "")
      + (s.volume?.voice != null ? `<div class="set" data-key="voice"><h3>Voice</h3>${sliderRow("voice", "Sterling's voice volume")}</div>` : "")
      + (s.private && !x.phone ? "" : `<div class="open" data-key="open">${n ? `<button class="btn go" data-open="approvals">${n === 1 ? "1 thing needs" : `${n} things need`} your OK</button>` : ""}`
        + `<button class="btn" data-open="chats">${ICON.chats}Chats</button><button class="btn" data-open="journal">${ICON.journal}Journal</button></div>`);
  },
  bed(_, s, x) {
    const pick = (v, words) => `<button data-days="${v}" ${pressed(x.days === v)}>${words}</button>`;
    return (s.ringing ? `<div class="keys" data-key="ring"><button class="btn go" data-do="stop">Stop</button><button class="btn" data-do="snooze">Snooze</button></div>` : "")
      + `<div class="alarms" data-key="alarms">${s.alarms.length ? s.alarms.map((a) => `<div class="alarm" data-id="${a.id}"><b>${a.time}</b><span>${esc(a.days || dayOf(a.next))}${a.snooze ? ", snoozed" : ""}</span><button class="btn round" data-do="cancel" aria-label="Cancel the ${a.time} alarm">${ICON.close}</button></div>`).join("") : '<p class="quiet">No alarms set</p>'}</div>`
      + `<form class="new" data-key="new"><h3>New alarm</h3>${x.phone ? '<input type="time" name="time" value="07:00" required aria-label="Time">'
        : `<div class="when"><button type="button" class="nudge" data-step="-5" aria-label="Earlier">−</button><input name="time" value="07:00" inputmode="numeric" autocomplete="off" required aria-label="Time"><button type="button" class="nudge" data-step="5" aria-label="Later">+</button></div>`}<div class="seg" role="group" data-key="days" aria-label="Which days">${pick("once", "Once")}${pick("week", "Weekdays")}${pick("every", "Every day")}</div><button class="btn go">Set alarm</button></form>`
      + ("sleep" in (s.room.phone || {}) && s.room.devices.some((d) => d.kind === "light") ? (x.phone ? flip("bed_light", "Lights off at bedtime", s.bed_light, "When Sleep Focus comes on at night")
        : `<p class="quiet" data-key="lights">Lights off at bedtime: ${s.bed_light ? "on" : "off"}. Change it on your phone.</p>`) : "");
  },
  window(_, s) {
    const now = s.room.weather || "", days = s.forecast || [];
    return (now ? `<p class="lead" data-key="now">${esc(cap(now))}</p>` : "")
      + wxHours(s.hours || []) + (days.length ? wxDays(days) : "");
  },
};
const dayOf = (iso) => { const t = new Date(iso), d = new Date(); if (t.toDateString() === d.toDateString()) return "today"; d.setDate(d.getDate() + 1); return t.toDateString() === d.toDateString() ? "tomorrow" : t.toLocaleDateString("en-GB", {weekday: "long"}); };
const kindOf = (t) => (t.device ? {media: "music", light: "light", heating: "heating"}[t.device.kind] : t.id);

/** "7", "730", "7.30" or "7:30pm" as "07:30"; anything else as he typed it (Sterling says what's wrong with it). */
export function clockTime(v) {
  const m = String(v).trim().toLowerCase().match(/^(\d{1,2})[:. ]?(\d{2})?\s*(am|pm)?$/);
  if (!m) return v;
  const h = m[3] ? (Number(m[1]) % 12) + (m[3] === "pm" ? 12 : 0) : Number(m[1]);
  return `${String(h).padStart(2, "0")}:${m[2] || "00"}`;
}
const later = (v, mins) => { const [h, m] = clockTime(v).split(":").map(Number), t = (((h * 60 + m + mins) % 1440) + 1440) % 1440; return isNaN(t) ? v : `${String(Math.floor(t / 60)).padStart(2, "0")}:${String(t % 60).padStart(2, "0")}`; };

/** A thing's controls, as HTML. x: {device: wall|phone, phone, days, queue, again()}. */
export const panelHtml = (t, s, x) => `<header data-key="head"><h2 tabindex="-1">${esc(t.name)}</h2><button class="btn round shut" data-do="back" aria-label="Go back">${ICON.close}</button></header>${PANEL[kindOf(t)](t.device, s, x)}`;

/** Where its sliders are, for renderSliders. */
export function panelValues(t, s) {
  const d = t.device, v = {voice: s.volume?.voice ?? undefined};
  if (d?.kind === "media") v.music = isMusic(s, d) ? d.volume ?? null : undefined;
  if (d?.kind === "light") {
    v[`bright:${d.id}`] = d.on ? d.brightness || 1 : null;
    v[`hue:${d.id}`] = d.on && d.rgb && !d.kelvin ? hueOf(d.rgb) : null;
    v[`white:${d.id}`] = d.on && d.kelvin ? d.kelvin : null;
  }
  return v;
}
export const showPanelValues = (box, t, s) => renderSliders(box, panelValues(t, s));

/**
 * Makes a panel's controls work, whichever thing is in it. here(): the thing. state(): the latest from the core.
 * send(msg). back(). open(what): chats, journal, approvals. preview(light): how the lamp would look, while it's dragged.
 */
export function bindPanel(box, {here, state, send, back, open, preview = () => {}, x}) {
  const asLight = (which, v) => { const [kind] = which.split(":"); return kind === "bright" ? {brightness: v} : kind === "hue" ? {rgb: hueRgb(v), kelvin: null} : {kelvin: v, rgb: null}; };
  bindSliders(box, {
    live(which, v) { if (which.includes(":")) preview({...here().device, on: true, brightness: here().device.brightness || 60, ...asLight(which, v)}); },
    set(which, v) { send(which.includes(":") ? {t: "light", id: which.slice(which.indexOf(":") + 1), on: true, ...asLight(which, v)} : {t: "volume", which, percent: v}); },
    nudge: (id, action) => send({t: "device", id, action}),
  });
  box.addEventListener("click", (e) => {
    const step = e.target.closest("[data-step]"), days = e.target.closest("[data-days]"), o = e.target.closest("[data-open]"), b = e.target.closest("[data-do]"), s = state(), d = here()?.device;
    if (step) { const t = step.parentNode.querySelector("input"); t.value = later(t.value, Number(step.dataset.step)); return; }
    if (days) { e.preventDefault(); x.days = days.dataset.days; x.again(); return; }
    if (o) return open(o.dataset.open);
    if (!b) return;
    const DO = {
      back, play: () => send({t: "device", id: d.id, action: d.playing ? "pause" : "play"}), next: () => skipOnce(() => send(isMusic(s, d) ? {t: "skip"} : {t: "device", id: d.id, action: "next"})),
      volume_up: () => send({t: "device", id: d.id, action: "volume_up"}), volume_down: () => send({t: "device", id: d.id, action: "volume_down"}),
      like: () => send({t: "music", op: "like"}), shuffle: () => send({t: "music", op: "shuffle", on: !d.shuffle}), repeat: () => send({t: "music", op: "repeat", to: {off: "all", all: "one"}[d.repeat || "off"] || "off"}),
      light: () => send({t: "device", id: d.id, action: d.on ? "off" : "on"}), up: () => send({t: "device", id: d.id, action: "up"}), down: () => send({t: "device", id: d.id, action: "down"}),
      mic: () => send({t: "jabra", muted: !s.jabra.muted}), deep: () => send({t: "deep", on: !s.deep}), private: () => send({t: "private", on: !s.private}),
      stop: () => send({t: "alarm", op: "stop"}), snooze: () => send({t: "alarm", op: "snooze"}), cancel: () => send({t: "alarm", op: "cancel", id: Number(b.closest("[data-id]").dataset.id)}),
      bed_light: () => send({t: "bed_light", on: !s.bed_light}),
    };
    DO[b.dataset.do]?.();
  });
  box.addEventListener("submit", (e) => {
    e.preventDefault();
    const days = {week: ["mon", "tue", "wed", "thu", "fri"], every: ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]}[x.days];
    send({t: "alarm", op: "set", time: clockTime(e.target.time.value), ...(days ? {days} : {})});
  });
}
/** The lamp's colour as the slider would have it: for a dot beside its name. */
export const dot = (d) => { const c = devColour(d); return c ? `<span class="sw" style="background:${c}"></span>` : ""; };
