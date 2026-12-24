// Keeps the 3D scene going for a page. It's built again when his room changes, or when the browser has thrown it away
// (iPhones do that in the background), and everything it was last told is told to it again. If this screen can't draw in
// 3D at all, or there's no room, the page still works: the words and controls are ordinary HTML on top.
import {savedPin} from "./link.js";
import {LOOK} from "./look.js";
import {accent, fromOklch, lampLight, roomLight} from "./accent.js";

/** Fetch one of George's own files from the core, with the same check as everything else. */
export const own = (path, device) => fetch(`${path}?device=${device}`, {headers: {"x-sterling-pin": savedPin()}});

// A phone that runs out of memory restarts the whole page, and there's no error to catch. So each try at the picture is written
// down first, and ticked off once it has lasted a while or he has gone elsewhere. After one that wasn't, the next is drawn with
// fewer dots, and after that it's left out: everything else works without it. A new room or a new version starts again.
const TRIED = "sterling.picture", LASTED_MS = 6000, FEWER = 1, NONE = 2;
const tried = (about) => { try { const t = JSON.parse(localStorage.getItem(TRIED)); if (t?.about === about) return t; } catch { /* never, or private browsing */ } return {step: 0, open: false}; };
const note = (t) => { try { localStorage.setItem(TRIED, JSON.stringify(t)); } catch { /* private browsing */ } };

export function makeScene(host, {device, phone = false, pixelRatio = 1, onPlaces = () => {}, onThings = () => {}}) {
  let S = null, rev = null, building = false, again = false, missed = false;
  let about = "", trying = null, timer = 0;                  // the try that's written down and not yet ticked off
  const lasted = () => { clearTimeout(timer); if (trying) note({...trying, open: false}); trying = null; };
  const told = new Map();                                    // what it was last told: name -> arguments
  let ids = [], where = ["calm", {}];
  async function load(name) {
    try {
      const r = await own(`/room/${name}`, device);
      if (r.ok) return await r.arrayBuffer();
      missed ||= r.status !== 404;                           // 404: there's no room, which is fine
    } catch { missed = true; }                               // Sterling was restarting: tried again when it next says anything
    return null;
  }

  async function build() {
    if (building) { again = true; return; }
    building = true; missed = false;
    lasted();
    const old = S, canvas = document.createElement("canvas"), was = tried(about), step = Math.min(NONE, was.step + (was.open ? 1 : 0));
    S = null;
    canvas.className = "scene";
    host.prepend(canvas);
    let made = null;
    try {
      trying = {about, step, open: true};
      note(trying);
      if (step === NONE) throw new Error("it has taken the page down twice");
      const {mountRoom} = await import("./room.js");
      made = await mountRoom({canvas, load, phone, pixelRatio: step === FEWER ? 1 : pixelRatio, onPlaces});
      for (const [name, args] of told) made[name](...args);
      onThings(made.setThings(ids));
      made.go(where[0], {...where[1], now: true});
      requestAnimationFrame(() => canvas.classList.add("ready"));
      timer = setTimeout(lasted, LASTED_MS);
    } catch (e) {
      console.warn("Can't draw the room here:", e);
      lasted();
      canvas.remove();
      onPlaces([]); onThings([]);
    }
    if (old) { const c = old.renderer.domElement; old.dispose(); c.remove(); }
    S = made;
    building = false;
    if (missed) rev = null;
    if (again) { again = false; build(); }
  }
  const tell = (name) => (...args) => { told.set(name, args); S?.[name](...args); };
  addEventListener("resize", () => S?.resize());
  document.addEventListener("visibilitychange", () => { if (document.visibilityState !== "visible") lasted(); else if (S?.lost()) build(); });
  addEventListener("pagehide", lasted);

  return {
    get up() { return S; },
    /** The room as the core has it now, and which version of Sterling this is. Built the first time, and again whenever its files change. */
    room(r, version) { if (r !== rev) { rev = r; about = `${version} ${r}`; build(); } },
    lamp: tell("setLamp"), accent: tell("setAccent"), sun: tell("setSun"), deep: tell("setDeep"), awake: tell("setAwake"), mode: tell("setMode"),
    level(v) { S?.setLevel(v); },
    go(view, how = {}) { where = [view, how]; S?.go(view, how); },
    /** What's really there, by id. onThings says which have a place in the room. */
    things(list) { if (String(list) === String(ids)) return; ids = [...list]; if (S) onThings(S.setThings(ids)); },
    resize() { S?.resize(); },
  };
}

/** The colour of text and controls: the lamp's, plain when it's off, and grey in Deep Think. */
const accentFor = (s, d = roomLight(s)) => (s.deep ? fromOklch(LOOK.accent.lightness, 0, 0) : accent(lampLight(d).css));
/** Light the room the way it really is. d: the lamp, when it's being tried out and hasn't been told yet. */
function lightUp(scene, s, d = roomLight(s)) {
  const css = accentFor(s, d), root = document.documentElement;
  scene.lamp(lampLight(d), !!d?.cycling);
  scene.accent(css);
  root.style.setProperty("--fade", d?.cycling ? "3s" : `${LOOK.accent.fade}s`);
  root.style.setProperty("--accent", css);
}
/** The lamp as it is, unless he's dragging one of its sliders: then as it will be, until the lamp has caught up. */
export function makeLamp(scene) {
  let trying = null;
  return {
    now(s) {
      if (trying && Date.now() < trying.until && JSON.stringify(roomLight(s)) === trying.was) return;
      trying = null;
      lightUp(scene, s);
    },
    preview(s, d) { trying = {was: JSON.stringify(roomLight(s)), until: Date.now() + 5000}; if (d.id === roomLight(s)?.id) lightUp(scene, s, d); },
  };
}
/** Everything else the scene follows. */
export function follow(scene, s) {
  scene.room(s.room_rev || "", s.version || "");
  scene.sun(s.room.sun ?? sunNow());
  scene.deep(!!s.deep);
  scene.awake(!!(s.jabra?.on && !s.jabra.muted));
  document.documentElement.classList.toggle("deep", !!s.deep);
}

/** How high the sun is, if Home Assistant doesn't say: near enough for whether it's light outside. */
export function sunNow(now = new Date()) {
  const day = (now - new Date(now.getFullYear(), 0, 1)) / 86400000, hour = now.getHours() + now.getMinutes() / 60;
  const tilt = -23.4 * Math.cos((2 * Math.PI * (day + 10)) / 365), rad = Math.PI / 180, lat = 52 * rad;
  return Math.asin(Math.sin(lat) * Math.sin(tilt * rad) + Math.cos(lat) * Math.cos(tilt * rad) * Math.cos(((hour - 12) * 15) * rad)) / rad;
}
