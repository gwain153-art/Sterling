// A real button over each thing in the room, so it can be tapped, reached with a keyboard or read out like any other.
import {esc} from "./link.js";
import {patch} from "./fmt.js";

/** box: where they go. least(): the smallest one may be, [across, down], to be easy to press. inside: ids whose name goes on them.
 * foot(): how much of the bottom of the screen is taken up by buttons. */
export function makeSpots(box, {least, inside = [], foot = () => 0, go}) {
  let rects = new Map(), placed = [], things = [], here = null;
  const area = (id) => { const r = rects.get(id); return r ? r.w * r.h : 0; };
  function style(id) {
    const r = rects.get(id);
    if (!r) return "display:none";
    const [lw, lh] = least(), w = Math.max(r.w, lw), h = Math.max(r.h, lh);
    return `left:${Math.round(r.x + (r.w - w) / 2)}px;top:${Math.round(r.y + (r.h - h) / 2)}px;width:${Math.round(w)}px;height:${Math.round(h)}px`;
  }
  function draw() {                                          // the smaller ones on top of the bigger
    const seen = things.filter((t) => placed.includes(t.id)).sort((a, b) => area(b.id) - area(a.id));
    patch(box, seen.map((t) => `<button class="spot${here === t.id ? " here" : ""}" data-id="${esc(t.id)}"${inside.includes(t.id) ? ' data-side="in"' : ""} style="${style(t.id)}"><span>${esc(t.name)}</span></button>`).join(""));
  }
  box.addEventListener("click", (e) => { const b = e.target.closest(".spot"); if (b) go(b.dataset.id); });
  return {
    /** Where they are on the screen now, from the room: [{id, x, y, w, h}]. */
    at(list) {                                               // only the part that's on the screen, so its name is too
      const W = innerWidth, H = innerHeight - foot(), cut = (a, n, hi) => { const lo = Math.max(0, a); return [lo, Math.min(hi, a + n) - lo]; };
      rects = new Map();
      for (const p of list) { const [x, w] = cut(p.x, p.w, W), [y, h] = cut(p.y, p.h, H); if (w > 0 && h > 0) rects.set(p.id, {x, y, w, h}); }
      for (const b of box.children) b.style.cssText = style(b.dataset.id);
    },
    /** Which things have a place in the room. */
    placed(ids) { placed = ids; draw(); },
    has: (id) => placed.includes(id),
    /** What's really here, and which one he's up close to. */
    show(list, near) { things = list; here = near; draw(); },
  };
}
