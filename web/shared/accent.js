// The accent: the colour of text and controls, taken from the lamp. Same hue, one lightness, and never very colourful,
// so it's always easy to read and a full red lamp gives a soft pink that can't be mistaken for an alert.
import {LOOK} from "./look.js";
import {devColour} from "./fmt.js";

const lin = (v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4);
const gam = (v) => (v <= 0.0031308 ? v * 12.92 : 1.055 * Math.max(v, 0) ** (1 / 2.4) - 0.055);

/** "#rrggbb" or "rgb(r,g,b)" as [r, g, b], 0 to 1. */
export function rgb(css) {
  if (css[0] === "#") return [1, 3, 5].map((i) => parseInt(css.slice(i, i + 2), 16) / 255);
  return css.match(/[\d.]+/g).slice(0, 3).map((x) => Number(x) / 255);
}
export const linear = (css) => rgb(css).map(lin);
export const hex = (c) => "#" + c.map((v) => Math.round(Math.min(1, Math.max(0, v)) * 255).toString(16).padStart(2, "0")).join("").toUpperCase();

/** Lightness, colourfulness and hue, the way eyes see them (OKLCH). */
export function toOklch(css) {
  const [r, g, b] = linear(css);
  const l = Math.cbrt(0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b);
  const m = Math.cbrt(0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b);
  const s = Math.cbrt(0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b);
  const L = 0.2104542553 * l + 0.7936177850 * m - 0.0040720468 * s;
  const A = 1.9779984951 * l - 2.4285922050 * m + 0.4505937099 * s;
  const B = 0.0259040371 * l + 0.7827717662 * m - 0.8086757660 * s;
  return [L, Math.hypot(A, B), Math.atan2(B, A)];
}
export function fromOklch(L, C, h) {
  const a = C * Math.cos(h), b = C * Math.sin(h);
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3, m = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3, s = (L - 0.0894841775 * a - 1.2914855480 * b) ** 3;
  return hex([4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s, -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s,
    -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s].map(gam));
}

/** The accent for a lamp colour, or the plain text colour when there isn't one. */
export function accent(css) {
  if (!css) return LOOK.colours.text;
  const [, c, h] = toOklch(css);
  return fromOklch(LOOK.accent.lightness, Math.min(c, LOOK.accent.chroma), h);
}

/** How well one colour reads on another (WCAG): 1 to 21. */
export function contrast(a, b) {
  const y = (c) => { const [r, g, bl] = linear(c); return 0.2126 * r + 0.7152 * g + 0.0722 * bl; };
  const [hi, lo] = [y(a), y(b)].sort((p, q) => q - p);
  return (hi + 0.05) / (lo + 0.05);
}

/** The light the room is lit by: the one in Sterling's own room, or the only one there is. */
export function roomLight(s) {
  const lights = (s?.room?.devices || []).filter((d) => d.kind === "light");
  return lights.find((d) => d.here) || lights.find((d) => s.area && d.name.toLowerCase().includes(s.area.toLowerCase())) || lights[0] || null;
}
/** What the lamp is really giving: its colour as light, and how bright it is (0 to 1). */
export function lampLight(d) {
  const css = d && devColour(d);
  if (!d || !d.on) return {on: false, css: null, level: 0, colour: [0, 0, 0]};
  const c = css ? linear(css) : [1, 0.86, 0.68];
  const top = Math.max(...c, 1e-3);
  return {on: true, css: css || "#fff1dc", level: Math.max(0.01, Math.min(1, (d.brightness ?? 100) / 100)), colour: c.map((v) => v / top)};
}
