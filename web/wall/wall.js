// The wall: his own room in 3D, calm until he needs it. It shows the room, mirrors phone chats silently, and speaks only
// for its own questions. Which view it's in is decided in one place (shared/views.js), whether by a tap, a key or his
// voice; this file puts that on the screen. Dashboard: dash.js. Approvals, chats and journal: sheets.js.
import {applyLook, LOOK} from "/s/shared/look.js";
import {connect, esc, reloadWhenUp} from "/s/shared/link.js";
import {devColour, patch, readMs, roll} from "/s/shared/fmt.js";
import {plain} from "/s/shared/md.js";
import {midDrag} from "/s/shared/slider.js";
import {roomLight} from "/s/shared/accent.js";
import {CALM, DASH, makeViews} from "/s/shared/views.js";
import {follow, lightUp, makeScene} from "/s/shared/scene.js";
import {makeTalk} from "/s/shared/talk.js";
import {nowLines} from "/s/shared/now.js";
import {cardHtml} from "/s/shared/cards.js";
import {bindPanel, ICON, panelHtml, placeName, showPanelValues, thingsOf} from "/s/shared/things.js";
import {bindDash, hidePhone, phoneCard, placePhone, renderDash, startClock} from "./dash.js";
import {makeSheets} from "./sheets.js";

const $ = (id) => document.getElementById(id);
const stage = $("stage");
const POINTER_IDLE_MS = 3000, ASK_IDLE_MS = 20000, WAKE_MS = 60000, WAKE_GRACE_MS = 700, NOTE_MS = 6000, ALERT_MS = 30000;

applyLook();
let last = null, loadedVersion = null, reloading = false;      // the latest from the core
let things = [], placed = [], rects = new Map();               // what's really here, which have a place in the room, and where on the screen
let trying = null;                                             // a light being dragged: {was, until}

const link = connect("wall", {onStatus(st) { $("conn").hidden = st === "online"; if (st === "online") sayWhere(); }});
const send = (m) => link.send(m);

// ---------- the 3D room and what can be tapped in it ----------
const scene = makeScene($("scene"), {device: "wall", onPlaces(list) { rects = new Map(list.map((p) => [p.id, p])); moveSpots(); }, onThings(ids) { placed = ids; drawSpots(); }});
const views = makeViews({onChange: arrange});
const talk = makeTalk({views, scene, draw: drawTalk, thing: (labels) => things.find((t) => t.device && labels.includes(t.device.name))?.id});
const sheets = makeSheets({send, onChange: () => stir()});

let k = 1;                                                     // how much the 1600x900 page is scaled to fit the window
const spotStyle = (id) => {                                    // a real button over the thing, never too small to press
  const r = rects.get(id);
  if (!r) return "display:none";
  const w = Math.max(r.w, 60 * k), h = Math.max(r.h, 56 * k);
  return `left:${Math.round(r.x + (r.w - w) / 2)}px;top:${Math.round(r.y + (r.h - h) / 2)}px;width:${Math.round(w)}px;height:${Math.round(h)}px`;
};
const BIG = new Set(["window", "bed"]);                         // its name goes on it, not under it
const area = (id) => { const r = rects.get(id); return r ? r.w * r.h : 0; };
function drawSpots() {
  const seen = things.filter((t) => placed.includes(t.id)).sort((a, b) => area(b.id) - area(a.id));   // the smaller on top
  patch($("spots"), seen.map((t) => `<button class="spot${views.now.place === t.id ? " here" : ""}" data-id="${esc(t.id)}"${BIG.has(t.id) ? ' data-side="in"' : ""} style="${spotStyle(t.id)}"><span>${esc(t.name)}</span></button>`).join(""));
}
function moveSpots() { for (const b of $("spots").children) b.style.cssText = spotStyle(b.dataset.id); }
$("spots").addEventListener("click", (e) => { const b = e.target.closest(".spot"); if (b) goTo(b.dataset.id); });
/** Tell the core what this screen can show, so "show me the music" can move it. */
function sayWhere() { if (last) send({t: "here", places: {[DASH]: "the dashboard", [CALM]: "the whole room", ...Object.fromEntries(things.map((t) => [t.id, placeName(t)]))}}); }

// ---------- the four views ----------
/** By a tap or a key. */
function goTo(to) { if (views.now.talking) talk.left(); views.go(to); if (views.now.view === "zoom") $("near").querySelector("h2")?.focus({preventScroll: true}); }
function back() { if (views.now.talking) talk.left(); return views.back(); }

let went = "";
function arrange() {
  const s = views.now, dash = s.place === DASH, up = !dash && s.place !== CALM ? s.place : null;
  const glance = s.talking && !dash ? s.glance : null, lamp = glance && things.find((t) => t.id === glance)?.device?.kind === "light";
  const cam = glance && !lamp ? glance : up;                    // for the lamp it stays on the whole room, so he sees it change
  const front = s.talking ? (dash ? "dash" : glance ? "glance" : talk.now.cards.length ? "beside" : "talk") : dash ? "dash" : null;
  stage.dataset.view = s.talking ? (dash ? "dash" : "talk") : s.view;
  stage.dataset.cam = cam ? "near" : "far";
  stage.dataset.front = front || "";
  stage.classList.toggle("talking", s.talking);
  stage.classList.toggle("glancing", !!glance);
  placeWords(front);
  const at = cam && placed.includes(cam) ? `zoom:${cam}` : "calm", key = `${at} ${front}`;
  if (key !== went) { went = key; scene.go(at, {inFront: front}); drawSpots(); }
  nearThing(glance ? (lamp ? null : glance) : s.talking ? null : up);
  placePhone(dash);
  tick(); stir();
}
/** The words go under Sterling, wherever it is. */
function placeWords(front) {
  const [x, y, tall] = LOOK.sterling.place.wall[front || "talk"], c = stage.style, wide = {talk: 860, beside: 700, glance: 660, dash: 700};
  c.setProperty("--cx", `${800 + (x * innerWidth) / k}px`);
  c.setProperty("--cy", `${450 + ((tall / 2 - y) * innerHeight) / k + 24}px`);
  c.setProperty("--cw", `${wide[front || "talk"]}px`);
}
function fit() {
  k = Math.min(innerWidth / 1600, innerHeight / 900);
  $("fit").style.transform = `translate(-50%,-50%) scale(${k})`;
  stage.style.setProperty("--s", k);
  arrange();
}

// ---------- a thing up close ----------
const near = {device: "wall", phone: false, days: "once", queue: null, again: () => drawNear()};
let nearId = null;
function nearThing(id) {
  if (id === nearId) return;
  nearId = id;
  $("near").hidden = true;
  $("near").innerHTML = "";
  if (!id) return;
  drawNear();
  $("near").hidden = false;
  if (id === "music") send({t: "music", op: "queue"});          // what's next, looked up now
}
function drawNear() {
  const t = things.find((x) => x.id === nearId);
  if (!t || !last || midDrag($("near"))) return;
  patch($("near"), panelHtml(t, last, near));
  showPanelValues($("near"), t, last);
}
bindPanel($("near"), {here: () => things.find((x) => x.id === nearId), state: () => last, send, back, open: (what) => sheets.show(what), x: near,
  preview(d) { trying = {was: JSON.stringify(roomLight(last)), until: Date.now() + 5000}; if (d.id === roomLight(last)?.id) lightUp(scene, last, d); }});

// ---------- talking ----------
const DOING = {listening: "Listening", hush: "Thinking", thinking: "Thinking"};
let drawn = "", rolled = "";
function drawTalk(t) {
  const words = t.writing ? "" : DOING[t.mode] || "";
  $("stateT").textContent = t.doing || (last?.deep && words === "Thinking" ? "Thinking deeply" : words);
  $("state").hidden = !$("stateT").textContent;
  $("said").textContent = t.said ? `"${t.said}"` : "";
  const reply = plain(t.reply).trim();
  if (`${t.writing}${reply}` !== rolled) { rolled = `${t.writing}${reply}`; $("reply").textContent = reply; roll($("reply"), t.writing, readMs(reply)); }
  const html = t.cards.map(cardHtml).join("");
  if (html !== drawn) { drawn = html; patch($("cards"), html); }
  arrange();
}
/** A line that needs no conversation: what a button did, or why it couldn't. */
let noteTimer = 0;
function note(text, ms = NOTE_MS, alert = false) {
  if (!text) return;
  clearTimeout(noteTimer);
  $("note").textContent = text;
  $("note").classList.toggle("warn", alert);
  $("note").classList.add("show");
  noteTimer = setTimeout(() => $("note").classList.remove("show"), Math.max(ms, readMs(text, ms)));
}
/** Without the voice service, the browser says it. */
let aloud = false;
function speak(text) {
  const synth = window.speechSynthesis, done = () => { aloud = false; if (talk.now.mode === "speaking") talk.mode("idle"); };
  talk.mode("speaking");
  if (!synth || !synth.getVoices().length) { setTimeout(done, 2500); return; }
  const u = new SpeechSynthesisUtterance(text);
  u.lang = "en-GB";
  u.volume = (last?.volume?.voice ?? 100) / 100;
  u.onend = done;
  aloud = true;
  synth.cancel();
  synth.speak(u);
}

// ---------- the latest from the core ----------
const tick = startClock(() => stage.dataset.view === "dash");
function render(s) {
  if (loadedVersion && s.version && s.version !== loadedVersion) { if (!reloading) { reloading = true; reloadWhenUp(); } return; }   // Sterling was updated
  loadedVersion = loadedVersion || s.version;
  const before = JSON.stringify(things.map((t) => [t.id, t.name]));
  last = s;
  things = thingsOf(s);
  scene.things(things.map((t) => t.id));
  follow(scene, s);
  light();
  views.setThings(things.map((t) => t.id));
  if (JSON.stringify(things.map((t) => [t.id, t.name])) !== before) { drawSpots(); sayWhere(); }
  renderDash(s);
  drawNear();
  calm();
  sheets.state(s);
  $("appr").hidden = !s.approvals.length;
  $("apprN").textContent = s.approvals.length;
  $("chatsB").hidden = $("journB").hidden = !!s.private;       // they're about him, so not while someone's here
  $("deep").setAttribute("aria-pressed", String(!!s.deep));
  const mic = s.jabra || {}, hears = mic.on && !mic.muted;
  $("mic").hidden = !mic.on;
  $("mic").classList.toggle("muted", !!mic.muted);
  $("mic").textContent = mic.muted ? "Microphone off" : "Microphone on";
  patch($("talkB"), hears ? `${ICON.mic}Talk` : "Type");
  $("priv").hidden = !s.private;
  const badge = s.demo ? "Demo mode" : !s.room.online ? "Home Assistant offline" : "";
  $("badge").hidden = !badge;
  $("badge").textContent = badge;
  if (s.private) hidePhone();
  stage.classList.toggle("night", !!s.night);
  stage.classList.toggle("away", !!s.screen_away);             // dark while George is out
}
/** The lamp as it is, unless he's dragging it: then as it will be, until the lamp has caught up. */
function light() {
  if (!last || talk.now.mode === "hush") return;               // his words are being worked out: nothing else for a moment
  if (trying && Date.now() < trying.until && JSON.stringify(roomLight(last)) === trying.was) return;
  trying = null;
  lightUp(scene, last);
}
function calm() {
  const lines = last ? nowLines(last) : [];
  patch($("lines"), lines.map((l) => (l.acts
    ? `<div class="now" data-key="${esc(l.id)}"><b>${esc(l.text)}</b><div>${l.acts.map(([op, words], i) => `<button class="btn${i ? " go" : ""}" data-alarm="${op}">${words}</button>`).join("")}</div></div>`
    : `<button class="now${l.alert ? " warn" : ""}" data-key="${esc(l.id)}" data-open="${l.open || DASH}"><b>${esc(l.text)}</b>${l.more ? `<small>${esc(l.more)}</small>` : ""}</button>`)).join(""));
}
setInterval(calm, 30000);                                      // "in 2 hours" comes true without anything being said

link.on("state", render)
  .on("reload", () => location.reload())
  .on("mode", (m) => {
    if (m.mode === "idle" && aloud && !m.voice) return;        // the browser is still saying it
    const was = talk.now.mode;
    talk.mode(m.mode, !!m.voice);
    if (was === "hush") light();
  })
  .on("hush", () => talk.hush())
  .on("heard", (m) => talk.heard(m.v))
  .on("level", (m) => talk.level(m.ms, m.v))
  .on("deaf", openAsk)                                         // no microphone: he can type instead
  .on("view", (m) => { sheets.close(); talk.left(); views.go(m.to, "asked"); })
  .on("shown", (m) => {
    if (m.typed) return;
    if (m.card?.kind === "queue") { near.queue = {id: last?.volume?.music, ...m.card}; drawNear(); }
    talk.shown(m.labels, m.card);
  })
  .on("queue", (m) => { near.queue = m; drawNear(); })
  .on("convo", (m) => phoneCard(m.q, m.a))
  .on("delta", (m) => { if (sheets.mine(m)) sheets.log.delta(m.text); if (!m.typed) talk.delta(m.text); })
  .on("step", (m) => { if (sheets.mine(m)) sheets.log.step(m.text); if (views.now.talking) talk.doing(m.text); })
  .on("split", (m) => { if (sheets.mine(m)) sheets.log.split(); })
  .on("busy", (m) => { if (sheets.mine(m)) sheets.log.busy(m.on, m.steps || [], m.text || ""); })
  .on("chats", (m) => sheets.chats(m))
  .on("history", (m) => sheets.history(m))
  .on("proactive", (m) => {                                    // something Sterling says unprompted: a briefing or a heads-up
    wakeForNews();
    talk.unasked(m.text);
    if (m.speak) speak(m.text);
  })
  .on("msg", (m) => {                                          // only for what was asked here
    if (!("chat" in m)) return note(m.text);                   // a button that couldn't do it
    if (sheets.mine(m) && !m.unseen) sheets.log.msg(m);        // into the open chat as well (Hey Sterling gets the spoken ones)
    if (m.typed) { if (m.role === "sterling" && sheets.open !== "chats" && m.text) talk.unasked(m.text); return; }   // he closed the window while it answered
    if (m.role === "user") return talk.asked(m.unseen ? "" : m.text);
    talk.answer(m.unseen ? "" : m.text);
    if (m.speak && m.text) speak(m.text);
  })
  .on("alert", (m) => { wakeForNews(); if (stage.dataset.view !== "calm") note(m.text, ALERT_MS, true); })   // Calm has its own line for it
  .on("reminder", (m) => { wakeForNews(); if (m.ring) { sheets.close(); views.go(CALM, "asked"); } else talk.unasked(`Reminder: ${m.text}`); })
  .on("journal_list", (m) => sheets.entries(m))
  .on("journal_entry", (m) => sheets.entry(m))
  .on("journal_saved", (m) => sheets.saved(m))
  .on("toast", (m) => note(m.text))
  .on("upgrade", (m) => note(m.text))
  .on("music", (m) => { wakeForNews(); if (!views.now.talking) note(m.text); });   // only sent when the action worked

// ---------- buttons ----------
bindDash({state: () => last, send, close: (id) => goTo(things.find((t) => t.device?.id === id)?.id)});
$("lines").addEventListener("click", (e) => {
  const a = e.target.closest("[data-alarm]"), o = e.target.closest("[data-open]");
  if (a) send({t: "alarm", op: a.dataset.alarm});
  else if (o) ["approvals", "journal"].includes(o.dataset.open) ? sheets.show(o.dataset.open) : goTo(o.dataset.open);
});
$("talkB").addEventListener("click", listen);
$("orb").addEventListener("click", listen);
$("dashB").addEventListener("click", () => goTo(DASH));
$("calmB").addEventListener("click", () => goTo(CALM));
$("deep").addEventListener("click", () => send({t: "deep", on: !last?.deep}));
$("mic").addEventListener("click", () => send({t: "jabra", muted: !last?.jabra?.muted}));   // the Jabra's mic, on or muted
$("chatsB").addEventListener("click", () => sheets.show("chats"));
$("journB").addEventListener("click", () => sheets.show("journal"));
$("appr").addEventListener("click", () => sheets.show("approvals"));
$("scene").addEventListener("click", () => {                   // the room itself: one tap shows everything, another goes back
  closeAsk();
  if (views.now.view === "calm") goTo(DASH); else back();
});
$("dashB").innerHTML = `${ICON.grid}Dashboard`;
/** The talk button: the same as saying its name. With no microphone, the core says so and the typing box opens. */
function listen() { if (last?.jabra?.on && !last.jabra.muted) send({t: "listen"}); else openAsk(); }

// ---------- pointer, night and idle ----------
let pointerTimer = 0;
function showPointer() {                                       // hidden until the mouse moves, and again after a few idle seconds
  document.body.classList.add("pointer");
  clearTimeout(pointerTimer);
  pointerTimer = setTimeout(() => document.body.classList.remove("pointer"), POINTER_IDLE_MS);
}
let lastActive = 0;
function active() {                                            // George is here: tell Sterling (at most once a minute), so it can give the morning briefing
  if (Date.now() - lastActive < 60000) return;
  lastActive = Date.now();
  send({t: "active"});
}
let wakeTimer = 0, wokeAt = 0;
const dark = () => !stage.classList.contains("awake") && (stage.classList.contains("night") || stage.classList.contains("away"));
function wake() {                                              // night, or while George is out: any input brightens it for a minute
  if (dark()) wokeAt = Date.now();
  stage.classList.add("awake");
  clearTimeout(wakeTimer);
  wakeTimer = setTimeout(() => stage.classList.remove("awake"), WAKE_MS);
}
function wakeForNews() { if (!last?.screen_away) wake(); }     // a message of Sterling's brightens it too, but not for an empty room
let idleTimer = 0;
function stir() { clearTimeout(idleTimer); idleTimer = setTimeout(rest, LOOK.calmAfter * 1000); }
function rest() {                                              // nobody's been near it for a while: back to Calm
  if (sheets.recording || sheets.writing || views.now.talking || $("cIn").value || !ask.hidden) return stir();
  sheets.close();
  if (views.now.place !== CALM) views.go(CALM, "idle");
}

// ---------- typing: any letter opens the box. Enter asks Sterling as the wall. Esc or idle closes it. ----------
const ask = $("ask"), askIn = $("askIn");
let askTimer = 0;
function askIdle() { clearTimeout(askTimer); askTimer = setTimeout(closeAsk, ASK_IDLE_MS); }
function openAsk() { sheets.close(); ask.hidden = false; askIn.focus(); askIdle(); }
function closeAsk() { ask.hidden = true; askIn.value = ""; askIn.blur(); clearTimeout(askTimer); }
ask.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = askIn.value.trim();
  if (text) send({t: "say", text});
  closeAsk();
});
askIn.addEventListener("input", askIdle);

addEventListener("keydown", (e) => {
  const was = dark();
  wake(); active(); stir();
  if (was && ["Enter", " ", "Escape", "ArrowUp", "ArrowDown"].includes(e.key)) { e.preventDefault(); return; }   // that only woke it
  if (sheets.key(e)) return;
  if (e.key === "Escape") { if (!ask.hidden) closeAsk(); else back(); return; }
  if (!ask.hidden || e.ctrlKey || e.metaKey || e.altKey || e.target.matches?.("input,textarea")) return;
  if (e.key === "ArrowUp") { e.preventDefault(); goTo(DASH); }
  else if (e.key === "ArrowDown") { e.preventDefault(); back(); }
  else if (e.key.length === 1 && e.key !== " ") { e.preventDefault(); openAsk(); askIn.value = e.key; }
});
// The tap that wakes a dark screen does nothing else. (pointerdown, not mousedown: the sliders cancel the mouse events.)
let woke = false;
addEventListener("pointerdown", (e) => {
  woke = dark() || Date.now() - wokeAt < WAKE_GRACE_MS;
  showPointer(); wake(); active(); stir();
  if (woke) { e.preventDefault(); e.stopPropagation(); }
}, true);
addEventListener("click", (e) => { if (woke && e.detail) { woke = false; e.preventDefault(); e.stopPropagation(); } }, true);   // detail 0: a key pressed it
addEventListener("mousemove", () => { showPointer(); wake(); active(); stir(); });
addEventListener("wheel", () => { wake(); stir(); }, {passive: true});

addEventListener("resize", fit);
fit();

// Keep the screen awake where the browser allows it.
async function wakeLock() { try { await navigator.wakeLock?.request("screen"); } catch { /* not allowed */ } }
wakeLock();
document.addEventListener("visibilitychange", () => document.visibilityState === "visible" && wakeLock());

if (location.hash === "#debug") window.sterling = {views, talk, scene, sheets, note, phoneCard, render, get last() { return last; }};
