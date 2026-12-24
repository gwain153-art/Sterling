// The one or two lines in Calm: what matters now, most pressing first. Nothing is made up to fill the space, and in
// private mode there's nothing about him: only the buttons for an alarm that's going off.
import {when, wxCond, wxDay, wxTemps} from "./fmt.js";

const HOUR = 3600000;

/** [{id, text, more, alert, open, acts}], at most two. open: what a tap on it opens. acts: its buttons, [action, words]. */
export function nowLines(s, now = new Date()) {
  if (!s) return [];
  const out = [], soon = (iso, hours) => new Date(iso) - now < hours * HOUR;
  if (s.ringing) out.push({id: "ring", text: "Alarm", acts: [["snooze", "Snooze"], ["stop", "Stop"]]});   // the whole room can hear it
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
