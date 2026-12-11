// Sterling phone app: home (orb + tiles) and chat. Everything comes live from Sterling core.
import {mountOrb} from "/s/shared/orb.js";
import {connect, esc, savePin, savedPin} from "/s/shared/link.js";
import {when, lightText, musicText, heatText, heatSub, statusText} from "/s/shared/fmt.js";

const $ = (id) => document.getElementById(id);
const app = $("app"), chat = $("chat");
const PRIV_KEY = "sterling.private";

let state = null, linkState = "connecting", mode = "idle", alertOn = false;
let isPrivate = false;
try { isPrivate = localStorage.getItem(PRIV_KEY) === "1"; } catch { /* ignore */ }

// ---------- orb ----------
const labels = new Map();
const orb = mountOrb($("cv"), $("orb"), {
  onAlertEnd: () => { alertOn = false; $("t-heat").classList.remove("red"); setState(mode); },
  onFrame: (list) => {
    const w = $("orb").clientWidth;
    list.forEach((n) => {
      let d = labels.get(n.label);
      if (!d) { d = document.createElement("div"); d.className = "lbl"; d.textContent = n.label; $("labels").appendChild(d); labels.set(n.label, d); }
      const show = n.front && (n.act > 0.15 || n.red);
      d.style.opacity = show ? Math.min(1, 0.4 + n.act) : 0;
      d.style.left = Math.max(44, Math.min(w - 44, n.x)) + "px";
      d.style.top = n.y + "px";
      d.classList.toggle("r", !!n.red);
    });
  },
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
  $("caption").textContent = text;
  $("caption").classList.add("show");
  capTimer = setTimeout(() => $("caption").classList.remove("show"), 5000);
}

let toastTimer;
function toast(text) {
  clearTimeout(toastTimer);
  $("toast").textContent = text;
  $("toast").classList.add("show");
  toastTimer = setTimeout(() => $("toast").classList.remove("show"), 2200);
}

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
function addMsg(role, text, chips = [], priv = false) {
  chat.querySelector(".empty-chat")?.remove();
  const d = document.createElement("div");
  d.className = `msg ${role === "user" ? "me" : "st"}${priv ? " priv" : ""}`;
  d.innerHTML = esc(text) + (chips.length ? `<div class="meta">${chips.map((c) => `<span class="chip${c === "Fast lane" ? " fast" : ""}">${esc(c)}</span>`).join("")}</div>` : "");
  chat.appendChild(d);
  chat.scrollTop = chat.scrollHeight;
}
function typing(on) {
  chat.querySelector(".typing")?.remove();
  if (on) { const t = document.createElement("div"); t.className = "typing"; t.textContent = "Sterling is thinking…"; chat.appendChild(t); chat.scrollTop = chat.scrollHeight; }
}
function send(text) {
  text = text.trim();
  if (!text) return;
  link.send({t: "say", text, private: isPrivate});
}
$("bar").addEventListener("submit", (e) => { e.preventDefault(); send($("inp").value); $("inp").value = ""; });
$("sugg").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) send(b.textContent); });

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
$("t-light").onclick = () => state && send(state.room.light_on ? "lights off" : "lights on");
$("t-music").onclick = () => state && send(state.room.music_playing ? "pause" : "play");
$("t-heat").onclick = () => send("heating up");
$("t-next").onclick = () => { view("chat"); send("what's next"); };

function render(s) {
  state = s;
  const r = s.room;
  if (s.names) {
    $("k-light").textContent = s.names.light; $("k-heat").textContent = s.names.heating; $("k-music").textContent = s.names.media;
    orb.setNames(s.names);
  }
  $("v-light").textContent = lightText(r);
  $("t-light").classList.toggle("on", r.light_on);
  $("v-music").textContent = musicText(r);
  $("t-music").classList.toggle("on", r.music_playing);
  $("v-heat").textContent = heatText(r);
  $("v-heatsub").textContent = heatSub(r);
  $("v-next").textContent = r.next_event ? `${r.next_event}` : "Nothing booked";
  $("k-next").textContent = r.next_event ? when(r.next_event_when) || "Next up" : "Next up";
  renderStatus();
  renderInbox();
}
function renderStatus() {
  $("conn").textContent = statusText(linkState, state);
  $("dot").classList.toggle("on", linkState === "online" && !!state && state.room.online);
}

// ---------- inbox ----------
function renderInbox() {
  if (!state) return;
  const ap = state.approvals, rem = state.reminders;
  $("badge").hidden = !ap.length;
  $("badge").textContent = ap.length;
  $("approvals").innerHTML = ap.length ? ap.map((a) => `<div class="item"><b>${esc(a.title)}</b><span>${esc(a.detail)}</span>
    <div class="acts"><button data-a="${a.id}" data-ok="0">Reject</button><button class="yes" data-a="${a.id}" data-ok="1">Approve</button></div></div>`).join("")
    : `<div class="none">Nothing waiting.</div>`;
  $("reminders").innerHTML = rem.length ? rem.map((x) => `<div class="item row"><div><b>${esc(x.text)}</b>${x.when ? `<span>${esc(x.when)}</span>` : ""}</div><button class="done" data-r="${x.id}">Done</button></div>`).join("")
    : `<div class="none">No reminders.</div>`;
  const o = state.night_override;
  const choice = o === true ? "on" : o === false ? "off" : "auto";
  document.querySelectorAll("#night button").forEach((b) => b.setAttribute("aria-pressed", b.dataset.v === choice));
}
$("inboxBtn").onclick = () => $("inbox").classList.add("open");
$("closeInbox").onclick = () => $("inbox").classList.remove("open");
$("inbox").addEventListener("click", (e) => {
  if (e.target.id === "inbox") { $("inbox").classList.remove("open"); return; }
  const a = e.target.closest("[data-a]");
  if (a) { link.send({t: "approve", id: +a.dataset.a, ok: a.dataset.ok === "1"}); toast(a.dataset.ok === "1" ? "Approved" : "Rejected"); return; }
  const r = e.target.closest("[data-r]");
  if (r) { link.send({t: "done", id: +r.dataset.r}); return; }
  const n = e.target.closest("#night button");
  if (n) link.send({t: "night", on: n.dataset.v === "auto" ? null : n.dataset.v === "on"});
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
  .on("history", (m) => {
    chat.innerHTML = "";
    if (!m.messages.length) chat.innerHTML = `<div class="empty-chat">Say hello to Sterling.</div>`;
    m.messages.forEach((x) => addMsg(x.role, x.text, [], x.private));
  })
  .on("msg", (m) => {
    typing(false);
    addMsg(m.role, m.text, m.chips || [], isPrivate);
    if (m.role === "sterling") {
      caption(m.text);
      if (app.classList.contains("home")) $("unread").classList.add("on");
    }
  })
  .on("mode", (m) => { setState(m.mode); typing(m.mode === "thinking"); })
  .on("route", (m) => orb.lightRoute(m.labels))
  .on("alert", (m) => {
    alertOn = true;
    orb.alert(m.label);
    if (m.label === "Heating") $("t-heat").classList.add("red");
    setState(mode, `Alert: ${m.text}`, true);
    caption(m.text);
  })
  .on("reminder", (m) => { orb.lightRoute(["Reminders", "Phone"]); caption(`Reminder: ${m.text}`); toast(`Reminder: ${m.text}`); });
