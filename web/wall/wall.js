// Sterling wall dashboard: shows the room, mirrors phone chats silently, speaks only for voice.
import {mountOrb} from "/s/shared/orb.js";
import {connect, esc} from "/s/shared/link.js";
import {when, lightText, musicText, heatText, heatSub} from "/s/shared/fmt.js";

const $ = (id) => document.getElementById(id);
const stage = $("stage");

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
  $("date").textContent = d.toLocaleDateString("en-GB", {weekday: "long", day: "numeric", month: "long"});
}
tick();
setInterval(tick, 5000);

// Orb + labels for whichever nodes are lit.
const labels = new Map();
let mode = "idle", alertOn = false;
const orb = mountOrb($("cv"), $("orb"), {
  zoom: 0.92,
  maxPixelRatio: 1,
  onAlertEnd: () => { alertOn = false; $("w-heat").classList.remove("red"); setState(mode); },
  onFrame: (list) => list.forEach((n) => {
    let d = labels.get(n.label);
    if (!d) { d = document.createElement("div"); d.className = "lbl"; d.textContent = n.label; $("labels").appendChild(d); labels.set(n.label, d); }
    const show = n.front && (n.act > 0.15 || n.red);
    d.style.opacity = show ? Math.min(1, 0.45 + n.act) : 0;
    d.style.left = n.x + "px";
    d.style.top = n.y + "px";
    d.classList.toggle("r", !!n.red);
  }),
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
function caption(said, reply) {
  clearTimeout(capTimer);
  $("said").textContent = said ? `"${said}"` : "";
  $("reply").textContent = reply || "";
  $("said").classList.toggle("show", !!said);
  $("reply").classList.toggle("show", !!reply);
  capTimer = setTimeout(() => { $("said").classList.remove("show"); $("reply").classList.remove("show"); }, 8000);
}

let phoneTimer;
function phoneCard(q, a) {
  clearTimeout(phoneTimer);
  $("pq").textContent = q;
  $("pa").textContent = a || "…";
  $("phone").classList.add("show");
  if (a) phoneTimer = setTimeout(() => $("phone").classList.remove("show"), 9000);
}

// Live data.
let last = null, linkState = "connecting";
function render(s) {
  last = s;
  const r = s.room;
  if (s.names) {
    $("k-light").textContent = s.names.light; $("k-heat").textContent = s.names.heating; $("k-music").textContent = s.names.media;
    orb.setNames(s.names);
  }
  $("light").textContent = lightText(r);
  $("music").textContent = musicText(r);
  $("heat").textContent = heatText(r);
  $("heatSub").textContent = heatSub(r);
  $("next").textContent = r.next_event || "Nothing booked";
  $("nextWhen").textContent = r.next_event ? when(r.next_event_when) : "";
  $("rems").innerHTML = s.reminders.length
    ? s.reminders.slice(0, 3).map((x) => `<div class="rem">${esc(x.text)}${x.when ? `<small>${esc(x.when)}</small>` : ""}</div>`).join("")
    : `<div class="none">None</div>`;
  $("appr").hidden = !s.approvals.length;
  $("apprN").textContent = s.approvals.length;
  stage.classList.toggle("night", !!s.night);
  const badge = s.demo ? "Demo mode" : !r.online ? "Home Assistant offline" : "";
  $("badge").hidden = !badge;
  $("badge").textContent = badge;
}

const link = connect("wall", {
  onStatus: (st) => { linkState = st; $("conn").hidden = st === "online"; },
});

link.on("state", render)
  .on("mode", (m) => setState(m.mode))
  .on("route", (m) => orb.lightRoute(m.labels))
  .on("convo", (m) => phoneCard(m.q, m.a))
  .on("msg", (m) => {  // only arrives when the wall itself asked (voice)
    if (m.role === "user") { caption(m.text, ""); return; }
    caption($("said").textContent.replace(/^"|"$/g, ""), m.text);
    if (m.speak) { setState("speaking"); setTimeout(() => mode === "speaking" && setState("idle"), 2500); }
  })
  .on("alert", (m) => {
    alertOn = true;
    orb.alert(m.label);
    if (m.label === "Heating") $("w-heat").classList.add("red");
    setState(mode, `Alert: ${m.text}`, true);
    caption("", m.text);
  })
  .on("reminder", (m) => { orb.lightRoute(["Reminders"]); caption("", `Reminder: ${m.text}`); });

// Keep the screen awake where the browser allows it.
async function wake() { try { await navigator.wakeLock?.request("screen"); } catch { /* not allowed */ } }
wake();
document.addEventListener("visibilitychange", () => document.visibilityState === "visible" && wake());
