// Sterling wall dashboard: shows the room, mirrors phone chats silently, speaks only for its own questions.
// Input: device tiles are clickable, typing opens a box that asks Sterling as the wall,
// the pointer hides when idle, and at night any input brightens the screen for a minute.
import {mountOrb} from "/s/classic/shared/orb.js";
import {connect, esc, reloadWhenUp} from "/s/classic/shared/link.js";
import {chatLog, sendOnEnter} from "/s/classic/shared/chatlog.js";
import {plain} from "/s/classic/shared/md.js";
import {when, devText, devSub, devOn, tapAction, devLevel, devColour, devMeterLabel, readMs, roll, patch, renderVolume, bindVolume, midDrag, SKIP, MUSIC_ROW, isMusic, skipOnce, wxCond, wxDay, wxHours, wxTemps, wxRain} from "/s/classic/shared/fmt.js";

const $ = (id) => document.getElementById(id);
const stage = $("stage");
const POINTER_IDLE_MS = 3000, ASK_IDLE_MS = 20000, WAKE_MS = 60000, MUSIC_CAPTION_MS = 5000;

// Fit the 1600x900 stage to the monitor.
function fit() {
  const s = Math.min(innerWidth / 1600, innerHeight / 900);
  stage.style.transform = `translate(-50%,-50%) scale(${s})`;
}
addEventListener("resize", fit);
fit();

// Clock.
function tick() {
  const d = new Date();
  $("time").textContent = d.toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"});
  $("sec").textContent = String(d.getSeconds()).padStart(2, "0");
  $("date").textContent = d.toLocaleDateString("en-GB", {weekday: "long", day: "numeric", month: "long"});
}
tick();
setInterval(tick, 1000);

// Orb + labels for whichever nodes are lit.
let mode = "idle", alertOn = false, deep = false;
const orb = mountOrb($("cv"), $("orb"), {
  zoom: 1.1, maxPixelRatio: 1, labelsEl: $("labels"), labelBase: 0.45,
  onAlertEnd: () => { alertOn = false; document.querySelectorAll("#devs .red").forEach((t) => t.classList.remove("red")); setState(mode); },
});

const STATE_TEXT = {idle: "Idle", thinking: "Thinking…", listening: "Listening…", speaking: "Speaking"};
function setState(m, text, red = false) {
  mode = m;
  orb.setMode(m);
  if (alertOn && !red) return;
  $("stateT").textContent = text || (deep && m === "thinking" ? "Thinking deeply…" : deep && m === "idle" ? "Deep Think" : STATE_TEXT[m]) || m;
  $("state").classList.toggle("alert", red);
}

// Deep Think: Sterling answers with Claude Opus, and the whole HUD fades to black, grey and white (and back).
function setDeep(on) {
  if (on === deep) return;
  deep = on;
  document.documentElement.classList.toggle("deep", on);
  $("deep").setAttribute("aria-pressed", String(on));
  $("deep").textContent = on ? "DEEP THINK ON" : "DEEP THINK";
  orb.setDeep(on);
  setState(mode);
}

const UP_STATUS = {queued: "Queued", running: "Building", testing: "Testing", deploying: "Deploying", done: "Done",
  failed: "Failed", rolled_back: "Rolled back", waiting: "Waiting (usage limit)", blocked: "Blocked", rejected: "Rejected"};
const BUSY = new Set(["queued", "running", "testing", "deploying", "waiting"]), BAD = new Set(["failed", "rolled_back", "blocked"]);

// Approvals: the same requests as the phone's Inbox, approved or rejected right here on the wall.
let approvals = [];
function renderApprovals() {
  $("apprList").innerHTML = approvals.length ? approvals.map((a) => `<div class="aitem"><b>${esc(a.title)}</b>${a.detail ? `<p>${esc(a.detail)}</p>` : ""}`
    + `<div class="aacts"><button class="yes" data-a="${a.id}" data-ok="1">Approve</button><button data-a="${a.id}" data-ok="0">Reject</button></div></div>`).join("")
    : `<div class="none">Nothing waiting.</div>`;
}
const sheetOpen = () => !$("apprSheet").hidden;
function openApprovals() { renderApprovals(); $("apprSheet").hidden = false; }
function closeApprovals() { $("apprSheet").hidden = true; }

// Chats: the same as the phone's Chats tab. Start a new chat, or open, rename or delete a past one (asked first).
// Each keeps its own conversation and all share Sterling's memory. The quick box (just start typing) and
// "Hey Sterling" stay in the default chat. Private phone chats never come here.
let chatList = [], shown = 0, editing = null, deleting = null;
const chatsOpen = () => !$("chatSheet").hidden;
const log = chatLog($("cLog"), {cls: (role) => `cmsg ${role === "user" ? "me" : "st"}`, links: false, showChips: false, onBusy: (on) => $("cForm").classList.toggle("busy", on)});
$("cStop").addEventListener("click", () => { link.send({t: "stop", chat: shown}); $("cIn").focus(); });
sendOnEnter($("cIn"), $("cForm"));
function renderChats() {
  $("cHead").textContent = (chatList.find((c) => c.id === shown) || {}).title || "Hey Sterling";
  $("cList").innerHTML = chatList.map((c) => {
    const head = `<button class="copen" data-c="open"><b>${esc(c.title)}</b><small>${esc(c.when ? when(c.when) : "No messages yet")}${c.default ? " · voice" : ""}</small></button>`;
    if (editing === c.id) return `<div class="citem" data-id="${c.id}"><input aria-label="Chat name" value="${esc(c.title)}" maxlength="80">`
      + `<div class="cacts"><button data-c="cancel">Cancel</button><button class="yes" data-c="save">Save</button></div></div>`;
    if (deleting === c.id) return `<div class="citem" data-id="${c.id}">${head}<p>Delete this chat? What Sterling learned stays in memory.</p>`
      + `<div class="cacts"><button data-c="cancel">Cancel</button><button class="yes" data-c="really">Delete</button></div></div>`;
    return `<div class="citem${c.id === shown ? " cur" : ""}" data-id="${c.id}">${head}`
      + (c.default ? "" : `<div class="cacts"><button data-c="rename">Rename</button><button data-c="delete">Delete</button></div>`) + "</div>";
  }).join("");
  $("cList").querySelector("input")?.focus();
}
function openChats() { editing = deleting = null; $("chatSheet").hidden = false; link.send({t: "chat", op: "open", id: shown}); renderChats(); $("cIn").focus(); }
function closeChats() { $("chatSheet").hidden = true; $("cIn").blur(); }

// Work journal: George talks to the Jabra (or types), Sterling writes it down, and "End and save" tidies it into
// notes with a short title. "Start my work journal" and "end journal" work by voice too; the sheet opens by itself
// when an entry starts. Past entries newest first, searched by words and/or date; pick one for its notes and transcript.
let journal = {on: false, lines: []}, jMode = "", jShown = null, jDrawn = "";
const jOpen = () => !$("jSheet").hidden;
const JBAR = {
  off: `<button class="yes" data-j="start">Start an entry</button>`,
  busy: "",
  on: `<textarea id="jText" rows="1" aria-label="Journal text" placeholder="Talk to the Jabra, or type here" spellcheck="false"></textarea>`
    + `<button data-j="discard">Throw away</button><button data-j="add">Add</button><button class="yes" data-j="end">End and save</button>`,
};
function renderJournal() {
  const m = journal.busy ? "busy" : journal.on ? "on" : "off";
  $("journB").classList.toggle("rec", !!journal.on);
  $("journB").textContent = journal.on ? "JOURNAL · REC" : "JOURNAL";
  if (m !== jMode) {
    if (m === "on" && jMode !== "" && !jOpen()) openJournal();   // just started, e.g. by voice
    jMode = m; $("jBar").innerHTML = JBAR[m];
    if (m !== "off") jShown = null;
  }
  const key = `${m}|${jShown ? `${jShown.id}|${jShown.title}|${jShown.notes}` : ""}|${(journal.lines || []).length}|${journal.jabra}`;
  if (key === jDrawn) return;   // nothing new: keep his place in a long entry
  jDrawn = key;
  if (m === "busy") { $("jHead").textContent = "Writing up your notes…"; $("jPane").innerHTML = ""; return; }
  if (m === "on") {
    $("jHead").textContent = `Recording since ${journal.since}`;
    $("jPane").innerHTML = `<div class="jhint">${journal.jabra ? "The Jabra is listening: just talk. Say \"end journal\" when you're done." : "Type below, then Add. Press End and save when you're done."}</div>`
      + journal.lines.map((l) => `<p class="jline">${esc(l)}</p>`).join("");
    $("jPane").scrollTop = $("jPane").scrollHeight;
    return;
  }
  if (jShown) {
    $("jHead").textContent = jShown.title;
    $("jPane").innerHTML = `<div class="jwhen">${esc(jShown.when)}</div><div class="jnotes">${esc(jShown.notes)}</div>`
      + `<div class="jtrans"><div class="k">Original transcript</div><p>${esc(jShown.transcript)}</p></div>`;
    $("jPane").scrollTop = 0;
    return;
  }
  $("jHead").textContent = "Journal";
  $("jPane").innerHTML = `<div class="none">Say "start my work journal", or press Start. Pick a past entry to read it.</div>`;
}
function listJournal() { link.send({t: "journal", op: "list", q: $("jQ").value.trim(), day: $("jDay").value}); }
function renderJournalList(m) {
  $("jList").innerHTML = m.entries.length ? m.entries.map((e) => `<div class="citem${jShown && jShown.id === e.id ? " cur" : ""}"><button class="copen" data-je="${e.id}"><b>${esc(e.title)}</b><small>${esc(e.when)}</small></button></div>`).join("")
    : `<div class="none">${m.q || m.day ? "No entries match that." : "No entries yet."}</div>`;
}
function openJournal() {
  closeChats(); closeApprovals(); $("jSheet").hidden = false; listJournal(); renderJournal();
  if (jShown) link.send({t: "journal", op: "open", id: jShown.id});   // it may have been changed since
}
function closeJournal() { $("jSheet").hidden = true; document.activeElement?.blur(); }

let capTimer;
function caption(said, reply, ms, live = false) {
  clearTimeout(capTimer);
  ms = ms || readMs(reply);
  $("said").textContent = said ? `"${said}"` : "";
  $("reply").textContent = reply || "";
  roll($("reply"), live, ms);
  $("said").classList.toggle("show", !!said);
  $("reply").classList.toggle("show", !!reply);
  capTimer = setTimeout(() => { $("said").classList.remove("show"); $("reply").classList.remove("show"); }, ms);
}

if (location.hash === "#debug") window.sterling = {deep: (on) => setDeep(on), phone: (q, a) => phoneCard(q, a), setState: (m, t, r) => setState(m, t, r), caption: (a, b) => caption(a, b), orb: () => orb};

let phoneTimer;
function phoneCard(q, a) {
  clearTimeout(phoneTimer);
  $("pq").textContent = q;
  $("pa").textContent = a || "…";
  $("phone").classList.add("show");
  fitPhone();
  const writing = !a || a.endsWith(" …"), ms = Math.max(9000, readMs(a || ""));
  roll($("pa"), writing, ms);
  if (a) phoneTimer = setTimeout(() => { $("phone").classList.remove("show"); fitPhone(); }, ms);
}
// The left column is a fixed height: while the phone card needs the room, reminders and then the calendar step aside.
function fitPhone() {
  const col = document.querySelector(".left");
  col.classList.remove("tight", "tighter");
  if (!$("phone").classList.contains("show")) return;
  const full = () => col.scrollHeight > col.clientHeight + 1;
  if (full()) col.classList.add("tight");
  if (full()) col.classList.add("tighter");
}

function speak(text) {
  const synth = window.speechSynthesis;
  if (!synth || !synth.getVoices().length) return false;
  const u = new SpeechSynthesisUtterance(text);
  u.lang = "en-GB";
  u.volume = (last?.volume?.voice ?? 100) / 100;  // Sterling's voice volume, without the voice service too
  u.onend = () => mode === "speaking" && setState("idle");
  synth.cancel();
  synth.speak(u);
  return true;
}

// ---------- calendar and mail panels ----------
function evWhen(e) {
  const w = when(e.start);  // "Today 19:00", "Tomorrow", "Tue 15 Dec 09:30"
  return e.all_day ? `${w} · all day` : w;
}
function renderAgenda(on, items) {
  $("w-cal").hidden = !on;
  patch($("agenda"), items.length
    ? items.map((e, i) => `<div class="ev${i ? "" : " first"}"><small>${esc(evWhen(e))}</small><b>${esc(e.summary || "Busy")}</b></div>`).join("")
    : `<div class="none">Nothing in the next 3 days</div>`);
}
function mailWhen(iso) {
  if (!iso) return "";
  const t = new Date(iso), today = new Date();
  return t.toDateString() === today.toDateString()
    ? t.toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"})
    : t.toLocaleDateString("en-GB", {day: "numeric", month: "short"});
}
function renderMail(m) {
  $("w-mail").hidden = m.status === "not set up" && !m.items.length;
  $("w-mail").classList.toggle("full", m.status !== "needs connecting" && m.items.length > 0);
  patch($("mail"), m.status === "needs connecting" ? `<div class="warn">Google sign-in has lapsed.<br>Reconnect on this screen: <b>localhost:8000/gmail/connect</b></div>`
    : m.items.length ? m.items.map((x) => `<div class="ml${x.unread ? " unread" : ""}"><b><span class="who">${esc(x.from)}</span><i>${esc(mailWhen(x.when))}</i></b><span class="subj">${esc(x.subject)}</span></div>`).join("")
    : `<div class="none">Inbox clear</div>`);
}

// Weather: what it's like now, the next few hours, then a row per day (Home Assistant's forecast, the same as the weather tools).
function renderWeather(now, hours, days) {
  patch($("hrs"), wxHours(hours));
  $("w-wx").hidden = !now && !days.length;
  $("wxNow").hidden = !now;
  $("wxNow").textContent = now.charAt(0).toUpperCase() + now.slice(1);  // "Cloudy, 8°C", already tidied by Sterling
  patch($("fc"), days.map((d) => `<div class="fd"><small>${esc(wxDay(d.date))}</small><b>${esc(wxCond(d.condition))}</b>`
    + `<em>${esc(wxRain(d))}</em><i>${esc(wxTemps(d))}</i></div>`).join(""));
}

// ---------- live data ----------
// The right column holds one tile per discovered device. Nothing that isn't connected is shown.
// The Soundbar's tile has the music slider in place of its meter; the tiles wait while it's being dragged.
let last = null, loadedVersion = null, reloading = false, liveReply = "";
function renderDevices(s) {
  const r = s.room, box = $("devs");
  const red = new Set([...box.querySelectorAll(".red")].map((t) => t.dataset.id));
  box.className = `devs n${Math.min(r.devices.length, 9)}`;
  patch(box, r.devices.map((d) => {
    const music = isMusic(s, d), sub = r.online ? devSub(d) : "Home Assistant reconnecting", lvl = music ? null : devLevel(d), sw = devColour(d);
    const meter = lvl == null ? "" : `<div class="meter"><span>${esc(devMeterLabel(d))}</span><div class="track"><div class="fill" style="width:${Math.round(lvl * 100)}%"></div></div><b>${d.kind === "heating" ? esc(devText(d)) : Math.round(lvl * 100) + "%"}</b></div>`;
    return `<button class="tile${devOn(d) ? " on" : ""}${red.has(d.id) ? " red" : ""}" data-id="${esc(d.id)}"><div class="k">${esc(d.name)}</div>`
      + `<div class="row1"><div class="v">${esc(devText(d))}</div>${music ? SKIP : ""}${sw ? `<span class="sw" style="background:${sw};color:${sw}"></span>` : ""}</div>`
      + `${sub ? `<div class="sub">${esc(sub)}</div>` : ""}${music ? MUSIC_ROW : meter}</button>`;
  }).join(""));
}

function render(s) {
  if (loadedVersion && s.version && s.version !== loadedVersion) { if (!reloading) { reloading = true; reloadWhenUp(); } return; }  // Sterling was updated
  loadedVersion = loadedVersion || s.version;
  last = s;
  const r = s.room;
  orb.setNodes(s.nodes);
  renderDevices(s);
  renderVolume($("devs"), s);  // the music slider, in the Soundbar's tile
  $("w-vol").hidden = !renderVolume($("w-vol"), s);  // Sterling's voice
  renderAgenda(s.calendar_on ?? r.calendar, s.agenda || []);
  renderMail(s.mail || {status: "not set up", items: []});
  $("w-rem").hidden = !s.reminders.length;  // no empty panel
  patch($("rems"), s.reminders.slice(0, 3).map((x) => `<div class="rem">${esc(x.text)}${x.when ? `<small>${esc(x.when)}</small>` : ""}</div>`).join(""));
  // Upgrades: only while one is going, or finished in the last 12 hours; at most two.
  const recent = Date.now() / 1000 - 12 * 3600;
  const ups = (s.upgrades || []).filter((u) => BUSY.has(u.status) || (u.updated || 0) > recent).slice(0, 2);
  $("w-up").hidden = !ups.length;
  patch($("ups"), ups.map((u) => {
    const cls = BUSY.has(u.status) ? "busy" : BAD.has(u.status) ? "bad" : u.status === "done" ? "done" : "";
    return `<div class="up ${cls}"><b>${esc(u.title)}</b><small><i>${esc(UP_STATUS[u.status] || u.status)}</i>${u.when ? ` · ${esc(u.when)}` : ""}</small></div>`;
  }).join(""));
  approvals = s.approvals;
  renderApprovals();
  $("appr").hidden = !s.approvals.length;
  $("apprN").textContent = s.approvals.length;
  setDeep(!!s.deep);
  fitPhone();
  const jabra = s.jabra || {};
  $("mic").hidden = !jabra.on;
  $("mic").classList.toggle("muted", !!jabra.muted);
  $("mic").textContent = jabra.muted ? "JABRA MUTED" : "JABRA MIC ON";
  stage.classList.toggle("night", !!s.night);
  stage.classList.toggle("away", !!s.screen_away);  // dark while George is out
  renderWeather(r.weather || "", s.hours || [], s.forecast || []);
  $("where").textContent = (s.area || "Home").toUpperCase();
  const badge = s.demo ? "Demo mode" : !r.online ? "Home Assistant offline" : "";
  $("badge").hidden = !badge;
  $("badge").textContent = badge;
  $("ver").textContent = s.version || "";
  journal = s.journal || journal;
  renderJournal();
}

const link = connect("wall", {
  onStatus: (st) => {
    $("conn").hidden = st === "online";
    $("link").classList.toggle("off", st !== "online");
    $("link").textContent = st === "online" ? "LINK" : "OFFLINE";
  },
});

link.on("state", render)
  .on("reload", () => location.reload())
  .on("mode", (m) => setState(m.mode))
  .on("route", (m) => orb.lightRoute(m.labels))
  .on("convo", (m) => phoneCard(m.q, plain(m.a)))
  .on("delta", (m) => {  // the answer to the wall's own (or a spoken) question, as it's written
    if ((m.chat || 0) === shown) log.delta(m.text);
    if (m.typed) return;   // a typed chat is read in its window
    liveReply += m.text;
    caption($("said").textContent.replace(/^"|"$/g, ""), liveReply.trimStart(), 30000, true);
  })
  .on("step", (m) => { if ((m.chat || 0) === shown) log.step(m.text); })
  .on("split", (m) => { if ((m.chat || 0) === shown) log.split(); })
  .on("busy", (m) => { if ((m.chat || 0) === shown) log.busy(m.on, m.steps || [], m.text || ""); })
  .on("chats", (m) => {
    chatList = m.chats || [];
    if (!chatList.some((c) => c.id === shown)) { shown = 0; if (chatsOpen()) link.send({t: "chat", op: "open", id: 0}); }   // deleted
    renderChats();
  })
  .on("history", (m) => {  // the chat just opened
    shown = m.chat || 0;
    log.clear(m.messages.length ? "" : `<div class="none" data-empty>${shown ? "New chat. Sterling still knows you." : "Nothing yet"}</div>`);
    m.messages.forEach((x) => log.add(x.role, x.text));
    log.end();
    renderChats();
  })
  .on("proactive", (m) => {  // something Sterling says unprompted: a briefing or a heads-up
    wakeForNews();
    orb.lightRoute(m.route || ["Claude"]);
    caption("", m.text, readMs(m.text, 20000));
    if (m.speak) { setState("speaking"); if (!speak(m.text)) setTimeout(() => mode === "speaking" && setState("idle"), 2500); }
  })
  .on("msg", (m) => {  // only arrives when the wall itself asked
    if ((m.chat || 0) === shown) log.msg(m);   // into the open chat as well (Hey Sterling gets the spoken ones)
    if (m.typed) { if (m.role === "sterling" && !chatsOpen()) caption("", plain(m.text)); return; }   // he closed the window while it answered
    if (m.role === "user") { liveReply = ""; caption(m.text, ""); return; }
    liveReply = "";
    caption($("said").textContent.replace(/^"|"$/g, ""), m.text);
    if (m.speak) {
      setState("speaking");
      if (!speak(m.text)) setTimeout(() => mode === "speaking" && setState("idle"), 2500);
    }
  })
  .on("alert", (m) => {
    alertOn = true;
    orb.alert(m.label);
    if (m.device) document.querySelector(`#devs [data-id="${CSS.escape(m.device)}"]`)?.classList.add("red");
    setState(mode, `Alert: ${m.text}`, true);
    caption("", m.text);
  })
  .on("journal_list", renderJournalList)
  .on("journal_entry", (m) => { jShown = m.entry; renderJournal(); listJournal(); })
  .on("journal_saved", (m) => { if (jOpen()) link.send({t: "journal", op: "open", id: m.id}); })   // show the notes it just wrote or changed
  .on("toast", (m) => { if (jOpen()) caption("", m.text, 5000); })
  .on("upgrade", (m) => { orb.lightRoute(["Claude Code"]); caption("", m.text); })
  .on("reminder", (m) => { orb.lightRoute(["Reminders"]); caption("", `Reminder: ${m.text}`); })
  .on("music", (m) => { wakeForNews(); caption("", m.text, MUSIC_CAPTION_MS); });  // only sent when the action worked

// ---------- input ----------
// Tiles: the same as a tap on the phone.
$("devs").addEventListener("click", (e) => {
  const t = e.target.closest(".tile");
  if (t && e.target.closest(".skip")) return skipOnce(() => link.send({t: "skip"}));  // the Soundbar's skip button, not a tap on its tile
  if (e.target.closest(".vrow")) return;  // the music slider and its volume buttons (bindVolume)
  const d = t && last?.room.devices.find((x) => x.id === t.dataset.id);
  if (d) link.send({t: "device", ...tapAction(d)});
});
$("deep").addEventListener("click", () => link.send({t: "deep", on: !deep}));
$("mic").addEventListener("click", () => link.send({t: "jabra", muted: !last?.jabra?.muted}));  // the Jabra's mic, on or muted
bindVolume($("devs"), (m) => link.send(m));   // music, in the Soundbar's tile
bindVolume($("w-vol"), (m) => link.send(m));  // Sterling's own voice
$("chatsB").addEventListener("click", openChats);
$("cClose").addEventListener("click", closeChats);
$("cNew").addEventListener("click", () => link.send({t: "chat", op: "new"}));
$("cForm").addEventListener("submit", (e) => {
  e.preventDefault();
  const text = $("cIn").value.trim();
  if (text) link.send({t: "say", text, chat: shown, typed: true});
  $("cIn").value = "";
});
$("cList").addEventListener("click", (e) => {
  const b = e.target.closest("[data-c]"), it = b && b.closest(".citem");
  if (!it) return;
  const id = Number(it.dataset.id), act = b.dataset.c;
  if (act === "open") { link.send({t: "chat", op: "open", id}); $("cIn").focus(); }
  else if (act === "rename") { editing = id; deleting = null; renderChats(); }
  else if (act === "delete") { deleting = id; editing = null; renderChats(); }   // asks first
  else if (act === "really") { link.send({t: "chat", op: "delete", id}); deleting = null; }
  else if (act === "save") {
    const title = it.querySelector("input").value.trim();
    if (title) link.send({t: "chat", op: "rename", id, title});
    editing = null; renderChats();
  } else if (act === "cancel") { editing = deleting = null; renderChats(); }
});
$("cList").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches("input")) e.target.closest(".citem").querySelector('[data-c="save"]').click(); });
$("journB").addEventListener("click", openJournal);
$("jClose").addEventListener("click", closeJournal);
$("jFind").addEventListener("submit", (e) => { e.preventDefault(); listJournal(); });
$("jDay").addEventListener("change", listJournal);
$("jList").addEventListener("click", (e) => {
  const b = e.target.closest("[data-je]");
  if (b) link.send({t: "journal", op: "open", id: Number(b.dataset.je)});
});
$("jBar").addEventListener("click", (e) => {
  const b = e.target.closest("[data-j]");
  if (!b) return;
  const act = b.dataset.j, text = $("jText")?.value.trim();
  if (act === "discard" && !b.dataset.sure) { b.dataset.sure = "1"; b.textContent = "Sure? Throw away"; return; }   // asks first
  if ((act === "add" || act === "end") && text) { link.send({t: "journal", op: "add", text}); $("jText").value = ""; }
  if (act !== "add") link.send({t: "journal", op: act});
});
$("appr").addEventListener("click", openApprovals);
$("apprClose").addEventListener("click", closeApprovals);
$("apprSheet").addEventListener("click", (e) => {
  if (e.target === $("apprSheet")) return closeApprovals();
  const b = e.target.closest("button[data-a]");
  if (!b) return;
  b.closest(".aacts").querySelectorAll("button").forEach((x) => { x.disabled = true; });
  link.send({t: "approve", id: Number(b.dataset.a), ok: b.dataset.ok === "1"});
  if (approvals.length <= 1) setTimeout(closeApprovals, 400);  // that was the last one
});

// Pointer: hidden until the mouse moves, hidden again after a few idle seconds.
let pointerTimer;
function showPointer() {
  document.body.classList.add("pointer");
  clearTimeout(pointerTimer);
  pointerTimer = setTimeout(() => document.body.classList.remove("pointer"), POINTER_IDLE_MS);
}

// George is here: tell Sterling (at most once a minute), so it can give the morning briefing.
let lastActive = 0;
function active() {
  if (Date.now() - lastActive < 60000) return;
  lastActive = Date.now();
  link.send({t: "active"});
}

// Night, or while George is out: any input brightens the screen for a minute, then it dims again.
let wakeTimer;
function wake() {
  stage.classList.add("awake");
  clearTimeout(wakeTimer);
  wakeTimer = setTimeout(() => stage.classList.remove("awake"), WAKE_MS);
}
// A message of Sterling's brightens it too, but not for an empty room.
function wakeForNews() { if (!last?.screen_away) wake(); }

// Typing: any printable key opens the box. Enter asks Sterling as the wall. Esc or idle closes it.
const ask = $("ask"), askIn = $("askIn");
let askTimer;
function askIdle() { clearTimeout(askTimer); askTimer = setTimeout(closeAsk, ASK_IDLE_MS); }
function openAsk() { ask.hidden = false; askIn.focus(); askIdle(); }
function closeAsk() { ask.hidden = true; askIn.value = ""; askIn.blur(); clearTimeout(askTimer); }
ask.addEventListener("submit", (e) => {
  e.preventDefault();
  const text = askIn.value.trim();
  if (text) link.send({t: "say", text});
  closeAsk();
});
askIn.addEventListener("input", askIdle);

addEventListener("keydown", (e) => {
  wake(); active();
  if (sheetOpen()) { if (e.key === "Escape") closeApprovals(); return; }
  if (jOpen()) {   // typing goes to the journal, not the quick box
    if (e.key === "Escape") closeJournal();
    else if (e.key === "Enter" && !e.shiftKey && e.target.id === "jText") { e.preventDefault(); $("jBar").querySelector('[data-j="add"]').click(); }
    return;
  }
  if (chatsOpen()) {   // typing goes to the open chat, not the quick box
    if (e.key === "Escape") { if (editing !== null || deleting !== null) { editing = deleting = null; renderChats(); } else closeChats(); return; }
    if (!e.target.matches?.("input,textarea") && e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) $("cIn").focus();
    return;
  }
  if (e.key === "Escape") { closeAsk(); return; }
  if (!ask.hidden || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key.length === 1 && e.key !== " ") {
    e.preventDefault();
    openAsk();
    askIn.value = e.key;
  }
});
addEventListener("mousemove", () => { showPointer(); wake(); active(); });
// pointerdown, not mousedown: the sliders cancel the mouse events, which left a press on one at night unwoken
addEventListener("pointerdown", () => { showPointer(); wake(); active(); });
addEventListener("wheel", wake, {passive: true});
addEventListener("touchstart", wake, {passive: true});

// Keep the screen awake where the browser allows it.
async function wakeLock() { try { await navigator.wakeLock?.request("screen"); } catch { /* not allowed */ } }
wakeLock();
document.addEventListener("visibilitychange", () => document.visibilityState === "visible" && wakeLock());
