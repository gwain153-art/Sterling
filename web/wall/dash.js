// The wall's dashboard: the clock, the calendar and reminders on the left, one tile per connected device, the weather,
// mail and upgrades on the right. Nothing that isn't connected is shown.
import {esc} from "/s/shared/link.js";
import {when, devText, devSub, devOn, tapAction, devLevel, devColour, devMeterLabel, readMs, roll, patch, SKIP, MUSIC_ROW, isMusic, skipOnce, wxCond, wxDay, wxTemps, wxRain} from "/s/shared/fmt.js";
import {bindSliders, renderSliders, volumes} from "/s/shared/slider.js";
import {plain} from "/s/shared/md.js";
import {ICON} from "/s/shared/things.js";

const $ = (id) => document.getElementById(id);
const UP_STATUS = {queued: "Queued", running: "Building", testing: "Testing", deploying: "Deploying", done: "Done",
  failed: "Failed", rolled_back: "Rolled back", waiting: "Waiting (usage limit)", blocked: "Blocked"};
const BUSY = new Set(["queued", "running", "testing", "deploying", "waiting"]), BAD = new Set(["failed", "rolled_back", "blocked"]);

/** The clocks. The seconds are only on the dashboard, so nothing on the screen changes every second in Calm. */
export function startClock(onDash) {
  let timer = 0;
  function tick() {
    clearTimeout(timer);
    const d = new Date(), hm = d.toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"}), day = d.toLocaleDateString("en-GB", {weekday: "long", day: "numeric", month: "long"});
    for (const [id, v] of [["time", hm], ["bigTime", hm], ["date", day], ["bigDate", day]]) if ($(id).textContent !== v) $(id).textContent = v;
    if (onDash()) $("sec").textContent = String(d.getSeconds()).padStart(2, "0");
    timer = setTimeout(tick, 20 + (onDash() ? 1000 - d.getMilliseconds() : 60000 - d.getSeconds() * 1000 - d.getMilliseconds()));
  }
  tick();
  return tick;
}

// One tile per device. The music speaker's has the music slider in place of its meter.
function devices(s) {
  const r = s.room, box = $("devs"), cold = new Map((s.alerts || []).map((a) => [a.device, a.text]));
  box.className = `devs n${Math.min(r.devices.length, 9)}`;
  patch(box, r.devices.map((d) => {
    const music = isMusic(s, d), sub = cold.has(d.id) ? "Alert: colder than it should be" : devSub(d), lvl = music ? null : devLevel(d), sw = devColour(d);
    const meter = lvl == null ? "" : `<div class="meter" aria-label="${esc(devMeterLabel(d))}"><div class="track"><div class="fill" style="width:${Math.round(lvl * 100)}%"></div></div><b>${d.kind === "heating" ? esc(devText(d)) : Math.round(lvl * 100) + "%"}</b></div>`;
    return `<button class="tile${devOn(d) ? " on" : ""}${cold.has(d.id) ? " red" : ""}" data-id="${esc(d.id)}"><div class="k">${esc(d.name)}</div>`
      + `<div class="row1"><div class="v">${esc(devText(d))}</div>${music ? SKIP : ""}${sw ? `<span class="sw" style="background:${sw}"></span>` : ""}</div>`
      + `${sub ? `<div class="sub">${esc(sub)}</div>` : ""}${music ? MUSIC_ROW : meter}<span class="more" role="button" aria-label="${esc(d.name)} up close">${ICON.on}</span></button>`;
  }).join(""));
}

function agenda(on, items) {
  $("w-cal").hidden = !on;
  patch($("agenda"), items.length
    ? items.map((e, i) => `<div class="ev${i ? "" : " first"}"><small>${esc(when(e.start) + (e.all_day && String(e.start).includes("T") ? ", all day" : ""))}</small><b>${esc(e.summary || "Busy")}</b></div>`).join("")
    : `<div class="none">Nothing in the next 3 days</div>`);
}
function mailWhen(iso) {
  if (!iso) return "";
  const t = new Date(iso);
  return t.toDateString() === new Date().toDateString() ? t.toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"}) : t.toLocaleDateString("en-GB", {day: "numeric", month: "short"});
}
function mail(m) {
  $("w-mail").hidden = m.status === "not set up" && !m.items.length;
  $("w-mail").classList.toggle("full", m.status !== "needs connecting" && m.items.length > 0);
  patch($("mail"), m.status === "needs connecting" ? `<div class="warn soft">Google sign-in has lapsed.<br>Reconnect on this screen: <b>localhost:8000/gmail/connect</b></div>`
    : m.items.length ? m.items.map((x) => `<div class="ml${x.unread ? " unread" : ""}"><b><span class="who">${esc(x.from)}</span><i>${esc(mailWhen(x.when))}</i></b>${x.subject ? `<span class="subj">${esc(x.subject)}</span>` : ""}</div>`).join("")
    : `<div class="none">Inbox clear</div>`);
}
function weather(now, days) {   // now: "Cloudy, 8°C", already tidied by Sterling
  $("w-wx").hidden = !now && !days.length;
  $("wxNow").hidden = !now;
  $("wxNow").textContent = now.charAt(0).toUpperCase() + now.slice(1);
  patch($("fc"), days.map((d) => `<div class="fd"><small>${esc(wxDay(d.date))}</small><b>${esc(wxCond(d.condition))}</b><em>${esc(wxRain(d))}</em><i>${esc(wxTemps(d))}</i></div>`).join(""));
}

/** Everything on the dashboard, from the latest the core has said. */
export function renderDash(s) {
  devices(s);
  renderSliders($("devs"), volumes(s));                                  // the music, in the speaker's tile
  $("w-vol").hidden = !renderSliders($("w-vol"), volumes(s));            // Sterling's voice
  agenda(s.calendar_on ?? s.room.calendar, s.agenda || []);
  mail(s.mail || {status: "not set up", items: []});
  weather(s.room.weather || "", s.forecast || []);
  $("w-rem").hidden = !s.reminders.length;                               // no empty panel
  patch($("rems"), s.reminders.slice(0, 3).map((x) => `<div class="rem">${esc(x.text)}${x.when ? `<small>${esc(x.when)}</small>` : ""}</div>`).join(""));
  // Upgrades: only while one is going, or finished in the last 12 hours; at most two.
  const recent = Date.now() / 1000 - 12 * 3600, ups = (s.upgrades || []).filter((u) => BUSY.has(u.status) || (u.updated || 0) > recent).slice(0, 2);
  $("w-up").hidden = !ups.length;
  patch($("ups"), ups.map((u) => `<div class="up ${BUSY.has(u.status) ? "busy" : BAD.has(u.status) ? "bad" : ""}"><b>${esc(u.title)}</b><small><i>${esc(UP_STATUS[u.status] || u.status)}</i>${u.when ? `, ${esc(u.when)}` : ""}</small></div>`).join(""));
  $("ver").textContent = s.version || "";
  const area = s.area || "Home";
  $("where").textContent = area.charAt(0).toUpperCase() + area.slice(1);
  fitPhone();
}

// ---------- a chat on his phone, copied here silently ----------
let phoneTimer = 0;
export function phoneCard(q, a) {
  clearTimeout(phoneTimer);
  $("pq").textContent = q;
  $("pa").textContent = a ? plain(a) : "…";
  $("phone").classList.add("show");
  fitPhone();
  const writing = !a || a.endsWith(" …"), ms = Math.max(9000, readMs(a || ""));
  roll($("pa"), writing, ms);
  if (a) phoneTimer = setTimeout(hidePhone, ms);
}
export function hidePhone() { clearTimeout(phoneTimer); $("phone").classList.remove("show"); fitPhone(); }
// The left column is a fixed height: while the phone card needs the room, reminders and then the calendar step aside.
function fitPhone() {
  const col = $("leftCol"), full = () => col.scrollHeight > col.clientHeight + 1;
  col.classList.remove("tight", "tighter");
  if (!$("phone").classList.contains("show") || $("phone").parentNode !== col) return;
  if (full()) col.classList.add("tight");
  if (full()) col.classList.add("tighter");
}
/** Where the card goes: the dashboard's left column, or under the clock in Calm. */
export function placePhone(dash) {
  const home = $(dash ? "leftCol" : "under");
  if ($("phone").parentNode !== home) { home.append($("phone")); fitPhone(); }
}

/** state(): the latest from the core. close(id): show that device up close. */
export function bindDash({state, send, close}) {
  $("devs").addEventListener("click", (e) => {   // a tile does the same as a tap on the phone
    const t = e.target.closest(".tile");
    if (t && e.target.closest(".skip")) return skipOnce(() => send({t: "skip"}));   // the speaker's skip button, not a tap on its tile
    if (t && e.target.closest(".more")) return close(t.dataset.id);
    if (e.target.closest(".vrow")) return;   // the music slider and its volume buttons
    const d = t && state()?.room.devices.find((x) => x.id === t.dataset.id);
    if (d) send({t: "device", ...tapAction(d)});
  });
  const sliders = {set: (which, percent) => send({t: "volume", which, percent}), nudge: (id, action) => send({t: "device", id, action})};
  bindSliders($("devs"), sliders);
  bindSliders($("w-vol"), sliders);
}
