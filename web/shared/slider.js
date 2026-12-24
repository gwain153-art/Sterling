// Every slider on the phone and the wall: the music, Sterling's own voice, and a light's brightness, colour and white.
// Each is a row, [data-which], holding a .slider and perhaps a <b> for the number.
// Drag or tap anywhere on the bar; the value is sent once, when let go. Updates never move a slider being dragged (and its
// row isn't redrawn under it, see patch and midDrag), and for a few seconds after a change it keeps George's value, so it
// doesn't jump back while the device catches up.
// A drag ends however the touch ends: lifted (on or off the bar), cancelled, or dropped by the browser (lostpointercapture,
// e.g. when the row is hidden mid-drag). As a backstop, a drag with no touch for DRAG_STALE_MS is let go, so a lost event
// can never leave a slider stuck until the screen is reloaded.
const HOLD_MS = 8000, DRAG_STALE_MS = 10000;
const drags = new WeakMap();  // slider -> {end, at} while it's being dragged
const holds = {};  // which -> {mine, until}: kept here, not on the row, so it survives the row being redrawn

function show(row, v) {
  const sl = row.querySelector(".slider"), n = row.querySelector("b");
  sl.classList.toggle("unset", v == null);
  if (v == null) {  // not reported (yet), or not how it's lit now: the slider still sets one
    sl.style.setProperty("--v", 0);
    sl.removeAttribute("aria-valuenow");
    if (n) n.textContent = "–";
    return null;
  }
  const lo = Number(sl.getAttribute("aria-valuemin") || 0), hi = Number(sl.getAttribute("aria-valuemax") || 100);
  v = Math.round(Math.max(lo, Math.min(hi, v)));
  sl.style.setProperty("--v", ((v - lo) / (hi - lo)) * 100);
  sl.setAttribute("aria-valuenow", v);
  if (n) n.textContent = `${v}%`;
  return v;
}

/** True while a slider in box is being dragged: don't redraw it then. Lets go of any drag gone stale. */
export function midDrag(box) {
  let live = false;
  box.querySelectorAll(".slider").forEach((sl) => {
    const drag = drags.get(sl);
    if (drag && Date.now() - drag.at > DRAG_STALE_MS) drag.end(false);  // a drag the browser never finished
    else if (drag) live = true;
  });
  return live;
}

/** Shows vals ({which: value, or null if it isn't known}) in box's rows. True if any row is showing. */
export function renderSliders(box, vals) {
  midDrag(box);
  let shown = false;
  box.querySelectorAll("[data-which]").forEach((row) => {
    const which = row.dataset.which, val = vals[which];
    row.hidden = val === undefined;
    shown ||= !row.hidden;
    if (row.hidden || drags.has(row.querySelector(".slider"))) return;
    const h = holds[which];
    if (h && h.until > Date.now() && (val == null || Math.abs(val - h.mine) > 1)) {  // the device hasn't caught up yet
      row.classList.add("held");
      show(row, h.mine);
      return;
    }
    delete holds[which];
    row.classList.remove("held");
    show(row, val);
  });
  return shown;
}

/** The music and voice volumes, as renderSliders wants them. A voice volume that isn't known leaves its row out. */
export function volumes(s) {
  const v = s.volume || {}, d = s.room.devices.find((x) => x.id === v.music);
  return {music: d ? d.volume ?? null : undefined, voice: v.voice ?? undefined};
}

/** Makes box's sliders work. set(which, value): let go. live(which, value): while it's dragged. nudge(id, action): the − and + beside the music. */
export function bindSliders(box, {set, live = () => {}, nudge = () => {}}) {
  const hold = (row, v) => { holds[row.dataset.which] = {mine: v, until: Date.now() + HOLD_MS}; };
  const commit = (row, v) => { hold(row, v); row.classList.add("held"); set(row.dataset.which, v); };
  box.addEventListener("click", (e) => {   // the same as the speaker's own buttons, or saying "volume up"
    const n = e.target.closest("[data-nudge]"), t = n && n.closest("[data-id]");
    if (!t) return;
    delete holds[n.closest("[data-which]").dataset.which];  // follow the speaker again, not the last value dragged to
    nudge(t.dataset.id, n.dataset.nudge);
  });
  const at = (sl, e) => {
    const r = sl.getBoundingClientRect(), lo = Number(sl.getAttribute("aria-valuemin") || 0), hi = Number(sl.getAttribute("aria-valuemax") || 100);
    return lo + ((e.clientX - r.left) / r.width) * (hi - lo);
  };
  box.addEventListener("pointerdown", (e) => {
    const sl = e.target.closest(".slider");
    if (!sl) return;
    e.preventDefault();
    drags.get(sl)?.end(false);  // an earlier drag that never got its pointerup
    const row = sl.closest("[data-which]"), id = e.pointerId;
    try { sl.setPointerCapture(id); } catch { /* a pointer the browser no longer tracks */ }
    sl.classList.add("drag");
    let v = show(row, at(sl, e));
    live(row.dataset.which, v);
    // Moves and lifts are heard on the window, so a finger lifted off the bar still ends the drag; only this pointer
    // counts, so a second finger or the palm can't confuse it.
    const move = (ev) => { if (ev.pointerId === id) { drag.at = Date.now(); v = show(row, at(sl, ev)); live(row.dataset.which, v); } };
    const up = (ev) => { if (ev.pointerId === id) end(true); };
    const end = (keep) => {
      if (drags.get(sl) !== drag) return;  // already ended (lostpointercapture follows pointerup)
      drags.delete(sl);
      sl.classList.remove("drag");
      removeEventListener("pointermove", move);
      removeEventListener("pointerup", up);
      removeEventListener("pointercancel", up);
      sl.removeEventListener("lostpointercapture", up);
      if (keep) commit(row, v);
    };
    const drag = {end, at: Date.now()};
    drags.set(sl, drag);
    addEventListener("pointermove", move);
    addEventListener("pointerup", up);
    addEventListener("pointercancel", up);
    sl.addEventListener("lostpointercapture", up);
  });
  let keyTimer;
  box.addEventListener("keydown", (e) => {
    const sl = e.target.closest(".slider");
    const way = {ArrowRight: 1, ArrowUp: 1, ArrowLeft: -1, ArrowDown: -1}[e.key];
    if (!sl || !way) return;
    e.preventDefault();
    e.stopPropagation();  // the wall uses other keys
    const row = sl.closest("[data-which]"), span = Number(sl.getAttribute("aria-valuemax") || 100) - Number(sl.getAttribute("aria-valuemin") || 0);
    const v = show(row, Number(sl.getAttribute("aria-valuenow") || 0) + way * (span / 20));
    live(row.dataset.which, v);
    hold(row, v);
    clearTimeout(keyTimer);
    keyTimer = setTimeout(() => commit(row, v), 400);
  });
}

/** One slider's row. */
export const sliderRow = (which, label, {min = 0, max = 100, number = true, words = "", cls = ""} = {}) =>
  `<div class="vrow ${cls}" data-which="${which}">${words ? `<span>${words}</span>` : ""}<div class="slider" role="slider" tabindex="0" aria-label="${label}" aria-valuemin="${min}" aria-valuemax="${max}"><i class="fill"></i><i class="knob"></i></div>${number ? "<b></b>" : ""}</div>`;
