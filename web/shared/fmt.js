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

const NOT_SET_UP = "Not set up";
export const lightText = (r) => (r.has_light === false ? NOT_SET_UP : r.light_on ? `On · ${r.brightness}%` : "Off");
export const musicText = (r) => (r.has_media === false ? NOT_SET_UP : r.music_playing ? (r.track || "Playing") : "Paused");
export const heatText = (r) => (r.has_heating === false ? NOT_SET_UP : r.heating_current == null ? "–" : `${fmtDeg(r.heating_current)}`);
export const heatSub = (r) => (r.has_heating === false || r.heating_target == null ? "" : `set to ${fmtDeg(r.heating_target)}`);
export const fmtDeg = (n) => `${Math.round(n * 10) / 10}°`;

export function statusText(link, s) {
  if (link === "offline" || link === "connecting") return "Reconnecting…";
  if (!s) return "Connecting…";
  if (s.demo) return "Demo mode";
  if (!s.room.online) return "Home Assistant offline";
  return "Room online";
}
