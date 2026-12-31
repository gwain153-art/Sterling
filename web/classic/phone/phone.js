// Sterling phone app: home (orb + tiles) and chat. Everything comes live from Sterling core.
import {mountOrb} from "/s/classic/shared/orb.js";
import {connect, esc, savePin, savedPin, reloadWhenUp} from "/s/classic/shared/link.js";
import {chatLog, sendOnEnter} from "/s/classic/shared/chatlog.js";
import {plain} from "/s/classic/shared/md.js";
import {when, devText, devSub, devOn, tapAction, statusText, devLevel, devColour, devMeterLabel, readMs, roll, patch, renderVolume, bindVolume, midDrag, SKIP, MUSIC_ROW, isMusic, skipOnce, wxCond, wxDay, wxHours, wxTemps, wxRain} from "/s/classic/shared/fmt.js";

const $ = (id) => document.getElementById(id);
const app = $("app"), chat = $("chat");
const PRIV_KEY = "sterling.private";

let state = null, linkState = "connecting", mode = "idle", alertOn = false;
let isPrivate = false;
try { isPrivate = localStorage.getItem(PRIV_KEY) === "1"; } catch { /* ignore */ }

// ---------- orb ----------
const orb = mountOrb($("cv"), $("orb"), {
  zoom: 1.16, labelsEl: $("labels"), labelPad: 44, labelBase: 0.4,
  onAlertEnd: () => { alertOn = false; document.querySelectorAll(".tile.red").forEach((t) => t.classList.remove("red")); setState(mode); },
});

const STATE_TEXT = {idle: "Idle", thinking: "Thinking…", listening: "Listening…", speaking: "Speaking"};
function setState(m, text, red = false) {
  mode = m;
  orb.setMode(m);
  if (alertOn && !red) return;
  $("state").textContent = text || STATE_TEXT[m] || m;
  $("state").classList.toggle("alert", red);
}

let capTimer;
function caption(text) {
  if (!app.classList.contains("home")) return;
  clearTimeout(capTimer);
  const ms = readMs(text, 5000);
  $("caption").textContent = text;
  $("caption").classList.add("show");
  roll($("caption"), false, ms);
  capTimer = setTimeout(() => $("caption").classList.remove("show"), ms);
}

let toastTimer;
function toast(text) {
  clearTimeout(toastTimer);
  $("toast").textContent = text;
  $("toast").classList.add("show");
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), 2200);
}

// ---------- size ----------
// iPhone keyboards cover the page instead of shrinking it, so the app is sized to what is really visible.
function fitView() {
  const v = window.visualViewport, h = Math.round(v ? v.height : innerHeight);
  if (v && v.scale > 1.01) return;   // zoomed in: leave it alone
  app.style.setProperty("--vh", `${h}px`);
  app.style.setProperty("--vtop", `${Math.round(v ? v.offsetTop : 0)}px`);
  app.classList.toggle("short", h < 600);
  app.classList.toggle("tiny", h < 400);
  if (app.classList.contains("chatv")) chat.scrollTop = chat.scrollHeight;
}
(window.visualViewport || window).addEventListener("resize", fitView);
window.visualViewport?.addEventListener("scroll", fitView);
fitView();

// ---------- views ----------
function view(v) {
  app.classList.toggle("home", v === "home");
  app.classList.toggle("chatv", v === "chat");
  if (v === "chat") { $("unread").classList.remove("on"); chat.scrollTop = chat.scrollHeight; }
  else $("inp").blur();
}
$("back").onclick = () => view("home");
$("chatBtn").onclick = () => view("chat");
$("ask").onclick = () => { view("chat"); setTimeout(() => $("inp").focus(), 60); };
chat.addEventListener("touchstart", () => $("inp").blur(), {passive: true});

// ---------- chat ----------
const log = chatLog(chat, {cls: (role) => `msg ${role === "user" ? "me" : "st"}`, onBusy: (on) => $("bar").classList.toggle("busy", on)});
const priv = () => (isPrivate ? "priv" : "");
const addMsg = (role, text, chips = []) => log.add(role, text, {chips, extra: priv()});
$("stop").onclick = () => link.send({t: "stop", chat: shown});
sendOnEnter($("inp"), $("bar"));
function send(text) {
  text = text.trim();
  if (!text) return;
  link.send({t: "say", text, private: isPrivate, chat: shown});
}

// ---------- chats ----------
// Like the Claude app: start a new chat, or open, rename or delete a past one. Each keeps its own conversation;
// all of them share Sterling's memory. Chat 0, "Hey Sterling", is where spoken chats carry on: it can't be deleted.
const CHAT_KEY = "sterling.chat";
let chatList = [], shown = 0, editing = null, deleting = null;
let want = 0;   // the chat to come back to after a reconnect (which shows Hey Sterling first)
try { want = +localStorage.getItem(CHAT_KEY) || 0; } catch { /* ignore */ }
function wantChat(id) { want = id; try { localStorage.setItem(CHAT_KEY, String(id)); } catch { /* ignore */ } }
function openChat(id) { wantChat(id); link.send({t: "chat", op: "open", id}); $("chats").classList.remove("open"); view("chat"); }
function chatTitle() { return (chatList.find((c) => c.id === shown) || {}).title || "Hey Sterling"; }
function renderChats() {
  $("ctitle").textContent = chatTitle();
  $("chatList").innerHTML = chatList.map((c) => {
    const head = `<button class="open" data-c="open"><b>${esc(c.title)}</b><span>${esc(c.when ? when(c.when) : "No messages yet")}${c.default ? " · voice" : ""}</span></button>`;
    if (editing === c.id) return `<div class="item chat" data-id="${c.id}"><input aria-label="Chat name" value="${esc(c.title)}" maxlength="80">`
      + `<div class="acts"><button data-c="cancel">Cancel</button><button class="yes" data-c="save">Save</button></div></div>`;
    if (deleting === c.id) return `<div class="item chat" data-id="${c.id}">${head}<span class="ask-del">Delete this chat? Its messages go; what Sterling learned stays in memory.</span>`
      + `<div class="acts"><button data-c="cancel">Cancel</button><button class="yes" data-c="really">Delete</button></div></div>`;
    return `<div class="item chat${c.id === shown ? " cur" : ""}" data-id="${c.id}">${head}`
      + (c.default ? "" : `<div class="acts"><button data-c="rename">Rename</button><button data-c="delete">Delete</button></div>`) + "</div>";
  }).join("");
  $("chatList").querySelector("input")?.focus();
}
function showChats() { editing = deleting = null; renderChats(); $("chats").classList.add("open"); }
$("chatsBtn").onclick = showChats;
$("ctitle").onclick = showChats;
$("closeChats").onclick = () => $("chats").classList.remove("open");
$("newChat").onclick = () => { link.send({t: "chat", op: "new", private: isPrivate}); $("chats").classList.remove("open"); view("chat"); };
$("chats").addEventListener("click", (e) => {
  if (e.target.id === "chats") { $("chats").classList.remove("open"); return; }
  const b = e.target.closest("[data-c]"), it = b && b.closest(".item.chat");
  if (!it) return;
  const id = +it.dataset.id, act = b.dataset.c;
  if (act === "open") openChat(id);
  else if (act === "rename") { editing = id; deleting = null; renderChats(); }
  else if (act === "delete") { deleting = id; editing = null; renderChats(); }   // asks first
  else if (act === "really") { link.send({t: "chat", op: "delete", id}); deleting = null; }
  else if (act === "save") {
    const title = it.querySelector("input").value.trim();
    if (title) link.send({t: "chat", op: "rename", id, title});
    editing = null; renderChats();
  } else if (act === "cancel") { editing = deleting = null; renderChats(); }
});
$("chatList").addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches("input")) e.target.closest(".item").querySelector('[data-c="save"]').click(); });
$("bar").addEventListener("submit", (e) => { e.preventDefault(); send($("inp").value); $("inp").value = ""; });

// ---------- private mode ----------
function renderPrivate() {
  $("wall").classList.toggle("private", isPrivate);
  $("wall").setAttribute("aria-label", `Show chats on the wall: ${isPrivate ? "off" : "on"}`);
  $("inp").placeholder = isPrivate ? "Ask Sterling (private)" : "Ask Sterling";
}
$("wall").onclick = () => {
  isPrivate = !isPrivate;
  try { localStorage.setItem(PRIV_KEY, isPrivate ? "1" : "0"); } catch { /* ignore */ }
  renderPrivate();
  toast(isPrivate ? "Private: chats stay off the wall" : "Chats show on the wall");
};
renderPrivate();

// ---------- tiles ----------
// One tile per discovered device, plus the calendar if one is connected. Nothing else.
$("tiles").addEventListener("click", (e) => {
  const t = e.target.closest(".tile");
  if (!t || !state) return;
  if (e.target.closest(".skip")) skipOnce(() => link.send({t: "skip"}));  // the Soundbar's skip button, not a tap on its tile
  else if (e.target.closest(".vrow")) return;  // the music slider and its volume buttons (bindVolume)
  else if (t.dataset.id) {
    const d = state.room.devices.find((x) => x.id === t.dataset.id);
    if (d) link.send({t: "device", ...tapAction(d)});
  } else if (t.dataset.wx) $("weather").classList.add("open");
  else if (t.dataset.cal) { view("chat"); send("what's next"); }
});

const cap = (t) => t.charAt(0).toUpperCase() + t.slice(1);
// The Soundbar's tile spans the row, with the music slider in place of its meter; the tiles wait while it's being dragged.
function renderTiles(s) {
  const r = s.room;
  const tiles = r.devices.map((d) => ({id: d.id, k: d.name, v: devText(d), sub: r.online ? devSub(d) : "Home Assistant reconnecting", on: devOn(d),
    lvl: isMusic(s, d) ? null : devLevel(d), sw: devColour(d), ml: devMeterLabel(d), music: isMusic(s, d)}));
  if (r.calendar) tiles.push({cal: 1, k: r.next_event ? when(r.next_event_when) || "Next up" : "Next up", v: r.next_event || "Nothing booked", sub: ""});
  if (r.weather) {  // tap for the next few days
    const next = (s.forecast || []).find((d) => wxDay(d.date) !== "Today");
    tiles.push({wx: 1, k: "Weather", v: cap(r.weather), sub: next ? `${wxDay(next.date)}: ${wxCond(next.condition)}, ${wxTemps(next)}` : ""});
  }
  const halves = tiles.filter((t) => !t.music);  // an odd one out spans its row too, so there's never a gap
  if (halves.length % 2) halves[halves.length - 1].wide = true;
  const box = $("tiles");
  box.hidden = !tiles.length;
  box.className = `tiles n${Math.min(tiles.length, 9)}`;
  const red = new Set([...box.querySelectorAll(".tile.red")].map((t) => t.dataset.id));
  patch(box, tiles.map((t) => `<button class="tile${t.on ? " on" : ""}${t.music ? " music" : t.wide ? " wide" : ""}${red.has(t.id) ? " red" : ""}" ${t.id ? `data-id="${esc(t.id)}"` : t.wx ? 'data-wx="1"' : 'data-cal="1"'}><small>${esc(t.k)}</small>`
    + `<strong>${t.sw ? `<span class="sw" style="background:${t.sw};color:${t.sw}"></span>` : ""}${esc(t.v)}</strong>${t.sub ? `<em>${esc(t.sub)}</em>` : ""}`
    + `${t.lvl == null ? "" : `<span class="meter" aria-label="${esc(t.ml)} ${Math.round(t.lvl * 100)}%"><span class="fill" style="width:${Math.round(t.lvl * 100)}%"></span></span>`}${t.music ? MUSIC_ROW + SKIP : ""}</button>`).join(""));
  renderVolume(box, s);
}

function renderSugg(s) {
}

// ---------- weather ----------
// Now, the next few hours, then a row per day: Home Assistant's forecast, the same as the weather tools.
function renderWeather(s) {
  const days = s.forecast || [];
  patch($("hrs"), wxHours(s.hours || []));
  $("wxNow").innerHTML = `<b>${esc(s.room.weather ? cap(s.room.weather) : "No weather from Home Assistant")}</b>`;
  $("fcWrap").hidden = !days.length;
  patch($("fc"), days.map((d) => `<div class="item fd"><small>${esc(wxDay(d.date))}</small><b>${esc(wxCond(d.condition))}</b>`
    + `<span>${esc([wxTemps(d), wxRain(d)].filter(Boolean).join(" · "))}</span></div>`).join(""));
}
$("closeWeather").onclick = () => $("weather").classList.remove("open");
$("weather").addEventListener("click", (e) => { if (e.target.id === "weather") $("weather").classList.remove("open"); });

let loadedVersion = null, reloading = false;
function render(s) {
  state = s;
  if (loadedVersion && s.version && s.version !== loadedVersion) { if (!reloading) { reloading = true; reloadWhenUp(); } return; }  // Sterling was updated
  loadedVersion = loadedVersion || s.version;
  orb.setNodes(s.nodes);
  renderTiles(s);
  renderWeather(s);
  renderSugg(s);
  $("ver").textContent = s.version ? `Sterling ${s.version}` : "";
  renderStatus();
  renderInbox();
  renderJournal(s);
}
function renderStatus() {
  $("conn").textContent = statusText(linkState, state);
  $("dot").classList.toggle("on", linkState === "online" && !!state && state.room.online);
}

// ---------- inbox ----------
const STATUS = {queued: "Queued", running: "Building", testing: "Testing", deploying: "Deploying", done: "Done",
  failed: "Failed", rolled_back: "Rolled back", waiting: "Waiting (usage limit)", blocked: "Blocked", rejected: "Rejected"};
function renderInbox() {
  if (!state) return;
  const ap = state.approvals, rem = state.reminders;
  $("badge").hidden = !ap.length;
  $("badge").textContent = ap.length;
  patch($("approvals"), ap.length ? ap.map((a) => `<div class="item"><b>${esc(a.title)}</b><span class="detail">${esc(a.detail)}</span>
    <div class="acts"><button data-a="${a.id}" data-ok="0">Reject</button><button class="yes" data-a="${a.id}" data-ok="1">Approve</button></div></div>`).join("")
    : `<div class="none">Nothing waiting.</div>`);
  const up = state.upgrades || [];
  $("upWrap").hidden = !up.length;
  patch($("upgrades"), up.map((u) => `<div class="item"><b>${esc(u.title)}</b><span class="st-${esc(u.status)}">${esc(STATUS[u.status] || u.status)}${u.when ? ` · ${esc(u.when)}` : ""}</span>${u.summary ? `<p class="sum">${esc(u.summary)}</p>` : ""}</div>`).join(""));
  const pend = state.pending || [];  // things Sterling couldn't finish yet; it offers to pick them up again
  $("pendWrap").hidden = !pend.length;
  patch($("pending"), pend.map((m) => `<div class="item"><b>${esc(m.text)}</b><span>${esc(m.when)}</span></div>`).join(""));
  const miss = state.missed || [];  // newest first, at most 20, kept on the box only
  $("missWrap").hidden = !miss.length;
  patch($("missed"), miss.map((m) => `<div class="item"><b>${esc(m.text)}</b><span>${esc(m.when)}</span></div>`).join(""));
  renderIdeas();
  patch($("reminders"), rem.length ? rem.map((x) => `<div class="item row"><div><b>${esc(x.text)}</b>${x.when ? `<span>${esc(x.when)}</span>` : ""}</div><button class="done" data-r="${x.id}">Done</button></div>`).join("")
    : `<div class="none">No reminders.</div>`);
  const o = state.night_override;
  const choice = o === true ? "on" : o === false ? "off" : "auto";
  document.querySelectorAll("#night button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.v === choice));
  $("awayWrap").hidden = !state.room.devices.some((d) => d.kind === "light");
  document.querySelectorAll("#away button").forEach((b) => b.setAttribute("aria-pressed", (b.dataset.v === "on") === !!state.away_light));
  $("bedWrap").hidden = !("sleep" in (state.room.phone || {}));
  document.querySelectorAll("#bed button").forEach((b) => b.setAttribute("aria-pressed", (b.dataset.v === "on") === !!state.bed_light));
  $("vol").hidden = !renderVolume($("vol"), state);
}
bindVolume($("tiles"), (m) => link.send(m));  // music, in the Soundbar's tile
bindVolume($("vol"), (m) => link.send(m));    // Sterling's own voice
// Ideas: Sterling's own suggestions for upgrades. "Ask for this" turns one into a normal approval.
function renderIdeas() {
  const ideas = state.ideas || [], busy = !!state.ideas_busy;
  $("ideaWrap").hidden = !state.ideas_on;
  $("moreIdeas").disabled = busy;
  $("moreIdeas").textContent = busy ? "Thinking…" : "New ideas";
  patch($("ideas"), ideas.length ? ideas.map((i) => `<div class="item idea"><b>${esc(i.title)}</b>${i.why ? `<span>${esc(i.why)}</span>` : ""}
    <details><summary>Details</summary><p class="sum">${esc(i.details)}</p></details>
    <div class="acts"><button data-idea="${i.id}" data-do="dismiss">Not now</button><button class="yes" data-idea="${i.id}" data-do="propose">Ask for this</button></div></div>`).join("")
    : `<div class="none">${busy ? "Thinking up ideas…" : "No ideas right now."}</div>`);
}
$("moreIdeas").onclick = () => { link.send({t: "ideas"}); };

$("inboxBtn").onclick = () => $("inbox").classList.add("open");

// ---------- memory ----------
// Every fact and rule Sterling keeps about George, each one editable and deletable.
let memory = {facts: [], rules: []};
function memItem(kind, x) {
  return `<div class="item mem" data-kind="${kind}" data-id="${x.id}"><span class="t">${esc(x.text)}</span>${x.topic ? `<small>${esc(x.topic)}</small>` : ""}
    <div class="acts"><button data-m="edit">Edit</button><button data-m="delete">Delete</button></div></div>`;
}
function renderMemory(m) {
  memory = m || memory;
  $("rules").innerHTML = memory.rules.length ? memory.rules.map((r) => memItem("rule", r)).join("") : `<div class="none">No rules yet. Say "from now on…" to Sterling, or add one here.</div>`;
  $("facts").innerHTML = memory.facts.length ? memory.facts.map((f) => memItem("fact", f)).join("") : `<div class="none">Nothing yet. Sterling saves things you tell it about yourself.</div>`;
}
$("memBtn").onclick = () => $("memory").classList.add("open");
$("closeMemory").onclick = () => $("memory").classList.remove("open");
$("memory").addEventListener("click", (e) => {
  if (e.target.id === "memory") { $("memory").classList.remove("open"); return; }
  const b = e.target.closest("[data-m]");
  const it = b && b.closest(".item.mem");
  if (!it) return;
  const kind = it.dataset.kind, id = +it.dataset.id;
  if (b.dataset.m === "delete") {
    if (confirm(`Delete this ${kind}?`)) link.send({t: "mem", op: "delete", kind, id});
  } else if (b.dataset.m === "edit") {
    const old = (memory[kind === "fact" ? "facts" : "rules"].find((x) => x.id === id) || {}).text || "";
    it.innerHTML = `<textarea aria-label="Edit ${kind}">${esc(old)}</textarea><div class="acts"><button data-m="cancel">Cancel</button><button class="yes" data-m="save">Save</button></div>`;
    it.querySelector("textarea").focus();
  } else if (b.dataset.m === "save") {
    const text = it.querySelector("textarea").value.trim();
    if (text) link.send({t: "mem", op: "edit", kind, id, text});
  } else if (b.dataset.m === "cancel") renderMemory();
});
for (const [form, kind] of [["addRule", "rule"], ["addFact", "fact"]]) {
  $(form).addEventListener("submit", (e) => {
    e.preventDefault();
    const inp = $(form).querySelector("input"), text = inp.value.trim();
    if (text) { link.send({t: "mem", op: "add", kind, text}); inp.value = ""; }
  });
}
// ---------- work journal ----------
// George talks (or types, or dictates with the keyboard's mic) and Sterling writes it down; "End and save" tidies it
// into notes with a short title. Past entries newest first, searched by words and/or date; tap one for the notes and
// what he actually said. "Start my work journal" and "end journal" work by voice and in chat too.
let journal = {on: false, lines: []}, jMode = "", jReading = 0;   // jReading: the past entry last opened
const JNOW = {
  off: `<p class="hint">Say "start my work journal" to Sterling, or tap Start. Say "end journal" when you're done.</p><button class="newchat" data-j="start">Start an entry</button>`,
  busy: `<div class="none">Writing up your notes…</div>`,
  on: `<div class="item jlive"><b id="jSince"></b><div id="jLines"></div></div>`
    + `<textarea class="jtext" id="jText" rows="3" placeholder="Type, or tap the mic on your keyboard to dictate" aria-label="Journal text"></textarea>`
    + `<div class="acts"><button data-j="discard">Throw away</button><button data-j="add">Add</button><button class="yes" data-j="end">End and save</button></div>`,
};
function renderJournal(s) {
  journal = s.journal || journal;
  $("jRec").classList.toggle("on", !!journal.on);
  const m = journal.busy ? "busy" : journal.on ? "on" : "off";
  if (m !== jMode) { jMode = m; $("jNow").innerHTML = JNOW[m]; }   // only when it changes, so typing isn't lost
  if (m !== "on") return;
  $("jSince").textContent = `Recording since ${journal.since}${journal.jabra ? " · the Jabra is listening" : ""}`;
  $("jLines").innerHTML = journal.lines.length ? journal.lines.map((l) => `<p>${esc(l)}</p>`).join("") : `<span>Nothing yet.</span>`;
}
function listJournal() { link.send({t: "journal", op: "list", q: $("jQ").value.trim(), day: $("jDay").value}); }
function renderJournalList(m) {
  $("jList").innerHTML = m.entries.length ? m.entries.map((e) => `<button class="item jitem" data-je="${e.id}"><b>${esc(e.title)}</b><span>${esc(e.when)}</span>${e.preview ? `<em>${esc(e.preview)}</em>` : ""}</button>`).join("")
    : `<div class="none">${m.q || m.day ? "No entries match that." : "No entries yet."}</div>`;
}
function renderEntry(e) {
  jReading = e.id;
  $("jeT").textContent = e.title;
  $("jeBody").innerHTML = `<p class="jwhen">${esc(e.when)}</p><div class="jnotes">${esc(e.notes)}</div>`
    + `<details class="jtrans"><summary>Original transcript</summary><p>${esc(e.transcript)}</p></details>`;
  $("jEntry").classList.add("open");
}
$("journalBtn").onclick = () => { $("journal").classList.add("open"); listJournal(); };
$("closeJournal").onclick = () => $("journal").classList.remove("open");
$("closeEntry").onclick = () => $("jEntry").classList.remove("open");
$("jEntry").addEventListener("click", (e) => { if (e.target.id === "jEntry") $("jEntry").classList.remove("open"); });
$("jFind").addEventListener("submit", (e) => { e.preventDefault(); $("jQ").blur(); listJournal(); });
$("jDay").addEventListener("change", listJournal);
$("journal").addEventListener("click", (e) => {
  if (e.target.id === "journal") { $("journal").classList.remove("open"); return; }
  const it = e.target.closest("[data-je]");
  if (it) { link.send({t: "journal", op: "open", id: +it.dataset.je}); return; }
  const b = e.target.closest("[data-j]");
  if (!b) return;
  const act = b.dataset.j, text = $("jText")?.value.trim();
  if (act === "discard" && !confirm("Throw this entry away? Nothing will be saved.")) return;
  if ((act === "add" || act === "end") && text) { link.send({t: "journal", op: "add", text}); $("jText").value = ""; }
  if (act !== "add") link.send({t: "journal", op: act});
});

$("closeInbox").onclick = () => $("inbox").classList.remove("open");
$("inbox").addEventListener("click", (e) => {
  if (e.target.id === "inbox") { $("inbox").classList.remove("open"); return; }
  const a = e.target.closest("[data-a]");
  if (a) { link.send({t: "approve", id: +a.dataset.a, ok: a.dataset.ok === "1"}); toast(a.dataset.ok === "1" ? "Approved" : "Rejected"); return; }
  const i = e.target.closest("[data-idea]");
  if (i) { link.send({t: "idea", id: +i.dataset.idea, action: i.dataset.do}); return; }
  const r = e.target.closest("[data-r]");
  if (r) { link.send({t: "done", id: +r.dataset.r}); return; }
  const n = e.target.closest("#night button");
  if (n) { link.send({t: "night", on: n.dataset.v === "auto" ? null : n.dataset.v === "on"}); return; }
  const w = e.target.closest("#away button");
  if (w) { link.send({t: "away_light", on: w.dataset.v === "on"}); return; }
  const bed = e.target.closest("#bed button");
  if (bed) link.send({t: "bed_light", on: bed.dataset.v === "on"});
});

// ---------- pairing ----------
$("pairForm").addEventListener("submit", (e) => {
  e.preventDefault();
  savePin($("pin").value.trim());
  $("pinErr").hidden = true;
  link.retry();
});

// ---------- link ----------
const link = connect("phone", {
  onStatus: (st) => {
    linkState = st;
    if (st === "online") $("pair").hidden = true;
    renderStatus();
  },
  onAuthFail: () => {
    $("pair").hidden = false;
    $("pinErr").hidden = !savedPin();
    $("pin").focus();
  },
});

link.on("state", render)
  .on("history", (m) => {   // one chat's messages: Hey Sterling on connecting, or the chat just opened
    shown = m.chat || 0;
    if (shown) wantChat(shown);   // a new chat is the one to come back to
    log.clear();
    if (!m.messages.length) chat.innerHTML = `<div class="empty-chat" data-empty>${shown ? "New chat. Sterling still knows you." : "Say hello to Sterling."}</div>`;
    m.messages.forEach((x) => log.add(x.role, x.text, {extra: x.private ? "priv" : ""}));
    log.end();
    renderChats();
  })
  .on("chats", (m) => {
    chatList = m.chats || [];
    if (!chatList.some((c) => c.id === want)) wantChat(0);   // deleted
    if (want !== shown) link.send({t: "chat", op: "open", id: want});
    renderChats();
  })
  .on("delta", (m) => { if ((m.chat || 0) === shown) log.delta(m.text, priv()); })
  .on("step", (m) => { if ((m.chat || 0) === shown) log.step(m.text); })
  .on("split", (m) => { if ((m.chat || 0) === shown) log.split(priv()); })
  .on("busy", (m) => { if ((m.chat || 0) === shown) log.busy(m.on, m.steps || [], m.text || "", priv()); })
  .on("msg", (m) => {
    if ((m.chat || 0) !== shown) { if (m.role === "sterling") caption(plain(m.text)); return; }   // George switched chats while it answered
    log.msg(m, priv());
    if (m.role === "sterling") {
      caption(plain(m.text));
      if (app.classList.contains("home")) $("unread").classList.add("on");
    }
  })
  .on("mode", (m) => { setState(m.mode); })
  .on("route", (m) => orb.lightRoute(m.labels))
  .on("alert", (m) => {
    alertOn = true;
    orb.alert(m.label);
    if (m.device) document.querySelector(`.tile[data-id="${CSS.escape(m.device)}"]`)?.classList.add("red");
    setState(mode, `Alert: ${m.text}`, true);
    caption(m.text);
  })
  .on("upgrade", (m) => {
    if (!shown) addMsg("sterling", m.text, ["Claude Code"]);   // announcements belong to Hey Sterling
    caption(m.text); toast(m.text);
    if (app.classList.contains("home")) $("unread").classList.add("on");
  })
  .on("toast", (m) => toast(m.text))
  .on("memory", renderMemory)
  .on("journal_list", renderJournalList)
  .on("journal_entry", (m) => renderEntry(m.entry))
  .on("journal_saved", (m) => {   // new, or changed
    if ($("journal").classList.contains("open")) listJournal();
    if (m.id === jReading && $("jEntry").classList.contains("open")) link.send({t: "journal", op: "open", id: m.id});
  })
  .on("proactive", (m) => {
    if (!shown) addMsg("sterling", m.text, ["Unprompted"]);
    caption(m.text);
    if (app.classList.contains("home")) $("unread").classList.add("on");
  })
  .on("reminder", (m) => { orb.lightRoute(["Reminders", "Phone"]); caption(`Reminder: ${m.text}`); toast(`Reminder: ${m.text}`); });
