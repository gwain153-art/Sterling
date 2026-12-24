// What he asked about, beside Sterling while they talk. Each is made only from what a tool really brought back (see
// hub.shown): nothing appears because it was asked for, only because it came.
import {esc} from "./link.js";
import {when, wxCond, wxDay, wxRain, wxTemps} from "./fmt.js";

const MOST = 5;
const more = (n) => (n > MOST ? `<p class="left">and ${n - MOST} more</p>` : "");
const line = (a, b, c = "") => `<li><small>${esc(a)}</small><b>${esc(b)}</b>${c ? `<em>${esc(c)}</em>` : ""}</li>`;
const list = (items, row, none) => (items.length ? `<ul>${items.slice(0, MOST).map(row).join("")}</ul>${more(items.length)}` : `<p class="left">${none}</p>`);

/** The forecast, a line a day. */
export const wxDays = (days) => `<ul class="days" data-key="days">${days.map((d) => `<li><small>${esc(wxDay(d.date))}</small><b>${esc(wxCond(d.condition))}</b><em>${esc(wxRain(d))}</em><i>${esc(wxTemps(d))}</i></li>`).join("")}</ul>`;

const KIND = {
  calendar: (c) => ["Calendar", list(c.items, (e) => line(when(e.day) + (e.all_day && String(e.day).includes("T") ? ", all day" : ""), e.title || "Busy", e.where), "Nothing booked")],
  weather: (c) => ["Weather", (c.now ? `<p class="lead">${esc(c.now.charAt(0).toUpperCase() + c.now.slice(1))}</p>` : "")
    + (c.days?.length ? wxDays(c.days.slice(0, 5)) : "")],
  reminders: (c) => ["Reminders", list(c.items, (r) => line(r.when || (r.day ? when(r.day) : ""), r.title), "No reminders")],
  alarms: (c) => ["Alarms", list(c.items, (a) => line("", a.title), "No alarms set")],
};
/** True for a card there's a way to show here (what's playing goes to the soundbar instead). */
export const showable = (card) => !!card && card.kind in KIND;
export const cardHtml = (card) => { const [name, body] = KIND[card.kind](card); return `<section class="card" data-key="${card.kind}"><h2>${name}</h2>${body}</section>`; };
