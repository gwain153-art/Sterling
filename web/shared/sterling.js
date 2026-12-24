// Sterling: a silver ball made of turned discs. At rest it's shut, with one thin line of light round it while it can hear
// its name. When it listens the discs part and light comes out between them; when it speaks they move with its real
// voice, from the middle outwards. It reflects the room it's in, so it takes the lamp's colour by itself.
import * as THREE from "three";
import {LOOK} from "./look.js";

const VERT = `
attribute float aDisc; attribute float aEdge;
uniform float uOpen, uGap, uAmp[DISCS], uFine;
varying vec3 vN, vW; varying float vEdge, vY;
void main() {
  int i = int(aDisc + 0.5);
  float mid = (float(DISCS) - 1.0) / 2.0, k = (aDisc - mid) / mid;
  vec3 p = position;
  float a = uAmp[i];
  p.xz *= 1.0 + a * 0.16;
  float own = (2.0 * aDisc + 1.0) / float(DISCS) - 1.0;            // the middle of this disc
  p.y = own + (p.y - own) * (1.0 - 0.5 * uOpen) + k * uGap;         // it opens by the discs growing thinner, so it stays round
  vEdge = aEdge * uFine; vY = position.y;
  vec4 w = modelMatrix * vec4(p, 1.0);
  vW = w.xyz;
  vN = normalize(mat3(modelMatrix) * mix(normalize(position + vec3(0.0, 1e-4, 0.0)), normal, uFine));   // from across the room, one smooth ball
  gl_Position = projectionMatrix * viewMatrix * w;
}`;

// The metal: reflections of the room, plus a soft light and a dark floor of its own so it never disappears in the dark.
const FRAG = `
uniform samplerCube uEnv; uniform float uHasEnv, uEnvLift, uOpen, uGlow, uDull, uShow, uFine, uAwake;
uniform vec3 uLamp, uRest, uAccent, uTint;
varying vec3 vN, vW; varying float vEdge, vY;
ENV_BITS
void main() {
  vec3 n = normalize(vN), v = normalize(cameraPosition - vW), r = reflect(-v, n);
  float nv = max(dot(n, v), 0.0);
  // a studio of its own: a wide soft light above, a tall one to the left, a thin line along the horizon
  float sky = smoothstep(-0.05, 0.9, r.y), tall = smoothstep(0.55, 0.93, dot(r, normalize(vec3(-0.80, 0.30, -0.52)))), low = smoothstep(0.80, 0.99, dot(r, normalize(vec3(0.72, -0.28, -0.62))));
  vec3 studio = vec3(0.020) + vec3(0.55) * sky * sky + vec3(1.5) * tall * tall + vec3(0.22) * low + 0.05 * smoothstep(0.16, 0.0, abs(r.y + 0.10));
  studio *= mix(vec3(1.0), uTint, 0.45);
  vec3 seen = studio * 0.8;
  if (uHasEnv > 0.5) {
    vec4 e = textureLod(uEnv, r, mix(2.6, 1.6, uFine));
    seen = (e.rgb * uLamp + e.a * uRest) * uEnvLift + studio * 0.30;
  }
  vec3 metal = vec3(0.93, 0.915, 0.89);
  float f = pow(1.0 - nv, 4.0);
  vec3 c = seen * mix(metal, vec3(1.0), f);
  c *= mix(1.0, 0.35, vEdge * (1.0 - uOpen * 0.6));                 // the seams are darker while it's shut
  float inner = vEdge * uOpen;
  c += uAccent * inner * uGlow * (0.9 + 1.6 * (1.0 - nv));          // and catch the light from inside when it isn't
  float line = vY / mix(0.085, 0.022, uFine);
  c += mix(uAccent, vec3(1.0), 0.25) * exp(-line * line) * uAwake * (1.0 - uOpen) * 1.5;
  c = mix(c, vec3(dot(c, vec3(0.3, 0.59, 0.11))), uDull);
  gl_FragColor = vec4(finish(c), uShow);
}`;

/** One disc of the ball between two heights, its rims rounded over: points of (radius, height, how deep in a seam). */
function rim(y0, y1, soft) {
  const at = (y) => Math.sqrt(Math.max(0, 1 - y * y)), out = [], n = 5;
  const inner = (y) => Math.max(at(y) * 0.45, 0.001);
  out.push([inner(y0), y0, 1]);
  const lo = at(y0), hi = at(y1);
  if (lo > 0.05) { out.push([lo - soft * 1.6, y0, 1], [lo - soft * 0.5, y0 + soft * 0.16, 0.75]); }
  for (let i = 0; i <= n; i++) { const y = y0 + soft + (y1 - y0 - 2 * soft) * (i / n); out.push([at(y), y, 0]); }
  if (hi > 0.05) { out.push([hi - soft * 0.5, y1 - soft * 0.16, 0.75], [hi - soft * 1.6, y1, 1]); }
  out.push([inner(y1), y1, 1]);
  return out;
}

function discs(count, around = 96) {
  const pos = [], nor = [], disc = [], edge = [], idx = [];
  const th = (i) => -1 + (2 * i) / count;                            // equal slices, like a turned bead
  for (let d = 0; d < count; d++) {
    const pr = rim(th(d), th(d + 1), Math.min(0.02, 0.2 / count));
    const nrm = pr.map((_, i) => {
      const a = pr[Math.max(0, i - 1)], b = pr[Math.min(pr.length - 1, i + 1)];
      const dr = b[0] - a[0], dy = b[1] - a[1], l = Math.hypot(dr, dy) || 1;
      return pr[i][2] === 0 ? [pr[i][0], pr[i][1]] : [dy / l, -dr / l];
    });
    const base = pos.length / 3;
    for (let k = 0; k <= around; k++) {
      const a = (k / around) * Math.PI * 2, c = Math.cos(a), s = Math.sin(a);
      pr.forEach(([r, y, e], i) => { pos.push(r * c, y, r * s); nor.push(nrm[i][0] * c, nrm[i][1], nrm[i][0] * s); disc.push(d); edge.push(e); });
    }
    const m = pr.length;
    for (let k = 0; k < around; k++) for (let i = 0; i < m - 1; i++) {
      const a = base + k * m + i, b = base + (k + 1) * m + i;
      idx.push(a, a + 1, b, b, a + 1, b + 1);
    }
  }
  const g = new THREE.BufferGeometry();
  g.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
  g.setAttribute("normal", new THREE.Float32BufferAttribute(nor, 3));
  g.setAttribute("aDisc", new THREE.Float32BufferAttribute(disc, 1));
  g.setAttribute("aEdge", new THREE.Float32BufferAttribute(edge, 1));
  g.setIndex(idx);
  return g;
}

/** A soft round glow that always faces you. Worked out for every pixel, so it fades to nothing without a visible edge. */
export function makeGlow(size, behind = false) {
  const uniforms = {uColour: {value: new THREE.Color(0, 0, 0)}, uSize: {value: size}};
  const m = new THREE.Mesh(new THREE.PlaneGeometry(2, 2), new THREE.ShaderMaterial({
    uniforms, transparent: true, depthWrite: false, depthTest: !behind, blending: THREE.CustomBlending, blendSrc: THREE.OneFactor, blendDst: THREE.OneMinusSrcAlphaFactor, toneMapped: false,
    vertexShader: "uniform float uSize; varying vec2 vQ; void main() { vQ = position.xy; vec4 p = modelViewMatrix * vec4(0.0, 0.0, 0.0, 1.0); p.xy += position.xy * uSize * length(modelMatrix[0].xyz); gl_Position = projectionMatrix * p; }",
    fragmentShader: `uniform vec3 uColour; varying vec2 vQ;
      void main() { float r = dot(vQ, vQ); if (r > 1.0) discard; float g = exp(-4.2 * r) * (1.0 - r) * (1.0 - r);
        float n = fract(52.9829189 * fract(dot(gl_FragCoord.xy, vec2(0.06711056, 0.00583715)))) - 0.5;
        vec3 c = max(uColour * g + n / 255.0 * step(0.002, max(uColour.r, max(uColour.g, uColour.b)) * g), 0.0);
        gl_FragColor = vec4(c, max(c.r, max(c.g, c.b))); }`,
  }));
  m.frustumCulled = false;
  m.userData.colour = uniforms.uColour.value;
  return m;
}

const GREY = new THREE.Color(0.75, 0.75, 0.75);
/** How far its glow reaches, in ball radiuses. Nothing of Sterling is drawn outside this. */
export const REACH = 2.3;

export function makeSterling(shared, finishGlsl) {
  const S = LOOK.sterling, N = S.discs;
  const group = new THREE.Group(), tilt = new THREE.Group();
  group.add(tilt);
  const uniforms = {
    ...shared, uGap: {value: 0}, uAmp: {value: new Float32Array(N)}, uFine: {value: 1}, uAwake: {value: 0}, uOpen: {value: 0}, uGlow: {value: 0},
    uDull: {value: 0}, uEnvLift: {value: 1}, uTint: {value: new THREE.Color(1, 1, 1)}, uShow: {value: 1},
  };
  const shell = new THREE.Mesh(discs(N), new THREE.ShaderMaterial({
    uniforms, vertexShader: VERT.replaceAll("DISCS", String(N)), fragmentShader: FRAG.replace("ENV_BITS", finishGlsl), transparent: true, toneMapped: false,
  }));
  // The light inside: a smaller ball you only see between the discs.
  const coreMat = new THREE.ShaderMaterial({
    uniforms: {...shared, uGlow: uniforms.uGlow, uDull: uniforms.uDull, uShow: uniforms.uShow, uOpen: uniforms.uOpen},
    vertexShader: "varying vec3 vN, vW; void main() { vec4 w = modelMatrix * vec4(position, 1.0); vW = w.xyz; vN = normalize(mat3(modelMatrix) * normal); gl_Position = projectionMatrix * viewMatrix * w; }",
    fragmentShader: `uniform vec3 uAccent; uniform float uGlow, uDull, uShow, uOpen; varying vec3 vN, vW;
      ${finishGlsl}
      void main() { float nv = max(dot(normalize(vN), normalize(cameraPosition - vW)), 0.0);
        vec3 c = mix(uAccent, vec3(1.0), 0.35 * nv) * (0.10 + 3.4 * uGlow) * (0.35 + 0.65 * nv);
        c = mix(c, vec3(dot(c, vec3(0.3, 0.59, 0.11))), uDull); gl_FragColor = vec4(finish(c), uShow); }`,
    transparent: true, toneMapped: false,
  });
  const core = new THREE.Mesh(new THREE.SphereGeometry(0.62, 48, 24), coreMat);
  const halo = makeGlow(REACH, true);
  halo.renderOrder = -1;
  tilt.add(shell, core);
  group.add(halo);

  // What it's doing, and how far along it is. All of it follows something real: his voice, its voice, or a job going on.
  // hush: his words are being worked out, which takes the whole processor, so it closes and holds quite still.
  const st = {mode: "idle", open: 0, glow: 0.0, level: 0, heard: new Float32Array(64), spin: 0, sway: 0, dull: 0, wantDull: 0, awake: 0, wantAwake: 0};
  const goal = {idle: [0.0, 0.0], listening: [1, 0.72], hush: [0.30, 0.50], thinking: [0.32, 0.42], speaking: [0.62, 0.62]};
  return {
    group, uniforms, state: st,
    setMode(m) {
      st.mode = goal[m] ? m : "idle";
      if (m === "listening") { st.glow = Math.max(st.glow, 0.5); st.open = Math.max(st.open, 0.35); }   // the first sign that it heard him is in the very next frame
    },
    setLevel(v) { st.level = Math.max(0, Math.min(1, v)); },
    setDeep(on) { st.wantDull = on ? 1 : 0; },
    /** Whether it can hear its name right now: the line of light. */
    setAwake(on) { st.wantAwake = on ? 1 : 0; },
    /** How big it is on the screen, in pixels across: its seams only show when there's room for them. */
    setSize(px) { uniforms.uFine.value = THREE.MathUtils.smoothstep(px, 90, 220); },
    /** Move on by dt seconds. True while there's still something moving. */
    step(dt, still) {
      const [o, g] = goal[st.mode], ease = (tau) => (still ? 1 : 1 - Math.exp(-dt / tau));
      st.open += (o - st.open) * ease(st.mode === "hush" ? 0.055 : o > st.open ? 0.10 : 0.32);
      const loud = st.mode === "speaking" ? st.level : st.mode === "listening" ? 0.55 * st.level : 0, wantGlow = g * (st.mode === "speaking" ? 0.55 + 0.9 * loud : 1);
      st.glow += (wantGlow - st.glow) * ease(0.07);
      st.dull += (st.wantDull - st.dull) * ease(0.4);
      st.awake += (st.wantAwake - st.awake) * ease(0.4);
      // the voice goes in at the middle and works its way out to both ends
      st.heard.copyWithin(1, 0, 63); st.heard[0] = loud;
      const mid = (N - 1) / 2, amp = uniforms.uAmp.value;
      let moving = Math.abs(o - st.open) > 0.002 || Math.abs(wantGlow - st.glow) > 0.004 || Math.abs(st.wantDull - st.dull) > 0.004 || Math.abs(st.wantAwake - st.awake) > 0.004 || loud > 0.004;
      for (let i = 0; i < N; i++) {
        const d = Math.abs(i - mid), want = st.heard[Math.min(63, Math.round(d * 1.1))] * (1 - 0.55 * (d / mid));
        amp[i] += (want - amp[i]) * ease(0.035);
        if (amp[i] > 0.003) moving = true;
      }
      if (st.sway > 0) st.spin += dt * 0.9;
      if (st.mode === "thinking" && !still) moving = true;
      uniforms.uOpen.value = st.open;
      uniforms.uGap.value = 0.05 * st.open + 0.07 * loud;
      uniforms.uGlow.value = st.glow * S.glow;
      uniforms.uDull.value = st.dull;
      uniforms.uAwake.value = st.awake;
      const wantSway = st.mode === "thinking" && !still ? 1 : 0;
      st.sway += (wantSway - st.sway) * ease(0.25);
      if (Math.abs(wantSway - st.sway) > 0.004) moving = true; else st.sway = wantSway;
      tilt.rotation.set(0.42 - 0.16 * st.open + 0.08 * st.sway * Math.cos(st.spin * 1.7), 0, 0.30 + 0.10 * st.sway * Math.sin(st.spin * 1.7));
      const h = halo.userData.colour, a = shared.uAccent.value;
      h.setRGB(a.r ** 0.4545, a.g ** 0.4545, a.b ** 0.4545).lerp(GREY, st.dull).multiplyScalar(0.36 * (st.glow + 0.16 * st.awake) * uniforms.uShow.value);
      halo.visible = st.glow + st.awake > 0.01;
      return moving;
    },
    dispose() { shell.geometry.dispose(); shell.material.dispose(); core.geometry.dispose(); coreMat.dispose(); halo.material.dispose(); },
  };
}
