// The one or two lines in Calm: what matters now, most pressing first. Nothing is made up to fill the space, and in
// private mode there's nothing about him: only the buttons for an alarm that's going off.
import {esc} from "./link.js";
import {when, wxCond, wxDay, wxTemps} from "./fmt.js";
import {DASH} from "./views.js";

const HOUR = 3600000;

/** [{id, text, more, alert, open, acts}], at most two. open: what a tap on it opens. acts: its buttons, [action, words]. */
export function nowLines(s, now = new Date()) {
  if (!s) return [];
  const out = [], soon = (iso, hours) => new Date(iso) - now < hours * HOUR;
  if (s.ringing) return [{id: "ring", text: "Alarm", acts: [["snooze", "Snooze"], ["stop", "Stop"]]}];   // nothing else matters, and the whole room can hear it
  if (s.private) return out;
  if (s.journal?.on) out.push({id: "rec", text: "Writing down what you say", more: "Work journal", open: "journal"});
  for (const a of s.alerts || []) out.push({id: `alert-${a.device}`, text: a.text, more: "Alert", alert: true});
  const asks = s.approvals || [];
  if (asks.length) out.push({id: "asks", text: asks.length === 1 ? asks[0].title : `${asks.length} things need your OK`, more: asks.length === 1 ? "Needs your OK" : "", open: "approvals"});
  for (const r of s.reminders || []) if (r.due && soon(r.due * 1000, 2)) out.push({id: `rem-${r.id}`, text: r.text, more: r.when});
  const ev = (s.agenda || []).find((e) => soon(e.start, 20) && (!e.all_day || new Date(e.start).toDateString() === now.toDateString() || soon(e.start, 12)));
  if (ev) out.push({id: "event", text: ev.summary || "Busy", more: when(ev.start) + (ev.all_day ? ", all day" : "")});
  const h = now.getHours(), first = (s.alarms || [])[0], today = (s.forecast || []).find((d) => wxDay(d.date) === "Today");
  if (first && (h >= 20 || h < 9) && soon(first.next, 14)) out.push({id: "alarm", text: `Alarm ${first.time}`, more: first.snooze ? "Snoozed" : "", open: "bed"});
  if (today && h >= 5 && h < 11) out.push({id: "wx", text: wxCond(today.condition), more: wxTemps(today), open: "window"});
  return out.slice(0, 2);
}
/** The lines as HTML. A tap on one opens what it's about ([data-open]); an alarm has its own buttons ([data-alarm]). */
export const linesHtml = (lines) => lines.map((l) => (l.acts
  ? `<div class="now" data-key="${esc(l.id)}"><b>${esc(l.text)}</b><div>${l.acts.map(([op, words], i) => `<button class="btn${i ? " go" : ""}" data-alarm="${op}">${words}</button>`).join("")}</div></div>`
  : `<button class="now${l.alert ? " warn" : ""}" data-key="${esc(l.id)}" data-open="${l.open || DASH}"><b>${esc(l.text)}</b>${l.more ? `<small>${esc(l.more)}</small>` : ""}</button>`)).join("");

/** The clocks on the page. seconds(): are they showing? Only then does anything change every second. Returns tick(), to do it now. */
export function startClock(seconds = () => false) {
  const put = (id, v) => { const el = document.getElementById(id); if (el && el.textContent !== v) el.textContent = v; };
  let timer = 0;
  function tick() {
    clearTimeout(timer);
    const d = new Date(), hm = d.toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"}), day = d.toLocaleDateString("en-GB", {weekday: "long", day: "numeric", month: "long"});
    for (const [id, v] of [["time", hm], ["bigTime", hm], ["date", day], ["bigDate", day]]) put(id, v);
    if (seconds()) put("sec", String(d.getSeconds()).padStart(2, "0"));
    timer = setTimeout(tick, 20 + (seconds() ? 1000 - d.getMilliseconds() : 60000 - d.getSeconds() * 1000 - d.getMilliseconds()));
  }
  tick();
  document.addEventListener("visibilitychange", () => document.visibilityState === "visible" && tick());   // timers wait while a page is away
  return tick;
}
