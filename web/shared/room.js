// The one 3D scene, shared by the wall and the phone: his room, lit by the colour his lamp really is, with Sterling in
// it. The room comes from the core (data/room on the box, never from this repo). Without one there's just Sterling.
//
// The light was worked out beforehand (room/bake.py) as two textures: what the lamp gives in plain white, and what the
// window and the wall screen give. Here the first is multiplied by the lamp's colour and brightness and the rest is
// added, so any colour costs the same.
//
// Nothing is drawn unless something changed, and when that's only Sterling, only Sterling is drawn: the room behind is
// kept as a still picture and the canvas shrinks to the square round the ball. Turning speech into words takes every bit
// of the little PC's processor, so whatever is drawn meanwhile makes George wait.
import * as THREE from "three";
import {LOOK} from "./look.js";
import {linear} from "./accent.js";
import {makeSterling, makeGlow, REACH} from "./sterling.js";

// How light becomes a picture: a film-like curve (AgX), so a strong colour never turns harsh, and a grain too fine to
// see that stops dark walls showing bands.
const FINISH = `
uniform float uExpo, uContrast, uSat;
vec3 finish(vec3 c) {
  c = mat3(0.842479062253094, 0.0423282422610123, 0.0423756549057051, 0.0784335999999992, 0.878468636469772, 0.0784336,
           0.0792237451477643, 0.0791661274605434, 0.879142973793104) * max(c * uExpo, vec3(0.0));
  c = clamp((log2(max(c, vec3(1e-10))) + 12.47393) / 16.5, 0.0, 1.0);
  vec3 a = c * c, b = a * a;
  c = 15.5 * b * a - 40.14 * b * c + 31.96 * b - 6.868 * a * c + 0.4298 * a + 0.1191 * c - 0.00232;
  c = mat3(1.19687900512017, -0.0528968517574562, -0.0529716355144438, -0.0980208811401368, 1.15190312990417, -0.0980434501171241,
           -0.0990297440797205, -0.0989611768448433, 1.15107367264116) * c;
  c = pow(max(c, vec3(0.0)), vec3(uContrast));
  float l = dot(c, vec3(0.2126, 0.7152, 0.0722));
  c = l + uSat * (c - l);
  float n = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715))));
  return c + (n - 0.5) / 255.0;
}`;
// The room only: darker towards the edges and most of all where the clock is, so words are always easy to read.
const SHADE = `
uniform vec4 uShade; uniform vec2 uSize; uniform float uTall;
float shade() {
  vec2 p = gl_FragCoord.xy / uSize, q = p - 0.5;
  float side = uTall > 0.5 ? smoothstep(uShade.y, 1.0, p.y) : smoothstep(uShade.y, 0.0, p.x);
  float foot = uTall * smoothstep(0.30, 0.0, p.y);
  return (1.0 - uShade.x * side) * (1.0 - 0.7 * foot) * (1.0 - uShade.z * smoothstep(0.10, 0.55, dot(q, q)));
}`;

const ROOM_VERT = `
attribute vec2 aLight, aPat; attribute vec4 aCol, aFin;
varying vec3 vP, vN, vC, vF; varying vec2 vL, vT; flat varying int vK;
void main() {
  vec4 w = modelMatrix * vec4(position, 1.0);
  vP = w.xyz; vN = mat3(modelMatrix) * normal;
  vC = pow(aCol.rgb, vec3(2.2)); vF = vec3(aCol.a, aFin.x / 255.0, aFin.z / 255.0); vK = int(aFin.y + 0.5);
  vL = aLight; vT = aPat / 4000.0;
  gl_Position = projectionMatrix * viewMatrix * w;
}`;

const ROOM_FRAG = `
uniform sampler2D uLampMap, uRestMap, uPattern; uniform samplerCube uEnv;
uniform float uHasEnv, uDim, uReflect, uCapture; uniform vec3 uLamp, uWindow, uScreen, uRest, uOrb, uOrbLight, uLo, uHi, uProbe; uniform float uOrbR;
uniform vec4 uKind[8];
varying vec3 vP, vN, vC, vF; varying vec2 vL, vT; flat varying int vK;
${FINISH}${SHADE}
void main() {
  vec3 n = normalize(vN);
  vec3 a = texture2D(uLampMap, vL).rgb, b = texture2D(uRestMap, vL).rgb;
  a *= a; b *= b;
  vec3 col = vC;
  vec4 k = uKind[vK];
  if (vK > 0) {
    float h;
    if (vK == 6) { vec2 q = vT * k.xy; q.x += 0.5 * mod(floor(q.y), 2.0); float w = clamp(1.4 - length(fwidth(q)), 0.0, 1.0);
      h = mix(0.5, smoothstep(0.24, 0.40, length(fract(q) - 0.5)), w); }
    else h = texture2D(uPattern, vT * k.xy)[int(k.w)];
    col *= 1.0 + (h - 0.5) * 2.0 * k.z * vF.z;
  }
  if (uCapture > 0.5) {                                             // for reflections: both kinds of light at once
    vec3 rest = col * (b.r * uWindow + b.g * uScreen);
    gl_FragColor = vec4(col * a * uLamp, dot(rest, vec3(0.2126, 0.7152, 0.0722)));
    return;
  }
  vec3 to = uOrb - vP; float r2 = dot(to, to);
  float faces = max(dot(n, to) / sqrt(r2), 0.0);                    // Sterling's own soft shadow, and its light
  vec3 light = (a * uLamp + b.r * uWindow + b.g * uScreen) * (1.0 - 0.9 * faces * min(uOrbR * uOrbR / r2, 1.0)) + uOrbLight * mix(0.25, 1.0, b.b) * (0.15 + 0.85 * faces) / (r2 + 0.02);
  vec3 c = col * light;
  float g = vF.x, m = vF.y;
  if (g > 0.14 && uHasEnv > 0.5) {
    vec3 v = normalize(cameraPosition - vP), r = reflect(-v, n);
    vec3 t = max((uHi - vP) / r, (uLo - vP) / r);                   // where the reflected line meets the walls
    vec3 q = vP + r * max(min(t.x, min(t.y, t.z)), 0.0) - uProbe;
    float rough = 1.0 - g;
    vec4 e = textureLod(uEnv, q, 0.5 + 6.0 * rough);
    float nv = max(dot(n, v), 0.0), f = 0.045 + 0.95 * pow(1.0 - nv, 5.0) * g * g;
    vec3 s = e.rgb * uLamp + e.a * uRest;
    c = c * (1.0 - 0.8 * m) + s * mix(vec3(f), col * 1.3 + f, m) * uReflect * mix(0.35, 1.0, b.b);
  }
  gl_FragColor = vec4(finish(c * uDim * shade()), 1.0);
}`;

const FLAT_VERT = `varying vec3 vP, vN; varying vec2 vU; void main() { vec4 w = modelMatrix * vec4(position, 1.0); vP = w.xyz; vN = mat3(modelMatrix) * normal; vU = uv; gl_Position = projectionMatrix * viewMatrix * w; }`;

// What's outside: sky, a dark line of trees and a field, by the time of day. It's as far away as it looks.
const SKY_FRAG = `
uniform vec3 uSkyTop, uSkyLow, uLamp, uRest; uniform float uDim, uCapture, uHasEnv, uStars, uSill; uniform samplerCube uEnv; varying vec3 vP;
${FINISH}${SHADE}
float hash(vec2 p) { return fract(sin(dot(p, vec2(127.1, 311.7))) * 43758.5453); }
float wave(float x) { return sin(x * 7.0) * 0.5 + sin(x * 17.0 + 1.3) * 0.3 + sin(x * 41.0 + 0.4) * 0.16 + sin(x * 97.0) * 0.07; }
float ragged(float x) { float i = floor(x), f = fract(x); return mix(hash(vec2(i, 2.0)), hash(vec2(i + 1.0, 2.0)), f * f * (3.0 - 2.0 * f)); }
void main() {
  vec3 d = normalize(vP - cameraPosition);
  vec3 at = vP + d * (1.5 / max(abs(d.z), 0.2));                     // painted a little way behind the glass, so there's always a skyline to see
  float h = (at.y - uSill + 0.30) / 3.2, x = at.x / 3.2;
  vec3 c = mix(uSkyLow, uSkyTop, smoothstep(-0.02, 0.5, h));
  vec2 cell = floor(vec2(x, h) * 90.0);
  c += uStars * step(0.985, hash(cell)) * hash(cell + 7.0) * smoothstep(0.05, 0.3, h) * smoothstep(0.35, 0.0, length(fract(vec2(x, h) * 90.0) - 0.5)) * 0.5;
  float trees = 0.028 + 0.030 * wave(x * 1.3) + 0.016 * ragged(x * 70.0) + 0.008 * ragged(x * 210.0);
  float hill = -0.055 + 0.006 * sin(x * 3.0 + 0.6), far = 1.0 / max(-h, 0.03);
  c = mix(c, uSkyLow * vec3(0.12, 0.145, 0.12), smoothstep(trees + 0.004, trees - 0.004, h));
  vec2 g = vec2(x * far, far);                                      // the field, by how far off each bit of it is
  float tone = 0.5 + 0.25 * sin(g.x * 1.9 + sin(g.y * 0.8) * 1.4) + 0.25 * sin(g.y * 1.3 + 0.7 * g.x), row = -0.115 + 0.004 * wave(x * 2.0 + 0.4);
  vec3 field = mix(vec3(0.15, 0.185, 0.105), vec3(0.215, 0.235, 0.14), tone) * mix(1.15, 0.8, smoothstep(3.0, 14.0, far));
  field = mix(field, vec3(0.075, 0.095, 0.06), smoothstep(0.012, 0.004, abs(h - row)));     // a hedge across it
  c = mix(c, uSkyLow * field, smoothstep(hill + 0.004, hill - 0.004, h));
  if (uCapture > 0.5) { gl_FragColor = vec4(0.0, 0.0, 0.0, dot(c, vec3(0.33))); return; }
  if (uHasEnv > 0.5) {                                              // the room, faintly, in the glass
    vec4 e = textureLod(uEnv, vec3(d.x, d.y, -d.z), 1.0);
    c += (e.rgb * uLamp + e.a * uRest) * (0.05 + 0.6 * pow(1.0 - abs(d.z), 4.0)) + uLamp * 0.022;
  }
  gl_FragColor = vec4(finish(c * uDim * shade()), 1.0);
}`;

const GLOBE_FRAG = `uniform vec3 uLamp, uRest; uniform float uDim, uCapture; varying vec3 vP, vN; ${FINISH}${SHADE}
void main() { float nv = max(dot(normalize(vN), normalize(cameraPosition - vP)), 0.0); vec3 c = uLamp * mix(1.5, 3.3, nv) + uRest * mix(0.05, 0.16, nv); if (uCapture > 0.5) { gl_FragColor = vec4(uLamp * 14.0, 0.0); return; } gl_FragColor = vec4(finish(c * uDim * shade()), 1.0); }`;

// The wall screen, as seen in the room: this same screen, very small, so there's nothing to read on it.
const SCREEN_FRAG = `uniform vec3 uAccent, uScreen, uLamp, uRest; uniform float uDim, uCapture, uHasEnv; uniform samplerCube uEnv; varying vec3 vP; varying vec2 vU; ${FINISH}${SHADE}
void main() {
  vec2 p = (vU - 0.5) * vec2(1.70, 1.0);
  float d = length(p), g = exp(-d * d * 26.0);
  vec3 c = vec3(0.010, 0.011, 0.013) + uLamp * 0.0045 + uAccent * 0.16 * g;       // a dark screen still catches the light it's in
  if (uCapture > 0.5) { gl_FragColor = vec4(0.0, 0.0, 0.0, dot(c, vec3(0.33))); return; }
  gl_FragColor = vec4(finish(c * uDim * shade() * 1.6), 1.0);
}`;

/** The pieces of a room file: name -> geometry and where it sits. */
function readGlb(buf) {
  const dv = new DataView(buf), n = dv.getUint32(12, true), base = 20 + n + 8;
  const j = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, 20, n)));
  const T = {5121: Uint8Array, 5122: Int16Array, 5123: Uint16Array, 5125: Uint32Array, 5126: Float32Array}, N = {SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4};
  const at = (i) => { const a = j.accessors[i], v = j.bufferViews[a.bufferView]; return new THREE.BufferAttribute(new T[a.componentType](buf, base + v.byteOffset, a.count * N[a.type]), N[a.type], !!a.normalized); };
  const names = {POSITION: "position", NORMAL: "normal", TEXCOORD_0: "aPat", TEXCOORD_1: "aLight", COLOR_0: "aCol", _FIN: "aFin"};
  const pieces = new Map();
  for (const o of j.nodes) {
    const p = j.meshes[o.mesh].primitives[0], g = new THREE.BufferGeometry();
    for (const [k, i] of Object.entries(p.attributes)) if (names[k]) g.setAttribute(names[k], at(i));
    g.setIndex(at(p.indices));
    g.computeBoundingBox(); g.computeBoundingSphere();
    pieces.set(o.name, {geometry: g, at: o.translation, scale: o.scale[0]});
  }
  return {pieces, extra: j.extras || {}};
}

/** Small repeating patterns for cloth, carpet, wood and plaster, one in each channel. */
function patterns(size = 256) {
  const px = new Uint8Array(size * size * 4);
  let seed = 7;
  const rnd = () => ((seed = (seed * 16807) % 2147483647) / 2147483647);
  const grid = (n) => { const g = Float32Array.from({length: n * n}, rnd); return (x, y) => {   // smooth noise that repeats
    const X = x * n, Y = y * n, i = Math.floor(X), j = Math.floor(Y), f = X - i, h = Y - j, u = f * f * (3 - 2 * f), v = h * h * (3 - 2 * h);
    const q = (a, b) => g[((b % n) + n) % n * n + ((a % n) + n) % n];
    return (q(i, j) * (1 - u) + q(i + 1, j) * u) * (1 - v) + (q(i, j + 1) * (1 - u) + q(i + 1, j + 1) * u) * v; }; };
  const a = grid(128), b = grid(64), c = grid(16), d = grid(32), e = grid(8), w = grid(96), w2 = grid(24);
  for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) {
    const u = x / size, v = y / size;
    const over = (Math.floor(u * 32) + Math.floor(v * 32)) % 2, weave = over ? Math.abs(Math.sin(u * 32 * Math.PI)) : Math.abs(Math.sin(v * 32 * Math.PI));
    const pile = 0.55 * a(u, v) + 0.3 * b(u, v) + 0.15 * c(u, v);
    const grain = 0.5 * w(u * 0.0833, v) + 0.35 * w2(u * 0.125, v + 0.012 * Math.sin(u * 6.283)) + 0.15 * e(u, v);
    const bump = 0.6 * d(u, v) + 0.4 * b(u, v);
    px.set([0.25 + 0.6 * weave + 0.15 * (a(u, v) - 0.5), pile, grain, bump].map((q) => Math.max(0, Math.min(255, Math.round(q * 255)))), (y * size + x) * 4);
  }
  const t = new THREE.DataTexture(px, size, size);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.magFilter = THREE.LinearFilter; t.minFilter = THREE.LinearMipmapLinearFilter;
  t.generateMipmaps = true; t.anisotropy = 4; t.needsUpdate = true;
  return t;
}
// For each surface (room/furniture.py KINDS): how often it repeats to the metre each way, how strong, and which channel.
const KIND = [[1, 1, 0, 0], [16, 16, 0.22, 0], [9, 9, 0.42, 1], [6, 6, 0.55, 1], [1.4, 6.5, 0.30, 2], [3.2, 3.2, 0.22, 3], [330, 330, 0.75, 0], [14, 14, 0.30, 3]];

const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - (-2 * t + 2) ** 3 / 2);
const V = (a) => new THREE.Vector3(...a);

/**
 * canvas: where to draw. load(name): the bytes of a room file, or null. phone: upright framing.
 * onPlaces(list): where each thing in the room is on the screen, whenever that changes.
 */
export async function mountRoom({canvas, load = async () => null, phone = false, onPlaces = () => {}, pixelRatio = 1}) {
  const still = matchMedia("(prefers-reduced-motion: reduce)");
  // The room needs WebGL 2. Without it there's no picture at all, rather than half of one: the page works on its own.
  const context = canvas.getContext("webgl2", {antialias: true, alpha: true, powerPreference: "high-performance"});
  if (!context) throw new Error("no WebGL 2");
  const renderer = new THREE.WebGLRenderer({canvas, context, antialias: true, alpha: true, powerPreference: "high-performance"});
  const behind = document.createElement("canvas");      // the room as a still picture, while only Sterling moves
  behind.className = canvas.className; behind.setAttribute("aria-hidden", "true"); behind.style.visibility = "hidden";
  canvas.before(behind);
  let W = 1, H = 1, alone = null;                       // the whole view, in CSS pixels; and the square being drawn, when it's only Sterling
  renderer.toneMapping = THREE.NoToneMapping;
  renderer.setPixelRatio(pixelRatio);
  renderer.setClearColor(new THREE.Color().setRGB(...linear(LOOK.colours.back)), 1);
  const scene = new THREE.Scene(), camera = new THREE.PerspectiveCamera(30, 1, 0.05, 60);
  const L = LOOK.light;
  const U = {   // shared by everything that's drawn
    uExpo: {value: L.exposure}, uContrast: {value: L.contrast}, uSat: {value: L.colour}, uDim: {value: 1}, uReflect: {value: L.reflect}, uCapture: {value: 0},
    uLamp: {value: new THREE.Vector3()}, uWindow: {value: new THREE.Vector3()}, uScreen: {value: new THREE.Vector3()}, uRest: {value: new THREE.Vector3(1, 1, 1)},
    uEnv: {value: null}, uHasEnv: {value: 0}, uAccent: {value: new THREE.Color(...linear(LOOK.colours.text))}, uOrb: {value: new THREE.Vector3(0, -50, 0)}, uOrbLight: {value: new THREE.Vector3()}, uOrbR: {value: 0},
    uShade: {value: new THREE.Vector4(...(phone ? L.shade.phone : L.shade.wall), 0)}, uSize: {value: new THREE.Vector2(1, 1)}, uTall: {value: phone ? 1 : 0},
    uLo: {value: new THREE.Vector3()}, uHi: {value: new THREE.Vector3()}, uProbe: {value: new THREE.Vector3()},
    uKind: {value: KIND.map((k) => new THREE.Vector4(...k))}, uLampMap: {value: null}, uRestMap: {value: null}, uPattern: {value: null},
    uSkyTop: {value: new THREE.Vector3()}, uSkyLow: {value: new THREE.Vector3()}, uStars: {value: 0}, uSill: {value: 1},
  };
  const sterling = makeSterling(U, FINISH);
  sterling.group.matrixAutoUpdate = false;                          // placeSterling works it out
  scene.add(sterling.group);

  let raf = 0, last = 0, frames = 0, began = 0, level = 0, redraw = true, calm = 0;
  const spent = [];
  let room = null, world = null, globe = null, lampGlow = null, top = {lamp: 1, window: 1, screen: 1};
  const pieces = new Map(), places = new Map();

  // ---------- the room ----------
  async function furnish() {
    const [glb, a, b, now] = await Promise.all(["room.glb", "light_lamp.png", "light_rest.png", "room.json"].map((n) => load(n).catch(() => null)));
    if (!glb || !a || !b) return;
    const {pieces: got, extra} = readGlb(glb);
    const was = extra.made_from || {};
    room = now ? JSON.parse(new TextDecoder().decode(now)) : was;
    top = extra.light;
    const tex = async (bytes) => {
      const t = new THREE.Texture(await createImageBitmap(new Blob([bytes]), {imageOrientation: "flipY", premultiplyAlpha: "none", colorSpaceConversion: "none"}));
      t.flipY = false; t.generateMipmaps = false; t.minFilter = t.magFilter = THREE.LinearFilter; t.colorSpace = THREE.NoColorSpace; t.needsUpdate = true;
      return t;
    };
    U.uLampMap.value = await tex(a); U.uRestMap.value = await tex(b); U.uPattern.value = patterns();
    const mat = new THREE.ShaderMaterial({uniforms: U, vertexShader: ROOM_VERT, fragmentShader: ROOM_FRAG});
    const flat = (frag) => new THREE.ShaderMaterial({uniforms: U, vertexShader: FLAT_VERT, fragmentShader: frag});
    world = new THREE.Group();
    const partOf = {monitor_screen: "monitor", covers: "bed", lamp: "ceiling_light", lamp_globe: "ceiling_light"};
    for (const [name, p] of got) {
      const m = new THREE.Mesh(p.geometry, name === "lamp_globe" ? flat(GLOBE_FRAG) : name === "monitor_screen" ? flat(SCREEN_FRAG) : mat);
      m.position.set(...p.at); m.scale.setScalar(p.scale); m.name = name;
      if (name === "monitor_screen") planeUv(m, was.items.monitor);
      if (name === "lamp_globe") globe = m;
      // Furniture moves. If the room file has changed since the light was worked out, the piece goes to its new place.
      const key = partOf[name] || name, find = (r) => (key === "ceiling_light" ? r.ceiling_light : r.items?.[key]);
      const x = find(was), y = find(room);
      if (x?.pos && y?.pos && JSON.stringify([x.pos, x.size, x.rot_y]) !== JSON.stringify([y.pos, y.size, y.rot_y])) {
        const pivot = new THREE.Group();
        m.position.sub(V(x.pos));
        pivot.add(m); pivot.position.set(...y.pos);
        pivot.rotation.y = THREE.MathUtils.degToRad((y.rot_y || 0) - (x.rot_y || 0));
        if (x.size && y.size) pivot.scale.set(...y.size.map((v, i) => v / x.size[i]));
        world.add(pivot);
      } else world.add(m);
      pieces.set(name, m);
    }
    const xs = room.outline.map((p) => p[0]), zs = room.outline.map((p) => p[1]);
    U.uLo.value.set(Math.min(...xs), 0, Math.min(...zs)); U.uHi.value.set(Math.max(...xs), room.height, Math.max(...zs));
    const w = room.window;
    if (w) U.uSill.value = w.y[0];
    if (w) {
      const g = new THREE.PlaneGeometry(w.x[1] - w.x[0], w.y[1] - w.y[0]);
      const sky = new THREE.Mesh(g, flat(SKY_FRAG));
      sky.rotation.y = Math.PI; sky.position.set((w.x[0] + w.x[1]) / 2, (w.y[0] + w.y[1]) / 2, w.glass_z + 0.012);
      world.add(sky);
    }
    if (globe) {
      lampGlow = makeGlow(0.55);
      lampGlow.position.set(...extra.lamp_at);
      world.add(lampGlow);
    }
    world.add(edge());
    scene.add(world);
    reflections();
  }
  /** Where a point is across and up the wall screen, so it can be drawn on. */
  function planeUv(m, it) {
    const p = m.geometry.attributes.position, uv = new Float32Array(p.count * 2), t = THREE.MathUtils.degToRad(it.rot_y || 0);
    for (let i = 0; i < p.count; i++) {
      const x = p.getX(i) * m.scale.x + m.position.x - it.pos[0], y = p.getY(i) * m.scale.x + m.position.y - it.pos[1], z = p.getZ(i) * m.scale.x + m.position.z - it.pos[2];
      uv[i * 2] = (x * Math.cos(t) - z * Math.sin(t)) / it.size[0] + 0.5; uv[i * 2 + 1] = y / it.size[1] + 0.5;
    }
    m.geometry.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
  }
  /** The cut edge of the walls, floor and ceiling, where the near wall has been taken away. */
  function edge() {
    const z0 = U.uLo.value.z, xs = room.outline.filter((p) => Math.abs(p[1] - z0) < 0.01).map((p) => p[0]);
    const a = Math.min(...xs), b = Math.max(...xs), h = room.height, t = 0.07;
    const s = new THREE.Shape(), r = 0.03;
    s.moveTo(a - t + r, -t); s.lineTo(b + t - r, -t); s.quadraticCurveTo(b + t, -t, b + t, -t + r); s.lineTo(b + t, h + t - r); s.quadraticCurveTo(b + t, h + t, b + t - r, h + t);
    s.lineTo(a - t + r, h + t); s.quadraticCurveTo(a - t, h + t, a - t, h + t - r); s.lineTo(a - t, -t + r); s.quadraticCurveTo(a - t, -t, a - t + r, -t);
    const o = new THREE.Path(); o.moveTo(a, 0); o.lineTo(a, h); o.lineTo(b, h); o.lineTo(b, 0); o.closePath(); s.holes.push(o);
    const g = new THREE.ShapeGeometry(s, 6);
    const m = new THREE.Mesh(g, new THREE.MeshBasicMaterial({color: new THREE.Color(LOOK.colours.panel), side: THREE.DoubleSide, toneMapped: false}));
    m.position.z = z0 - 0.001; m.name = "edge";
    return m;
  }
  /** What shiny things see: the whole room once, from the middle of it. */
  function reflections() {
    if (!world) return;
    const keep = {lamp: U.uLamp.value.clone(), win: U.uWindow.value.clone(), scr: U.uScreen.value.clone()};
    U.uProbe.value.set((U.uLo.value.x + U.uHi.value.x) * 0.45, room.height * 0.55, U.uLo.value.z * 0.45 + U.uHi.value.z * 0.55);
    U.uLamp.value.setScalar(1); U.uWindow.value.set(0.5, 0.5, 0.5); U.uScreen.value.set(0.5, 0.5, 0.5);
    U.uEnv.value?.dispose?.();
    const rt = new THREE.WebGLCubeRenderTarget(128, {type: THREE.HalfFloatType, generateMipmaps: true, minFilter: THREE.LinearMipmapLinearFilter});
    const cam = new THREE.CubeCamera(0.05, 20, rt);
    cam.position.copy(U.uProbe.value);
    U.uCapture.value = 1; U.uHasEnv.value = 0; sterling.group.visible = false; if (lampGlow) lampGlow.visible = false;
    scene.add(cam); cam.update(renderer, scene); scene.remove(cam);
    U.uCapture.value = 0; sterling.group.visible = true; if (lampGlow) lampGlow.visible = true;
    U.uEnv.value = rt.texture; U.uHasEnv.value = 1;
    U.uLamp.value.copy(keep.lamp); U.uWindow.value.copy(keep.win); U.uScreen.value.copy(keep.scr);
  }

  // ---------- light ----------
  const want = {lamp: new THREE.Vector3(), window: new THREE.Vector3(), screen: new THREE.Vector3(), accent: new THREE.Color(...linear(LOOK.colours.text)), dim: 1, colour: L.colour};
  let lampTau = 0.01;
  /** The lamp as it really is: its colour as light, and how bright (0 to 1). Everything glides there. */
  function setLamp({on, colour, level}, slow = false) {
    want.lamp.set(...(on ? colour : [0, 0, 0])).multiplyScalar(on ? L.lamp * level ** L.lampCurve : 0);
    lampTau = slow ? 1.6 : LOOK.motion.lamp / 3;
    kick();
  }
  function setAccent(css) { want.accent.setRGB(...linear(css)); kick(); }
  /** How high the sun is, in degrees: it's daylight outside, dusk or night. */
  function setSun(deg) {
    const d = THREE.MathUtils.smoothstep(deg, -7, 12), dusk = Math.exp(-(((deg + 1) / 5) ** 2));
    const mix = (a, b) => a.map((v, i) => v * (1 - d) + b[i] * d);
    want.window.set(...mix(L.night.colour, L.day.colour)).multiplyScalar(L.night.level * (1 - d) + L.day.level * d);
    U.uSkyTop.value.set(...mix([0.011, 0.015, 0.055], [0.30, 0.47, 0.78])).add(V([0.05, 0.035, 0.07]).multiplyScalar(dusk));
    U.uSkyLow.value.set(...mix([0.046, 0.058, 0.150], [0.72, 0.80, 0.88])).add(V([0.42, 0.20, 0.09]).multiplyScalar(dusk));
    U.uStars.value = 1 - d;
    kick();
  }
  want.screen.set(0.9, 0.95, 1.0).multiplyScalar(L.screen);
  setSun(-20);

  // ---------- camera ----------
  const pose = {at: V([1.3, 1.6, -5]), to: V([1.3, 1, 1]), fov: 30, shift: new THREE.Vector2()};
  let glide = null, view = "calm", front = null, spot = "talk";
  const size = new THREE.Vector3();
  function target(v) {
    const P = phone ? LOOK.camera.phone : LOOK.camera.wall;
    if (!room) return {at: V([0, 0, -4]), to: V([0, 0, 0]), fov: 30, shift: [0, 0]};
    const lo = U.uLo.value, hi = U.uHi.value, own = room.camera?.[phone ? "phone" : "wall"] || {};
    const put = (s) => V([lo.x + (hi.x - lo.x) * s[0], lo.y + (hi.y - lo.y) * s[1], lo.z + (hi.z - lo.z) * s[2]]);
    const t = v.startsWith("zoom:") && places.get(v.slice(5));
    if (t) {
      const c = t.box.getCenter(V([0, 0, 0])), s = t.box.getSize(size), wide = Math.max(s.x, s.y, s.z, 0.12) * t.room;
      const at = c.clone().addScaledVector(t.out, wide / (2 * Math.tan(THREE.MathUtils.degToRad(13))));
      for (let i = 0; i < 40 && !within(at); i++) at.lerp(c, 0.05);
      const fov = THREE.MathUtils.radToDeg(2 * Math.atan(wide / 2 / at.distanceTo(c)));
      return {at, to: c, fov: Math.min(58, phone ? fov * 1.25 : fov), shift: LOOK.camera.aside[!phone ? "wall" : front === "glance" ? "phoneGlance" : "phone"]};
    }
    return {at: own.at ? V(own.at) : put(P.at), to: own.to ? V(own.to) : put(P.to), fov: own.fov || P.fov, shift: own.shift || P.shift};
  }
  /** Is this somewhere you could stand: inside the walls, under the ceiling? */
  function within(p) {
    if (p.y < 0.2 || p.y > room.height - 0.12) return false;
    let odd = false;
    const o = room.outline, gap = 0.08;
    for (let i = 0, j = o.length - 1; i < o.length; j = i++) {
      const [x0, z0] = o[j], [x1, z1] = o[i], dx = x1 - x0, dz = z1 - z0;
      const k = Math.max(0, Math.min(1, ((p.x - x0) * dx + (p.z - z0) * dz) / (dx * dx + dz * dz || 1)));
      if (Math.hypot(p.x - x0 - k * dx, p.z - z0 - k * dz) < gap) return false;
      if ((z1 > p.z) !== (z0 > p.z) && p.x < ((x0 - x1) * (p.z - z1)) / (z0 - z1) + x1) odd = !odd;
    }
    return odd;
  }
  function aim() {
    camera.position.copy(pose.at); camera.up.set(0, 1, 0); camera.lookAt(pose.to);
    camera.fov = pose.fov;
    camera.aspect = W / H;
    const {x, y, s, t} = alone || {x: 0, y: 0, s: W, t: H};
    camera.setViewOffset(W, H, x - pose.shift.x * W, y + pose.shift.y * H, s, t);
    camera.updateProjectionMatrix(); camera.updateMatrixWorld();
  }
  /**
   * Look at the room from somewhere: calm, or zoom:thing. inFront: Sterling comes forward and the room dims behind it,
   * as "talk", "beside" (there's something next to it), "glance" (it's small, and the room shows the thing) or "dash".
   */
  function go(v, {inFront = null, now = false} = {}) {
    const same = v === view && !now;
    view = v; front = inFront;
    spot = front || (room ? spot : "calm");
    const cut = now || still.matches, t = target(v);
    if (!same || !glide) {
      const there = pose.at.distanceTo(t.at) < 0.02 && Math.abs(pose.fov - t.fov) < 0.1 && Math.hypot(pose.shift.x - t.shift[0], pose.shift.y - t.shift[1]) < 0.01;
      glide = {from: {at: pose.at.clone(), to: pose.to.clone(), fov: pose.fov, shift: pose.shift.clone()}, dest: t, t: cut ? 1 : 0, secs: cut ? 0.001 : there ? 0.01 : LOOK.motion.glide};
    }
    want.dim = front === "dash" ? L.dim.dash : front === "glance" ? L.dim.glance : front ? L.dim.talk : v.startsWith("zoom:") ? L.dim.zoom : 1;
    forward.want = front || !room ? 1 : 0;
    const p = LOOK.sterling.place[phone ? "phone" : "wall"][spot];
    if (cut || forward.now < 0.02) forward.at = [...p];              // it comes from its place in the room, not from where it was last time
    if (cut) { U.uDim.value = want.dim; forward.now = forward.want; }
    kick();
  }
  const forward = {now: 0, want: 0, at: [0, 0, 0.3]};

  // ---------- Sterling's place ----------
  const homeAt = V([0, 0, 0]);
  function placeSterling(dt, cut) {
    const k = cut ? 1 : 1 - Math.exp(-dt / ((forward.want ? LOOK.motion.forward : LOOK.motion.settle) / 3.2));
    forward.now += (forward.want - forward.now) * k;
    const to = LOOK.sterling.place[phone ? "phone" : "wall"][spot];
    let off = 0;
    for (let i = 0; i < 3; i++) { forward.at[i] += (to[i] - forward.at[i]) * k; off = Math.max(off, Math.abs(to[i] - forward.at[i])); }
    const e = forward.now, h = H, w = W;
    const dist = 1.5, tall = 2 * dist * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2));
    const [x, y, share] = forward.at, r = (tall * share) / 2;
    const near = V([(x - pose.shift.x) * tall * (w / h), (y - pose.shift.y) * tall, -dist]).applyMatrix4(camera.matrixWorld);   // the camera's own shift doesn't move it
    const g = sterling.group, R = LOOK.sterling.radius * (1 - e) + r * e;
    g.position.lerpVectors(homeAt, near, e);
    g.scale.setScalar(R);
    sterling.setSize((R * h) / (camera.position.distanceTo(g.position) * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2))));
    U.uOrbR.value = LOOK.sterling.radius * (1 - e);
    // A wide view stretches a ball that's off to one side into an egg. Squash it by as much, that way, and it looks round.
    const ray = g.position.clone().sub(camera.position).normalize(), ahead = camera.getWorldDirection(new THREE.Vector3()), c = ray.dot(ahead);
    const v = ahead.addScaledVector(ray, -c), q = v.lengthSq() > 1e-6 ? c - 1 : 0, p = g.position;
    v.normalize();
    g.matrix.set(R * (1 + q * v.x * v.x), R * q * v.x * v.y, R * q * v.x * v.z, p.x, R * q * v.y * v.x, R * (1 + q * v.y * v.y), R * q * v.y * v.z, p.y,
      R * q * v.z * v.x, R * q * v.z * v.y, R * (1 + q * v.z * v.z), p.z, 0, 0, 0, 1);
    g.matrixWorldNeedsUpdate = true;
    U.uOrb.value.copy(homeAt).lerp(near, Math.min(1, e * 0.6));
    if (Math.abs(forward.want - forward.now) > 0.0015 || (e > 0.01 && off > 0.0006)) return true;
    forward.now = forward.want;
    return false;
  }

  // ---------- drawing, only when something changed ----------
  function kick() { if (!raf) { last = 0; raf = requestAnimationFrame(frame); } }
  /** Move everything on by dt seconds. Says what's still moving: the room (or the view of it), and Sterling. */
  function step(dt) {
    let moving = false;
    const near = (a, b, e) => a.distanceTo(b) < e, k = (tau) => 1 - Math.exp(-dt / tau);
    if (glide) {
      glide.t = Math.min(1, glide.t + dt / glide.secs);
      const e = ease(glide.t), {from, dest} = glide;
      pose.at.lerpVectors(from.at, dest.at, e); pose.to.lerpVectors(from.to, dest.to, e);
      pose.fov = from.fov + (dest.fov - from.fov) * e;
      pose.shift.set(from.shift.x + (dest.shift[0] - from.shift.x) * e, from.shift.y + (dest.shift[1] - from.shift.y) * e);
      if (glide.t >= 1) glide = null;
      moving = true;
      aim(); tellPlaces();
    }
    for (const [u, w, tau] of [["uLamp", want.lamp, lampTau], ["uWindow", want.window, 0.5], ["uScreen", want.screen, 0.3]]) {
      const v = U[u].value;
      if (!near(v, w, 0.0015)) { v.lerp(w, still.matches ? 1 : k(tau)); moving = true; } else v.copy(w);
    }
    const a = U.uAccent.value, da = Math.abs(a.r - want.accent.r) + Math.abs(a.g - want.accent.g) + Math.abs(a.b - want.accent.b);
    if (da > 0.002) { a.lerp(want.accent, k(LOOK.accent.fade / 3)); moving = true; } else a.copy(want.accent);
    if (Math.abs(U.uDim.value - want.dim) > 0.002) { U.uDim.value += (want.dim - U.uDim.value) * k(0.22); moving = true; } else U.uDim.value = want.dim;
    if (Math.abs(U.uSat.value - want.colour) > 0.004) { U.uSat.value += (want.colour - U.uSat.value) * k(0.5); moving = true; } else U.uSat.value = want.colour;
    U.uRest.value.copy(U.uWindow.value).add(U.uScreen.value);
    if (world && !alone) world.visible = U.uDim.value > 0.004;
    if (lampGlow) {
      const v = U.uLamp.value, m = Math.max(v.x, v.y, v.z, 1e-6), f = 0.62 * Math.min(1, (m / L.lamp) ** 0.5) * U.uDim.value;
      const soft = (c) => (0.45 + 0.55 * (c / m) ** 0.5) * f, r = soft(v.x), g = soft(v.y), b = soft(v.z);      // paler than the lamp, as a bright light looks to the eye
      const y = 0.2126 * r + 0.7152 * g + 0.0722 * b, sat = Math.min(1, U.uSat.value / L.colour), grey = (c) => y + (c - y) * sat;
      lampGlow.userData.colour.setRGB(grey(r), grey(g), grey(b));
      lampGlow.visible = f > 0.01;
    }
    sterling.setLevel(level);
    const itself = sterling.step(dt, still.matches);
    if (placeSterling(dt, still.matches)) moving = true;
    const g = sterling.uniforms.uGlow.value;
    U.uOrbLight.value.set(a.r, a.g, a.b).multiplyScalar(g * (0.05 + 0.10 * forward.now));
    sterling.uniforms.uEnvLift.value = 1 + 0.6 * forward.now;
    const t = sterling.uniforms.uTint.value; t.copy(a);
    return {moving, itself};
  }
  /** Keep the room as a still picture, and from now on draw only the square round Sterling. */
  function apart() {
    const g = sterling.group, P = renderer.getPixelRatio(), p = g.position.clone().project(camera), snap = (v) => Math.floor(v * P) / P;
    const r = (REACH * g.scale.x * H) / (2 * camera.position.distanceTo(g.position) * Math.tan(THREE.MathUtils.degToRad(camera.fov / 2))) + 2;
    const cx = (p.x * 0.5 + 0.5) * W, cy = (0.5 - p.y * 0.5) * H, x = snap(Math.max(0, cx - r)), y = snap(Math.max(0, cy - r));
    const s = snap(Math.min(W, cx + r) - x), t = snap(Math.min(H, cy + r) - y);
    if (!(s > 8 && t > 8) || s * t > 0.6 * W * H) return false;       // off the screen, or nearly all of it: nothing to save
    g.visible = false; renderer.render(scene, camera); g.visible = true;
    behind.width = canvas.width; behind.height = canvas.height;
    behind.getContext("2d", {alpha: false}).drawImage(canvas, 0, 0);
    behind.style.visibility = "";
    alone = {x, y, s, t, world: world?.visible};
    if (world) world.visible = false;
    Object.assign(canvas.style, {left: `${x}px`, top: `${y}px`, right: "auto", bottom: "auto", width: `${s}px`, height: `${t}px`});
    renderer.setSize(s, t, false); renderer.setClearAlpha(0);
    aim();
    return true;
  }
  /** The whole view again. */
  function together() {
    if (!alone) return;
    if (world) world.visible = alone.world;
    alone = null;
    for (const k of ["left", "top", "right", "bottom", "width", "height"]) canvas.style[k] = "";
    renderer.setSize(W, H, false); renderer.setClearAlpha(1);
    behind.style.visibility = "hidden";
    aim(); tellPlaces();
  }
  function frame(t) {
    raf = 0;
    const dt = last ? Math.min(0.05, (t - last) / 1000) : 1 / 60;
    if (last) spent.push(t - last);
    if (spent.length > 20000) spent.splice(0, 10000);
    last = t;
    const had = alone, {moving, itself} = step(dt);
    if (moving || redraw) { together(); redraw = false; calm = 0; }
    else if (itself && !alone && ++calm > 2) apart();
    renderer.render(scene, camera);
    frames++;
    if (had !== alone) last = 0;                                  // changing over takes a moment; it isn't a late frame
    if (moving || (itself && sterling.state.mode !== "thinking")) raf = requestAnimationFrame(frame);
    else if (itself) raf = setTimeout(() => { raf = requestAnimationFrame(frame); }, 18);   // slow and steady: half as many is plenty, and its voice is being made meanwhile
    else last = 0;
  }

  // ---------- things you can tap ----------
  // Where each one is, unless the room file says otherwise under "things": {"music": {"piece": "soundbar"}, "light.desk": {"at": [x, y, z], "size": 0.2}}.
  const SPOT = {music: {pieces: ["soundbar"]}, light: {pieces: ["lamp", "lamp_globe"]}, sterling: {pieces: ["monitor", "monitor_screen"], ball: true}, bed: {pieces: ["covers"]},
    window: {window: true}, heating: {pieces: ["radiator"]}};
  /** Say which things are really there, by id. Gives back the ones that have a place in this room. */
  function setThings(ids) {
    together();
    places.clear();
    for (const id of room ? ids : []) {
      const spot = {...SPOT[id], ...room.things?.[id]}, look = {...LOOK.camera.zoom.any, ...LOOK.camera.zoom[id], ...spot}, box = new THREE.Box3(), w = room.window;
      if (spot.at) box.setFromCenterAndSize(V(spot.at), V([1, 1, 1]).multiplyScalar(spot.size || 0.2));
      else if (spot.window && w) box.set(V([w.x[0], w.y[0], w.wall_z]), V([w.x[1], w.y[1], w.glass_z]));
      else (spot.piece ? [spot.piece] : spot.pieces || []).forEach((n) => { const m = pieces.get(n); if (m) { m.updateWorldMatrix(true, false); box.expandByObject(m); } });
      if (box.isEmpty()) continue;
      if (spot.ball) box.expandByPoint(V([homeAt.x, homeAt.y - LOOK.sterling.radius, homeAt.z]));
      const out = V(look.out).normalize(), turn = id === "sterling" ? room.items?.monitor?.rot_y : 0;      // a screen is looked at from its front
      places.set(id, {box, out: turn ? out.applyAxisAngle(V([0, 1, 0]), THREE.MathUtils.degToRad(turn)) : out, room: look.room});
    }
    tellPlaces(); redraw = true; kick();
    return [...places.keys()];
  }
  function tellPlaces() {
    if (alone) return;                                             // nothing in the room has moved since
    const w = W, h = H, out = [], p = V([0, 0, 0]);
    for (const [id, {box}] of places) {
      let x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9, behind = false;
      for (let i = 0; i < 8; i++) {
        p.set(i & 1 ? box.max.x : box.min.x, i & 2 ? box.max.y : box.min.y, i & 4 ? box.max.z : box.min.z).project(camera);
        if (p.z > 1) behind = true;
        const x = (p.x * 0.5 + 0.5) * w, y = (0.5 - p.y * 0.5) * h;
        x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y);
      }
      if (!behind) out.push({id, x: x0, y: y0, w: x1 - x0, h: y1 - y0});
    }
    onPlaces(out);
  }

  function resize() {
    together();
    W = canvas.clientWidth || innerWidth; H = canvas.clientHeight || innerHeight;
    renderer.setSize(W, H, false);
    renderer.getDrawingBufferSize(U.uSize.value);
    const t = target(view);
    if (!glide) { pose.at.copy(t.at); pose.to.copy(t.to); pose.fov = t.fov; pose.shift.set(...t.shift); }
    aim(); tellPlaces(); redraw = true; kick();
  }
  canvas.addEventListener("webglcontextlost", (e) => e.preventDefault());
  canvas.addEventListener("webglcontextrestored", () => { together(); reflections(); redraw = true; kick(); });

  await furnish();
  const it = room?.items?.monitor;
  if (room) {
    // At rest it sits on the desk, under the wall screen.
    const t = THREE.MathUtils.degToRad(it?.rot_y || 0), desk = room.items.desk;
    const h = room.sterling?.at || (it && desk ? [it.pos[0] + 0.10 * Math.sin(t), desk.top + LOOK.sterling.radius, it.pos[2] + 0.10 * Math.cos(t)] : [(U.uLo.value.x + U.uHi.value.x) / 2, room.height * 0.55, U.uHi.value.z * 0.7]);
    homeAt.set(...h);
  }
  resize();
  go("calm", {now: true});

  return {
    room, renderer, scene, camera, pieces, sterling, uniforms: U,
    go, setLamp, setAccent, setSun, setThings, resize, kick,
    get view() { return view; }, get inFront() { return front; },
    setMode(m) { sterling.setMode(m); kick(); },
    setLevel(v) { level = v; if (v > 0.01) kick(); },
    /** Deep Think: the whole room drains to greys. */
    setDeep(on) { sterling.setDeep(on); want.colour = on ? 0 : L.colour; kick(); },
    setAwake(on) { sterling.setAwake(on); kick(); },
    /** Frames drawn since the last call, and how long each took. */
    stats() { const s = spent.splice(0), n = frames; frames = 0; const secs = (performance.now() - began) / 1000; began = performance.now(); return {frames: n, secs, gaps: s}; },
    lost: () => renderer.getContext().isContextLost(),
    dispose() { cancelAnimationFrame(raf); clearTimeout(raf); raf = -1; behind.remove(); renderer.dispose(); renderer.forceContextLoss(); },
  };
}
