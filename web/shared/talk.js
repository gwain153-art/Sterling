// One conversation on a screen: what Sterling is doing, what was said, and what came back. It comes forward the moment
// it hears him, never after something else has finished, and goes back by itself once there's been time to read.
import {readMs} from "./fmt.js";
import {showable} from "./cards.js";

const AFTER_SPEAKING = 3500, NOTHING_HEARD = 700, GONE_QUIET = 300, STUCK = 180000, STAYING = 2000;

/** views: views.js. scene: scene.js. draw(t): put it on the page. thing(labels): which thing in the room a tool used.
 * stay(): is he still using it (typing, reading)? Then it doesn't go away yet. */
export function makeTalk({views, scene, draw, thing = () => null, stay = () => false}) {
  const t = {mode: "idle", said: "", reply: "", doing: "", cards: [], spoken: false, writing: false};
  let timer = 0, mouth = 0, quiet = 0, waved = false;        // waved: he sent it away part-way, so it stays small until he asks again
  const alive = () => { clearTimeout(timer); timer = setTimeout(() => { set("idle"); views.settle(); }, STUCK); };   // or the link went away part-way
  const settle = () => { if (stay()) timer = setTimeout(settle, STAYING); else views.settle(); };
  const fresh = () => { t.said = t.reply = t.doing = ""; t.cards = []; t.spoken = t.writing = false; views.look(null); };

  function begin() {
    clearTimeout(timer);
    if (views.now.talking) return;
    fresh();
    views.talk();
  }
  function end() {
    clearTimeout(timer);
    if (!views.now.talking) return;
    const read = t.reply ? (t.spoken ? AFTER_SPEAKING : readMs(t.reply, 6000)) : t.cards.length ? 6000 : NOTHING_HEARD;
    timer = setTimeout(settle, read);
  }
  function shut() { clearInterval(mouth); mouth = 0; scene.level(0); }
  function set(mode, here = true) {
    if (mode !== t.mode) { t.mode = mode; scene.mode(mode); }
    if (mode !== "speaking") shut();
    if (mode === "listening") waved = false;
    if (mode === "idle") { waved = false; t.doing = ""; end(); }
    else { if (here && !waved) begin(); alive(); }
    draw(t);
  }
  return {
    now: t,
    /** He pressed the talk button: come forward, with nothing said yet. */
    open() { begin(); draw(t); },
    /** listening, thinking, speaking or idle: from Sterling itself. here: this screen is what he's talking to, so it comes forward. */
    mode: set,
    /** He's finished speaking and his words are being worked out: hold still, it needs the whole processor. */
    hush() { if (t.mode === "listening") { shut(); t.mode = "hush"; scene.mode("hush"); draw(t); } },
    /** How loud he is, while it listens. */
    heard(v) { if (t.mode !== "listening") return; scene.level(v / 100); clearTimeout(quiet); quiet = setTimeout(() => scene.level(0), GONE_QUIET); },
    /** A sentence starts now: how loud it is, every so many milliseconds. */
    level(ms, v) {
      shut();
      alive();
      t.spoken = true;
      const t0 = performance.now(), step = () => { const i = Math.floor((performance.now() - t0) / ms); if (i < v.length) scene.level(v[i] / 100); else shut(); };
      mouth = setInterval(step, ms);
      step();
    },
    asked(text) { if (views.now.talking) fresh(); waved = false; begin(); t.said = text; draw(t); if (t.mode === "idle") end(); },
    doing(text) { t.doing = text; if (t.mode !== "idle") alive(); draw(t); },
    /** A bit more of the reply. The first bit starts a fresh one: what's there may be a reminder, or a button's answer, that came in between. */
    delta(text) { t.reply = (t.writing ? t.reply : "") + text; if (text.trim()) t.doing = ""; t.writing = true; if (t.mode !== "idle") alive(); draw(t); },
    answer(text) { t.reply = text; t.doing = ""; t.writing = false; draw(t); if (t.mode === "idle") end(); },
    /** He's added to what he asked while it's being answered: the rest of the reply goes under that. */
    added(text) { t.said = text; draw(t); },
    split() { t.reply = ""; t.writing = false; draw(t); },
    /** Something Sterling says without being asked. */
    unasked(text) { if (!views.now.talking) { begin(); } else fresh(); t.said = ""; t.reply = text; draw(t); if (t.mode === "idle") end(); },
    /** What a step of the answer really brought back. */
    shown(labels, card) {
      if (!views.now.talking) return;
      if (showable(card)) { t.cards = [...t.cards.filter((c) => c.kind !== card.kind), card].slice(-2); views.look(null); }
      else if (!t.cards.length) { const id = thing(labels || []); if (id) views.look(id); }
      draw(t);
    },
    /** He sent it away, or the screen moved to what he asked for. */
    left() { clearTimeout(timer); waved = t.mode !== "idle"; },
    gone() { shut(); if (t.mode !== "idle") { t.mode = "idle"; scene.mode("idle"); } clearTimeout(timer); views.settle(); draw(t); },
  };
}
