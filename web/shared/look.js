// Every choice about how Sterling looks, in one place: colours, light, camera, sizes and timing. Change a number here,
// deploy, and both screens follow. Where things are in the room comes from the room file, not from here.
export const LOOK = {
  colours: {
    back: "#121416", panel: "#1C1F22", raised: "#25292D", text: "#ECEAE4", quiet: "#9A9FA3",
    alert: "#FF3B30",                 // always with words beside it, never colour alone
  },
  // The colour of text and controls, worked out from the lamp: the same hue, at one lightness, never garish.
  accent: {lightness: 0.82, chroma: 0.10, fade: 1.0},

  light: {
    exposure: 1.0,                    // the whole room, brighter or darker
    lamp: 2.4,                        // how strong the lamp is at full brightness
    lampCurve: 0.62,                  // below 1, a dimmed lamp still shows the room, as it would once your eyes adjust
    screen: 0.16,                     // the glow of the wall screen
    night: {colour: [0.30, 0.44, 0.86], level: 0.05},     // through the window after dark
    day: {colour: [0.80, 0.90, 1.0], level: 2.6},        // and at midday
    dim: {talk: 0.13, dash: 0.0, zoom: 0.62, glance: 0.42},   // the room behind the other views; glance: turning to a thing he asked about
    shade: {wall: [0.72, 0.52, 0.35], phone: [0.86, 0.52, 0.25]},   // darker where the clock is: how much, from how far across (up, on the phone), and at the edges
    reflect: 1.0, contrast: 1.2, colour: 1.08,
  },

  camera: {
    // Standing just outside the headboard wall, which isn't drawn from there. Shares of the room's width, height and depth.
    wall: {fov: 42, at: [0.536, 0.683, -0.526], to: [0.496, 0.493, 0.553], shift: [0, 0]},
    phone: {fov: 74, at: [0.62, 0.66, -0.20], to: [0.47, 0.44, 0.55], shift: [0, -0.09]},   // lower down the screen: the clock and his lines are on the ceiling
    // Up close: which way it's looked at from, and how much room to leave round it. The camera never goes through a wall.
    zoom: {
      any: {out: [0.2, 0.3, -1], room: 2.6}, music: {out: [0.25, 0.35, -1], room: 2.6}, light: {out: [0.2, -0.35, -1], room: 3.0},
      sterling: {out: [0, 0.24, 1], room: 1.6}, bed: {out: [0.90, 0.62, 0.16], room: 1.1}, window: {out: [0.05, 0.12, -1], room: 1.5}, heating: {out: [0.3, 0.35, -1], room: 1.8},
    },
    aside: {wall: [-0.18, 0], phone: [0, 0.16], phoneGlance: [0, 0.02]},     // where the thing goes, so its controls have room beside it (and what Sterling's saying, above it)
  },

  sterling: {
    discs: 17, radius: 0.070,         // metres, at rest in the room
    glow: 0.9,
    // When it comes forward: how far right of and above the middle, and how tall, as shares of the screen.
    // beside: with what he asked about next to it. glance: small, while the room shows the thing he asked about.
    // typing: above the phone's keyboard. calm: only when there's no room to put it in.
    place: {
      wall: {talk: [0, 0.07, 0.32], beside: [-0.17, 0.07, 0.30], glance: [-0.18, -0.21, 0.13], dash: [0, 0.07, 0.36], calm: [0.08, 0.02, 0.42]},
      phone: {talk: [0, 0.12, 0.24], beside: [0, 0.27, 0.17], glance: [0, 0.36, 0.09], dash: [0, 0.27, 0.19], typing: [0, 0.33, 0.13], calm: [0, -0.07, 0.30]},
    },
  },

  motion: {glide: 1.25, forward: 0.7, settle: 0.9, lamp: 0.6},   // seconds
  calmAfter: 300,                     // seconds with nobody touching it before a screen goes back to Calm
};

/** Hand the colours to the style sheets. */
export function applyLook(root = document.documentElement) {
  for (const [k, v] of Object.entries(LOOK.colours)) root.style.setProperty(`--${k}`, v);
}
