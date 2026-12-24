// The four views, as one small state machine. Taps, keys and Sterling's own voice all come through here, so they can't
// disagree about where he is.
//
// He is always at a place: calm, the dashboard, or up close to one thing in the room. Talking comes in front of whatever
// place he's at, and goes away again when the conversation ends. While it's there, a result can turn to the thing it's
// about (music glides to the soundbar): that's only a glance, and ends with the conversation too.
export const CALM = "calm", DASH = "dash";

export function makeViews({onChange = () => {}} = {}) {
  let place = CALM, before = CALM, talking = false, glance = null, things = [], told = "";
  const now = () => ({view: talking ? "talk" : place === CALM || place === DASH ? place : "zoom", place, thing: glance || (place === CALM || place === DASH ? null : place), talking, glance});
  function tell(why) {
    const s = now(), key = JSON.stringify(s);
    if (key === told) return false;
    told = key;
    onChange(s, why);
    return true;
  }
  const real = (p) => p === CALM || p === DASH || things.includes(p);
  return {
    get now() { return now(); },
    get things() { return [...things]; },
    /** Go somewhere: calm, dash, or a thing's id. By a tap, a key, or because he asked. False if there's no such thing. */
    go(to, why = "tap") {
      if (!real(to)) return false;
      if (to !== place) { before = place === CALM || place === DASH ? place : before; place = to; }
      glance = null;
      if (why === "asked") talking = false;      // moving the screen is the reply
      tell(why);
      return true;
    },
    /** Escape, or tapping away: back to where he was. */
    back() {
      if (talking) { talking = false; glance = null; return tell("back"); }
      if (place === CALM) return false;
      place = place === DASH ? CALM : before;
      if (!real(place)) place = CALM;
      if (place === CALM) before = CALM;
      return tell("back");
    },
    /** It heard its name, or he pressed the talk button. */
    talk() { if (talking) return false; talking = true; glance = null; return tell("talk"); },
    /** Something he asked about: look at it while the conversation lasts. null: back to Sterling. */
    look(thing) { if (!talking || glance === thing || (thing && !things.includes(thing))) return false; glance = thing; return tell("look"); },
    /** The conversation is over. */
    settle() { if (!talking) return false; talking = false; glance = null; return tell("settle"); },
    /** What's really there now. If the thing he's looking at has gone, so has its view. */
    setThings(ids) {
      things = [...ids];
      if (glance && !things.includes(glance)) glance = null;
      if (!real(before)) before = CALM;
      if (!real(place)) place = before;
      return tell("gone");
    },
  };
}
