// The phone: the same room and the same four views as the wall, upright. It opens on Calm, with the talk button under his
// thumb. Sterling never speaks here: what he asks on his phone is answered on his phone. Which view it's in is decided in
// shared/views.js; this file puts that on the screen. Chats: chat.js. Inbox, memory and journal: sheets.js.
import {applyLook, LOOK} from "/s/shared/look.js";
import {connect, esc, reloadWhenUp, savedPin, savePin} from "/s/shared/link.js";
import {cap, checkIdeas, devColour, devLevel, devMeterLabel, devOn, devText, isMusic, MUSIC_ROW, patch, readMs, SKIP, skipOnce, statusText, tapAction, tileSub, upFirst, upLine, when, wxCond, wxDay, wxTemps} from "/s/shared/fmt.js";
import {md, plain} from "/s/shared/md.js";
import {bindSliders, midDrag, renderSliders, volumes} from "/s/shared/slider.js";
import {CALM, DASH, makeViews} from "/s/shared/views.js";
import {follow, makeLamp, makeScene} from "/s/shared/scene.js";
import {makeSpots} from "/s/shared/spots.js";
import {makeTalk} from "/s/shared/talk.js";
import {linesHtml, nowLines, startClock} from "/s/shared/now.js";
import {cardHtml} from "/s/shared/cards.js";
import {sendOnEnter} from "/s/shared/chatlog.js";
import {bindPanel, ICON, keepNext, panelHtml, placesOf, showPanelValues, thingsOf} from "/s/shared/things.js";
import {makeChat} from "./chat.js";
import {makeSheets} from "./sheets.js";

const $ = (id) => document.getElementById(id);
const stage = $("stage"), root = document.documentElement, askIn = $("askIn");
const NAMES_MS = 3500, TOUCHED_MS = 8000, KEYBOARD = 120, LONG = 170, TOAST_MS = 2600, LOST_MS = 1500;

applyLook();
let last = null, linkState = "connecting", loadedVersion = null, reloading = false;
let things = [];                                               // what's really here
let asked = null;                                              // what he asked with the talk button, until it's answered: {chat, text, cut}
let keyboard = false, touched = 0;

const link = connect("phone", {
  onStatus(st) {
    linkState = st;
    if (st === "online") { $("pair").hidden = true; sayWhere(); }
    else if (asked) { asked.cut = true; talk.mode("idle"); }  // the answer will be in the chat when it's back
    status();
  },
  onAuthFail() { $("pair").hidden = false; $("pinErr").hidden = !savedPin(); $("pin").focus(); },
});
const send = (m) => link.send(m);

let toastTimer = 0;
function toast(text, ms = TOAST_MS) {
  if (!text) return;
  clearTimeout(toastTimer);
  $("toast").textContent = text;
  $("toast").classList.add("show");
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), Math.max(ms, readMs(text, ms)));
}

// ---------- the 3D room and what can be tapped in it ----------
const spots = makeSpots($("spots"), {least: () => [52, 48], foot: () => 120, go: goTo});
const scene = makeScene($("scene"), {device: "phone", phone: true, pixelRatio: Math.min(devicePixelRatio || 1, 2), onPlaces: (list) => spots.at(list), onThings: (ids) => spots.placed(ids)});
const lamp = makeLamp(scene);
const views = makeViews({onChange: arrange});
const talk = makeTalk({views, scene, draw: drawTalk, thing: (labels) => things.find((t) => t.device && labels.includes(t.device.name))?.id,
  stay: () => !!asked || keyboard || !!askIn.value || Date.now() - touched < TOUCHED_MS});
const chat = makeChat({send, toast, onShow: (open) => { stage.inert = open; }});
const sheets = makeSheets({send, toast});
function sayWhere() { if (last) send({t: "here", places: placesOf(things)}); }
let namesTimer = 0;
function names() {                                             // a tap on the room says what in it can be tapped
  stage.classList.add("names");
  clearTimeout(namesTimer);
  namesTimer = setTimeout(() => stage.classList.remove("names"), NAMES_MS);
}

// ---------- the four views ----------
function goTo(to) { if (views.now.talking) talk.left(); views.go(to); if (views.now.view === "zoom") $("near").querySelector("h2")?.focus({preventScroll: true}); }
function back() { askIn.blur(); if (views.now.talking) talk.left(); return views.back(); }
const covered = () => chat.open || !!document.querySelector(".sheet-bg.open") || !$("pair").hidden || document.visibilityState !== "visible";

let went = "";
function arrange() {
  const s = views.now, dash = s.place === DASH, up = !dash && s.place !== CALM ? s.place : null;
  const glance = s.talking ? s.glance : null, light = glance && things.find((t) => t.id === glance)?.device?.kind === "light";
  const cam = glance && !light ? glance : up;                  // for the lamp it stays on the whole room, so he sees it change
  const front = s.talking ? (keyboard ? "typing" : glance ? "glance" : talk.now.cards.length ? "beside" : "talk") : dash ? "dash" : null;
  stage.dataset.view = s.view;
  stage.dataset.front = front || "";
  placeWords(front);
  const at = cam && spots.has(cam) ? `zoom:${cam}` : "calm", key = `${at} ${front}`;
  if (key !== went) { went = key; scene.go(at, {inFront: front}); spots.show(things, s.place); stage.classList.remove("names"); }
  nearThing(glance ? (light ? null : glance) : s.talking ? null : up);
  $("dashB").setAttribute("aria-label", dash ? "Back to the room" : "Dashboard");
  if (last) nav();
}
/** The words go under Sterling, wherever it is. */
function placeWords(front) {
  const [, y, tall] = LOOK.sterling.place.phone[front || "talk"];
  stage.style.setProperty("--cy", `${Math.round((0.5 - y + tall / 2) * innerHeight) + 14}px`);
}
// iPhone keyboards cover the page instead of shrinking it, so everything with words is sized to what is really visible.
function fit() {
  const v = window.visualViewport, h = Math.round(v ? v.height : innerHeight);
  if (v && v.scale > 1.01) return;                             // zoomed in: leave it alone
  const [, y, tall] = LOOK.sterling.place.phone.dash, was = keyboard;
  keyboard = innerHeight - h > KEYBOARD;
  for (const [k, px] of [["vh", h], ["vtop", v ? v.offsetTop : 0], ["orbY", (0.5 - y - tall / 2) * innerHeight], ["orbH", tall * innerHeight]]) root.style.setProperty(`--${k}`, `${Math.round(px)}px`);
  root.classList.toggle("typing", keyboard);
  root.classList.toggle("short", innerHeight < 700);
  if (was !== keyboard) arrange(); else placeWords(stage.dataset.front);
  if (chat.open) chat.end();
}
(window.visualViewport || window).addEventListener("resize", fit);
window.visualViewport?.addEventListener("scroll", fit);

// ---------- a thing up close ----------
const near = {device: "phone", phone: true, days: "once", queue: null, again: () => drawNear()};
let nearId = null;
function nearThing(id) {
  if (id === nearId) return;
  nearId = id;
  keepNext(near, null);
  $("near").hidden = true;
  $("near").innerHTML = "";
  if (!id) return;
  drawNear();
  $("near").hidden = false;
}
function drawNear() {
  const t = things.find((x) => x.id === nearId);
  if (!t || !last || midDrag($("near")) || $("near").contains(document.activeElement) && document.activeElement.type === "time") return;   // he's setting the time
  if (t.id === "music") keepNext(near, t.device, () => send({t: "music", op: "queue"}));
  patch($("near"), panelHtml(t, last, near));
  showPanelValues($("near"), t, last);
}
const OPEN = {chats: () => chat.show(), approvals: () => sheets.show("inbox"), journal: () => sheets.show("journal")};
bindPanel($("near"), {here: () => things.find((x) => x.id === nearId), state: () => last, send, back, open: (what) => OPEN[what](), x: near, preview: (d) => lamp.preview(last, d)});

// ---------- talking ----------
let drawn = "", said = "";
function drawTalk(t) {
  const busy = t.mode === "thinking" && !t.reply ? (last?.deep ? "Thinking deeply" : "Thinking") : "";
  $("state").textContent = asked && linkState !== "online" ? "Reconnecting to Sterling" : t.doing || busy;
  $("said").textContent = t.said ? `"${t.said}"` : "";
  const reply = t.reply.trim(), box = $("words"), follow = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  if (reply !== said) {
    said = reply;
    $("reply").innerHTML = md(reply);
    $("reply").classList.toggle("long", reply.length > LONG || !!$("reply").querySelector("ul,ol,table,pre,.h"));
    if (!t.writing) box.scrollTop = 0; else if (follow) box.scrollTop = box.scrollHeight;
  }
  const html = t.cards.map(cardHtml).join("");
  if (html !== drawn) { drawn = html; patch($("cards"), html); }
  arrange();
}
/** The talk button: Sterling comes forward with the keyboard up, whose own microphone writes down what he says. */
function openTalk() {
  if (!views.now.talking) { talk.open(); }
  askIn.focus();                                               // straight away: iPhones only allow it as part of the tap
}
/** Ask in whichever chat is open, and answer here. */
function ask(text) {
  if (asked && talk.now.mode !== "idle") return chat.say(text);   // he's adding to what it's working on: the core says how it took it
  asked = {chat: chat.shown, text, cut: false};
  talk.asked(text);
  if (linkState === "online") talk.mode("thinking");
  chat.say(text);
}
/** Something Sterling says without being asked. */
function tell(text) {
  if (covered() || keyboard || asked) { toast(plain(text)); chat.unread(!chat.open || !!chat.shown); }
  else talk.unasked(text);
}
sendOnEnter(askIn, $("ask"));
$("ask").addEventListener("submit", (e) => { e.preventDefault(); const text = askIn.value.trim(); if (!text) return askIn.focus(); askIn.value = ""; askIn.blur(); ask(text); });
askIn.addEventListener("blur", () => setTimeout(() => { if (views.now.talking && !asked && !askIn.value && !talk.now.said && !talk.now.reply && document.activeElement !== askIn) views.settle(); }, 350));   // he changed his mind
$("talkClose").addEventListener("click", back);

// ---------- the dashboard: a tile for each device, then the calendar, the weather and the latest upgrade ----------
function tiles(s) {
  const r = s.room, box = $("tiles"), cold = new Map((s.alerts || []).map((a) => [a.device, a.text]));
  const list = r.devices.map((d) => ({id: d.id, k: cap(d.name), v: devText(d), sub: cold.has(d.id) && r.online ? "Alert: colder than it should be" : tileSub(s, d), on: devOn(d), red: cold.has(d.id),
    lvl: isMusic(s, d) ? null : devLevel(d), sw: devColour(d), ml: devMeterLabel(d), music: isMusic(s, d)}));
  if (s.calendar_on) { const e = (s.agenda || [])[0]; list.push({to: "cal", k: e ? when(e.start) || "Next up" : "Next up", v: e ? e.summary || "Busy" : "Nothing booked"}); }   // the same as in Calm and on the wall
  if (r.weather) {
    const next = (s.forecast || []).find((d) => wxDay(d.date) !== "Today");
    list.push({to: "wx", k: "Weather", v: cap(r.weather), sub: next ? `${wxDay(next.date)}: ${wxCond(next.condition)}, ${wxTemps(next)}` : ""});
  }
  const up = upFirst(s.upgrades || [])[0];
  if (up) list.push({to: "up", k: "Upgrades", v: up.title, sub: upLine(up).replace(/( [A-Z]\w\w) \d\d:\d\d$/, "$1")});   // the day is enough here
  const halves = list.filter((t) => !t.music);                 // an odd one out spans its row too, so there's never a gap
  if (halves.length % 2) halves[halves.length - 1].wide = true;
  box.hidden = !list.length;
  patch(box, list.map((t) => `<button class="tile${t.on ? " on" : ""}${t.music ? " music" : t.wide ? " wide" : ""}${t.red ? " red" : ""}" ${t.id ? `data-id="${esc(t.id)}"` : `data-${t.to}="1"`}><small>${esc(t.k)}</small>`
    + `<strong>${t.sw ? `<span class="sw" style="background:${t.sw}"></span>` : ""}${esc(t.v)}</strong>${t.sub ? `<em>${esc(t.sub)}</em>` : ""}`
    + `${t.lvl == null ? "" : `<span class="meter" aria-label="${esc(t.ml)} ${Math.round(t.lvl * 100)}%"><span class="fill" style="width:${Math.round(t.lvl * 100)}%"></span></span>`}${t.music ? MUSIC_ROW + SKIP : ""}`
    + `${t.id ? `<span class="more" role="button" aria-label="${esc(t.k)} up close">${ICON.on}</span>` : ""}</button>`).join(""));
  renderSliders(box, volumes(s));
  $("vol").hidden = !renderSliders($("vol"), volumes(s));
}
$("tiles").addEventListener("click", (e) => {
  const t = e.target.closest(".tile"), id = t?.dataset.id;
  if (!t || !last) return;
  if (e.target.closest(".skip")) return skipOnce(() => send({t: "skip"}));      // the speaker's skip button, not a tap on its tile
  if (e.target.closest(".more")) return goTo(things.find((x) => x.device?.id === id)?.id);
  if (e.target.closest(".vrow")) return;                       // the music slider and its volume buttons
  const d = id && last.room.devices.find((x) => x.id === id);
  if (d) send({t: "device", ...tapAction(d)});
  else if (t.dataset.wx) goTo("window");
  else if (t.dataset.cal) ask("what's next");
  else if (t.dataset.up) sheets.show("inbox", "upWrap");         // all of them, and what each one did
});
for (const id of ["tiles", "vol"]) bindSliders($(id), {set: (which, percent) => send({t: "volume", which, percent}), nudge: (dev, action) => send({t: "device", id: dev, action})});

// ---------- the latest from the core ----------
startClock();
function status() {
  $("conn").textContent = statusText(linkState, last).replace("…", "");
  $("off").hidden = linkState === "online" || !last;
  if (asked) drawTalk(talk.now);
}
function nav() {                                               // what the two buttons beside Talk say
  const n = last.approvals.length, dash = views.now.place === DASH;
  patch($("dashB"), (dash ? ICON.room : ICON.tiles) + (n && !dash ? `<span class="badge">${n}</span>` : ""));
}
function calm() { patch($("lines"), linesHtml(last ? nowLines(last) : [])); }
setInterval(calm, 30000);                                      // "in 2 hours" comes true without anything being said
checkIdeas(send, () => last, () => linkState === "online");
function render(s) {
  if (loadedVersion && s.version && s.version !== loadedVersion) { if (!reloading) { reloading = true; reloadWhenUp(); } return; }   // Sterling was updated
  loadedVersion = loadedVersion || s.version;
  const before = JSON.stringify(things.map((t) => [t.id, t.name]));
  last = s;
  things = thingsOf(s);
  scene.things(things.map((t) => t.id));
  follow(scene, s);
  lamp.now(s);
  views.setThings(things.map((t) => t.id));
  if (JSON.stringify(things.map((t) => [t.id, t.name])) !== before) { spots.show(things, views.now.place); sayWhere(); }
  tiles(s);
  drawNear();
  calm();
  nav();
  status();
  $("priv").hidden = !s.private;
  chat.private(!!s.private);
  sheets.state(s);
}

let lost = 0;
/** Back after the link went away part-way through an answer (iPhones cut it off in the background): is it in the chat? */
function caughtUp(m) {
  clearTimeout(lost);
  if (!asked?.cut || (m.chat || 0) !== asked.chat) return;
  const end = m.messages[m.messages.length - 1];
  if (end?.role === "sterling") { asked = null; talk.answer(end.text); }
  else lost = setTimeout(() => { if (asked?.cut) { asked = null; talk.gone(); toast("Sterling was cut off part-way. Ask it again."); } }, LOST_MS);   // unless it says it's still on it
}
const here = (m) => !!asked && (m.chat || 0) === asked.chat;     // part of what he asked with the talk button

link.on("state", render)
  .on("mode", (m) => { if (asked || talk.now.mode !== "idle") talk.mode(m.mode); })
  .on("view", (m) => { asked = null; askIn.blur(); chat.close(); sheets.close(); talk.left(); views.go(m.to, "asked"); })   // moving the screen is the reply
  .on("shown", (m) => {
    if (m.card?.kind === "queue") near.queue = {id: last?.volume?.music, ...m.card}; else near.asked = null;   // it may have changed what's next
    drawNear();
    if (here(m)) talk.shown(m.labels, m.card);
  })
  .on("queue", (m) => { near.queue = m; drawNear(); })
  .on("history", (m) => { chat.history(m); caughtUp(m); })
  .on("chats", (m) => chat.chats(m))
  .on("delta", (m) => { if (chat.mine(m)) chat.log.delta(m.text, chat.extra()); if (here(m)) talk.delta(m.text); })
  .on("step", (m) => { if (chat.mine(m)) chat.log.step(m.text); if (here(m)) talk.doing(m.text); })
  .on("split", (m) => { if (chat.mine(m)) chat.log.split(chat.extra()); if (here(m)) talk.split(); })
  .on("busy", (m) => {
    if (chat.mine(m)) chat.log.busy(m.on, m.steps || [], m.text || "", chat.extra());
    if (m.on && asked?.cut && here(m)) { asked.cut = false; clearTimeout(lost); talk.mode("thinking"); talk.split(); if (m.text) talk.delta(m.text); }   // still on it: all it has written so far
  })
  .on("msg", (m) => {
    if (!("chat" in m)) return toast(m.text, 5000);            // a button that couldn't do it
    if (chat.mine(m)) chat.log.msg(m, chat.extra());
    if (m.role === "user") { if (m.added && here(m)) talk.added(m.text); return; }
    if (!m.text) return;                                       // the screen moving was the reply
    if (here(m)) {
      if (m.aside) return toast(plain(m.text));                // a command given while it's busy answering: the answer carries on
      asked = null;
      talk.answer(m.tail || m.text);
      if (!views.now.talking || covered()) chat.unread(!chat.open);
    } else if (!chat.open || !chat.mine(m)) tell(m.text);      // he'd left that chat while it answered
  })
  .on("alert", (m) => { if (covered() || views.now.view !== "calm") toast(m.text, 6000); })   // Calm has its own line for it
  .on("reminder", (m) => {
    if (m.ring && !keyboard) { chat.close(); sheets.close(); talk.left(); views.go(CALM, "asked"); }      // its buttons are there
    else tell(m.ring ? m.text : `Reminder: ${m.text}`);
  })
  .on("upgrade", (m) => { if (!chat.shown) chat.log.add("sterling", m.text, {chips: ["Claude Code"], extra: chat.extra()}); tell(m.text); })   // announcements belong to Hey Sterling
  .on("proactive", (m) => { if (!chat.shown) chat.log.add("sterling", m.text, {chips: ["Unprompted"], extra: chat.extra()}); tell(m.text); })
  .on("toast", (m) => toast(m.text))
  .on("memory", (m) => sheets.memory(m))
  .on("journal_list", (m) => sheets.entries(m))
  .on("journal_entry", (m) => sheets.entry(m.entry))
  .on("journal_saved", (m) => sheets.saved(m))
  .on("job_report", (m) => sheets.job(m));

// ---------- buttons ----------
$("talkB").innerHTML = ICON.mic;
$("chatBtn").innerHTML = `${ICON.chats}<span class="unread"></span>`;
$("chatBtn").setAttribute("aria-label", "Chats");
$("dashB").innerHTML = ICON.tiles;
$("talkB").addEventListener("click", openTalk);
$("orb").addEventListener("click", openTalk);
$("dashB").addEventListener("click", () => goTo(views.now.place === DASH ? CALM : DASH));
$("chatBtn").addEventListener("click", () => chat.show());
$("inboxBtn").addEventListener("click", () => sheets.show("inbox"));
$("memBtn").addEventListener("click", () => sheets.show("memory"));
$("journalBtn").addEventListener("click", () => sheets.show("journal"));
$("lines").addEventListener("click", (e) => {
  const a = e.target.closest("[data-alarm]"), o = e.target.closest("[data-open]");
  if (a) send({t: "alarm", op: a.dataset.alarm});
  else if (o) (OPEN[o.dataset.open] || (() => goTo(o.dataset.open)))();
});
let dismissing = false;                                        // a tap that only puts the keyboard away
addEventListener("pointerdown", () => { touched = Date.now(); dismissing = keyboard; }, true);
$("words").addEventListener("scroll", () => { if (views.now.talking && !talk.now.writing) touched = Date.now(); }, {passive: true});
$("scene").addEventListener("click", () => {
  if (dismissing) return askIn.blur();
  if (views.now.view === "calm") names(); else back();
});
addEventListener("keydown", (e) => {                           // on a computer
  if (e.key !== "Escape") return;
  const open = [...document.querySelectorAll(".sheet-bg.open")].pop();
  if (open) open.classList.remove("open"); else if (chat.open) chat.close(); else back();
});
$("pairForm").addEventListener("submit", (e) => { e.preventDefault(); savePin($("pin").value.trim()); $("pinErr").hidden = true; link.retry(); });

// Back after a while: start from Calm again, unless he left something open.
let away = 0;
document.addEventListener("visibilitychange", () => {
  if (document.visibilityState !== "visible") { away = Date.now(); return; }
  if (away && Date.now() - away > LOOK.calmAfter * 1000 && !covered() && !views.now.talking) views.go(CALM, "idle");
});
fit();
arrange();
if (location.hash === "#debug") window.sterling = {views, talk, scene, chat, sheets, toast, render, get last() { return last; }, get asked() { return asked; }};
