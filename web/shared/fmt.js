// Shared formatting for both apps.
const DAY = 86400000;

export function when(iso) {
  if (!iso) return "";
  const t = new Date(iso);
  if (isNaN(t)) return "";
  const dateOnly = !String(iso).includes("T");
  const today = new Date(); today.setHours(0, 0, 0, 0);
  const d = new Date(t); d.setHours(0, 0, 0, 0);
  const diff = Math.round((d - today) / DAY);
  const day = diff === 0 ? "Today" : diff === 1 ? "Tomorrow" : t.toLocaleDateString("en-GB", {weekday: "short", day: "numeric", month: "short"});
  return dateOnly ? day : `${day} ${t.toLocaleTimeString("en-GB", {hour: "2-digit", minute: "2-digit"})}`;
}

// Device tiles. Every device here was discovered from Home Assistant; nothing is assumed.
export const fmtDeg = (n) => `${Math.round(n * 10) / 10}°`;
export function devText(d) {
  if (d.kind === "light") return d.on ? `On · ${d.brightness}%` : "Off";
  if (d.kind === "media") return d.playing ? (d.track || "Playing") : "Paused";
  if (d.kind === "heating") return d.current == null ? "–" : fmtDeg(d.current);
  return "";
}
// Speakers show the last command Sterling sent (e.g. "Last sent: pause, 5 min ago"), not live speaker state.
export const devSub = (d) => (d.kind === "heating" && d.target != null ? `set to ${fmtDeg(d.target)}`
  : d.kind === "media" ? (d.last_sent || "") : "");
export const devOn = (d) => (d.kind === "light" ? d.on : d.kind === "media" ? d.playing : false);
// What a tap on a tile does (the same on the phone and the wall).
export const devAction = (d) => ({id: d.id, action: d.kind === "heating" ? "up" : "toggle"});
// Speaker tiles get a small volume pair. Spans, because the tile itself is already a button.
export const volButtons = (d) => (d.kind === "media"
  ? `<span class="vol"><span role="button" data-vol="volume_down" aria-label="Volume down">−</span><span role="button" data-vol="volume_up" aria-label="Volume up">+</span></span>`
  : "");
// What a tap does, including a tap on the volume pair.
export const tapAction = (d, target) => {
  const v = target.closest("[data-vol]");
  return v ? {id: d.id, action: v.dataset.vol} : devAction(d);
};

export function statusText(link, s) {
  if (link === "offline" || link === "connecting") return "Reconnecting…";
  if (!s) return "Connecting…";
  if (s.demo) return "Demo mode";
  if (!s.room.online) return "Home Assistant offline";
  return "Room online";
}
