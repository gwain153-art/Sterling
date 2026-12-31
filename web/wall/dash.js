// The wall's dashboard: the clock, the calendar, reminders and upgrades on the left, one tile per connected device, the
// weather and mail on the right. Nothing that isn't connected is shown.
import {esc} from "/s/shared/link.js";
import {cap, IDEAS_FAILED, when, devText, tileSub, devOn, tapAction, devLevel, devColour, devMeterLabel, readMs, roll, patch, SKIP, MUSIC_ROW, isMusic, skipOnce, upBusy, upFirst, upLine, wxCond, wxDay, wxHours, wxTemps, wxRain} from "/s/shared/fmt.js";
import {bindSliders, renderSliders, volumes} from "/s/shared/slider.js";
import {plain} from "/s/shared/md.js";
import {ICON} from "/s/shared/things.js";

const $ = (id) => document.getElementById(id);
const BAD = new Set(["failed", "rolled_back", "blocked"]);

// One tile per device. The music speaker's has the music slider in place of its meter.
function devices(s) {
  const r = s.room, box = $("devs"), cold = new Map((s.alerts || []).map((a) => [a.device, a.text]));
  box.className = `devs n${Math.min(r.devices.length, 9)}`;
  patch(box, r.devices.map((d) => {
    const music = isMusic(s, d), sub = cold.has(d.id) && s.room.online ? "Alert: colder than it should be" : tileSub(s, d), lvl = music ? null : devLevel(d), sw = devColour(d);
    const meter = lvl == null ? "" : `<div class="meter" aria-label="${esc(devMeterLabel(d))}"><div class="track"><div class="fill" style="width:${Math.round(lvl * 100)}%"></div></div><b>${d.kind === "heating" ? esc(devText(d)) : Math.round(lvl * 100) + "%"}</b></div>`;
    return `<button class="tile${devOn(d) ? " on" : ""}${cold.has(d.id) ? " red" : ""}" data-id="${esc(d.id)}"><div class="k">${esc(cap(d.name))}</div>`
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
function weather(now, hours, days) {   // now: "Cloudy, 8°C", already tidied by Sterling
  $("w-wx").hidden = !now && !days.length;
  $("wxNow").hidden = !now;
  $("wxNow").textContent = cap(now);
  patch($("hrs"), wxHours(hours));
  patch($("fc"), days.map((d) => `<div class="fd"><small>${esc(wxDay(d.date))}</small><b>${esc(wxCond(d.condition))}</b><em>${esc(wxRain(d))}</em><i>${esc(wxTemps(d))}</i></div>`).join(""));
}

/** Everything on the dashboard but the clock, from the latest the core has said. */
export function renderDash(s) {
  devices(s);
  renderSliders($("devs"), volumes(s));                                  // the music, in the speaker's tile
  $("w-vol").hidden = !renderSliders($("w-vol"), volumes(s));            // Sterling's voice
  agenda(s.calendar_on ?? s.room.calendar, s.agenda || []);
  mail(s.mail || {status: "not set up", items: []});
  weather(s.room.weather || "", s.hours || [], s.forecast || []);
  $("w-rem").hidden = !s.reminders.length;                               // no empty panel
  patch($("rems"), s.reminders.slice(0, 3).map((x) => `<div class="rem">${esc(x.text)}${x.when ? `<small>${esc(x.when)}</small>` : ""}</div>`).join(""));
  const ups = upFirst(s.upgrades || []).slice(0, 3), job = s.ideas_job || {};
  const ideas = job.state === "running" ? `<div class="up busy" data-key="ideas"><b>Upgrade ideas</b><small>Thinking up ideas</small></div>`
    : job.state === "failed" ? `<div class="up bad ideas" data-key="ideas"><b>${IDEAS_FAILED}</b><small>${esc(job.error)}</small></div>` : "";
  $("w-up").hidden = !ups.length && !ideas;
  patch($("ups"), ideas + ups.map((u) => `<div class="up${upBusy(u) ? " busy" : BAD.has(u.status) ? " bad" : ""}"><b>${esc(u.title)}</b><small>${esc(upLine(u))}</small></div>`).join(""));
  $("ver").textContent = s.version || "";
  const area = s.area || "Home";
  $("where").textContent = cap(area);
  fitLeft();
}

// ---------- a chat on his phone, copied here silently ----------
let phoneTimer = 0;
export function phoneCard(q, a) {
  clearTimeout(phoneTimer);
  $("pq").textContent = q;
  $("pa").textContent = a ? plain(a) : "…";
  $("phone").classList.add("show");
  fitLeft();
  const writing = !a || a.endsWith(" …"), ms = Math.max(9000, readMs(a || ""));
  roll($("pa"), writing, ms);
  if (a) phoneTimer = setTimeout(hidePhone, ms);
}
export function hidePhone() { clearTimeout(phoneTimer); $("phone").classList.remove("show"); fitLeft(); }
// The left column is a fixed height. When it's full, the older upgrades make way; and while the phone card needs the room, so
// do the rest of them, then the reminders, then the calendar.
const LESS = ["ups2", "ups1"], FOR_PHONE = ["ups0", "tight", "tighter"];
function fitLeft() {
  const col = $("leftCol"), phone = $("phone").classList.contains("show") && $("phone").parentNode === col;
  col.classList.remove(...LESS, ...FOR_PHONE);
  for (const step of phone ? [...LESS, ...FOR_PHONE] : LESS) if (col.scrollHeight > col.clientHeight + 1) col.classList.add(step);
}
/** Where the card goes: the dashboard's left column, or under the clock in Calm. */
export function placePhone(dash) {
  const home = $(dash ? "leftCol" : "under");
  if ($("phone").parentNode !== home) { home.append($("phone")); fitLeft(); }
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
