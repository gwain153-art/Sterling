"""The bed covers: a duvet pushed down the bed and hanging over its open side, a throw across the end, and two pillows, the
top one with the dent a head leaves. The throw is dropped onto the bed and left to settle, which is what makes its folds
look right. A duvet is too thick and soft to come out well that way, so its folds are drawn."""
from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path

import bpy
import numpy as np

import scene
from furniture import Fin, Piece
from shapes import rbox, sheet


def solid(name, geo, thick=0.004, rub=60.0):
    """Something the cloth lands on."""
    p = Piece().put(geo, Fin("#808080"))
    ob = scene.mesh(name, scene.flatten(p), scene.material())
    ob.modifiers.new("hit", "COLLISION")
    c = ob.collision
    c.thickness_outer, c.thickness_inner, c.cloth_friction, c.damping = thick, 0.05, rub, 0.6
    c.use_culling = False
    return ob


def fall(P0, frames, *, rest=None, mass=0.35, stretch=22.0, bend=0.6, shrink=0.0, air=1.5, gap=0.006, self_hit=True, puff=None, wrap=None, quality=7):
    """Let a grid of points go as cloth and give back where it ends up. rest is its shape with no strain in it, when
    that isn't how it starts."""
    nu, nv = P0.shape[:2]
    me = bpy.data.meshes.new("cloth")
    faces = []
    for i in range(nu - 1):
        for j in range(nv - 1):
            a = i * nv + j
            faces.append((a, a + nv, a + nv + 1, a + 1))
    me.from_pydata(P0.reshape(-1, 3).tolist(), [], faces if wrap is None else wrap)
    ob = bpy.data.objects.new("cloth", me)
    sc = bpy.context.scene
    sc.collection.objects.link(ob)
    if rest is not None:
        ob.shape_key_add(name="start", from_mix=False)
        k = ob.shape_key_add(name="rest", from_mix=False)
        k.data.foreach_set("co", rest.astype(np.float32).ravel())
    m = ob.modifiers.new("cloth", "CLOTH")
    s, c = m.settings, m.collision_settings
    if rest is not None:
        s.rest_shape_key = ob.data.shape_keys.key_blocks["rest"]
    s.quality, s.mass, s.air_damping = quality, mass, air
    s.tension_stiffness = s.compression_stiffness = stretch
    s.shear_stiffness, s.bending_stiffness = stretch * 0.4, bend
    s.tension_damping = s.compression_damping = s.shear_damping = 12
    s.bending_damping = 0.8
    s.shrink_min = shrink
    if puff is not None:
        s.use_pressure, s.uniform_pressure_force = True, puff
    c.use_collision, c.distance_min, c.collision_quality = True, gap, 4
    c.use_self_collision, c.self_distance_min, c.self_friction = self_hit, gap, 8
    m.point_cache.frame_start, m.point_cache.frame_end = 1, frames
    t = time.time()
    for f in range(1, frames + 1):
        sc.frame_set(f)
    ev = ob.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
    out = np.empty(len(ev.vertices) * 3, np.float32)
    ev.vertices.foreach_get("co", out)
    print("  settled", nu * nv, "points in", round(time.time() - t, 1), "s", flush=True)
    bpy.data.objects.remove(ob, do_unlink=True)
    return out.reshape(P0.shape).astype(float)


def finer(P, k=2, k2=None):
    """A smoother version of a grid, with k steps for every one (Catmull-Rom), and k2 the other way."""
    def along(A, k):
        n = len(A)
        B = np.concatenate([2 * A[:1] - A[1:2], A, 2 * A[-1:] - A[-2:-1]])
        out = []
        for i in range(n - 1):
            p0, p1, p2, p3 = B[i], B[i + 1], B[i + 2], B[i + 3]
            for s in range(k):
                t = s / k
                out.append(0.5 * (2 * p1 + (p2 - p0) * t + (2 * p0 - 5 * p1 + 4 * p2 - p3) * t * t + (3 * p1 - p0 - 3 * p2 + p3) * t ** 3))
        out.append(A[-1])
        return np.array(out)
    return np.swapaxes(along(np.swapaxes(along(P, k), 0, 1), k2 or k), 0, 1)


def calm(P, times=1, by=0.5):
    """Take out the finest jitter."""
    for _ in range(times):
        Q = P.copy()
        Q[1:-1, 1:-1] = (P[:-2, 1:-1] + P[2:, 1:-1] + P[1:-1, :-2] + P[1:-1, 2:]) / 4
        P = P * (1 - by) + Q * by
    return P


def bumps(shape, seed, size):
    """Smooth random unevenness over a grid, about size points across."""
    rng = np.random.default_rng(seed)
    u, v = np.meshgrid(np.arange(shape[0]), np.arange(shape[1]), indexing="ij")
    out = np.zeros(shape)
    for _ in range(9):
        a, f = rng.random() * 6.28, 2 * math.pi / (size * (0.6 + rng.random()))
        out += np.sin((u * math.cos(a) + v * math.sin(a)) * f + rng.random() * 6.28)
    return out / 3.0


def kept(out: Path, name: str, about, make):
    """Settling takes a minute or so, so each cover is only done again when something about it changed."""
    f = out / f"cover-{name}-{hashlib.sha256(json.dumps(about, sort_keys=True).encode()).hexdigest()[:10]}.npy"
    if f.exists():
        return np.load(f)
    P = make()
    for old in out.glob(f"cover-{name}-*.npy"):
        old.unlink()
    np.save(f, P)
    return P


def pillow(w, l, t, seed=1, dent=None) -> tuple:
    """A stuffed pillow lying flat, as two grids (its top and its underside): full in the middle, pulled in along the
    sides, creased towards the seams. dent is (across, along, deep) for where a head has been."""
    n, m = 61, 43
    a = np.sin(np.linspace(-1, 1, n) * math.pi / 2), np.sin(np.linspace(-1, 1, m) * math.pi / 2)
    U, V = np.meshgrid(*a, indexing="ij")
    x = U * w / 2 * (1 - 0.055 * np.cos(V * math.pi / 2) ** 1.5)
    y = V * l / 2 * (1 - 0.075 * np.cos(U * math.pi / 2) ** 1.5)
    full = (np.clip(1 - np.abs(U) ** 2.6, 0, 1) * np.clip(1 - np.abs(V) ** 2.6, 0, 1)) ** 0.56
    rng = np.random.default_rng(seed)

    def creases(k):
        z = np.zeros_like(U)
        for along, away in ((V * l, 1 - np.abs(U)), (U * w, 1 - np.abs(V))):
            for f in (38, 61, 87):
                z += np.sin(along * f * 2 * math.pi / 4 + rng.random() * 6.28 + 3 * bumps(U.shape, seed + int(f) + k, 40) * 0.4) * np.exp(-away * 5.5) * np.clip(away * 14, 0, 1)
        return z * 0.0034 + 0.0045 * bumps(U.shape, seed + k, 22) * full
    top = t * full + creases(0)
    if dent:
        dx, dy, deep = dent
        r2 = ((x - dx) / 0.150) ** 2 + ((y - dy) / 0.120) ** 2
        th = np.arctan2(y - dy, x - dx)
        top -= deep * np.exp(-r2) * np.minimum(1, full * 1.4)
        top += 0.0075 * np.exp(-((np.sqrt(r2) - 1.35) / 0.42) ** 2) * (1 + 0.8 * np.sin(th * 7 + 1) + 0.5 * np.sin(th * 13)) * full
    low = -0.22 * t * full
    return np.stack([x, y, top], -1), np.stack([x, y, low], -1)


def noise(x, y, seed):
    """Smooth random unevenness between -1 and 1 at any points, the same every time."""
    g = np.random.default_rng(seed).random((64, 64)) * 2 - 1
    i, j = np.floor(x).astype(int), np.floor(y).astype(int)
    f, h = x - i, y - j
    f, h = f * f * f * (f * (f * 6 - 15) + 10), h * h * h * (h * (h * 6 - 15) + 10)
    at = lambda a, b: g[a % 64, b % 64]
    return (at(i, j) * (1 - f) + at(i + 1, j) * f) * (1 - h) + (at(i, j + 1) * (1 - f) + at(i + 1, j + 1) * f) * h


def puffy(n, crease=0.05):
    """Rounded hills with a crease wherever n crosses nothing: how something stuffed folds."""
    return (np.sqrt(n * n + crease ** 2) - crease) * 1.6


def duvet(x0, x1, z0, z1, top, D):
    """The duvet's top as a grid: across the bed from the wall and over the open side, by along the bed from its top hem.
    Its folds run across the bed and on down the side, so the same pattern makes both."""
    nu, nv, k = *D["grid"], D["seed"]
    u, v = np.meshgrid(np.linspace(0, 1, nu), np.linspace(0, 1, nv), indexing="ij")
    flat, r = x1 - x0 - D["round"], D["round"]
    long = z1 - z0 - D["from"]
    hem = D["hang"] * (1 + 0.16 * noise(v * 3.1, v * 0 + 0.5, k + 1) + 0.05 * noise(v * 11, v * 0 + 0.5, k + 2))
    s = u * (flat + r * math.pi / 2 + hem)
    pushed = 0.075 * noise(s * 1.9 + 0.3, 0 * s + 0.4, k + 3) + 0.022 * noise(s * 6.5, 0 * s + 0.7, k + 4) - 0.10 * np.clip(s / flat, 0, 1.3) ** 2
    t = pushed * (1 - v) + v * long

    a, b = noise(s * 1.7 + 3, t * 1.9, k + 5), noise(s * 2.1 + 9, t * 1.8 + 4, k + 6)
    S, T = s + 0.20 * a, t + 0.19 * b + 0.28 * s * D["slant"] + 0.030 * noise(s * 5, t * 5, k + 7)
    big = puffy(noise(S * D["across"], T * D["along"], k + 8), D["crease"])
    mid = puffy(noise(S * D["across"] * 2.6, T * D["along"] * 2.3, k + 9), D["crease"])
    fine = noise(S * 9, T * 36, k + 10) * np.clip(noise(s * 3, t * 3, k + 11) * 2 + 0.3, 0, 1)
    down = np.clip((s - flat) / (r * math.pi / 2 + D["hang"]), 0, 1)
    lift = D["puff"] + D["folds"] * big * (1 - 0.35 * down) + 0.017 * mid * (0.35 + big) + 0.0018 * fine + 0.02 * noise(s * 2.3, t * 2.1, k + 12)
    near = np.minimum(t - pushed, 9) if D["from"] > 0 else 9     # a stitched line just inside the hem
    lift -= 0.004 * np.exp(-(((near - 0.034) / 0.006) ** 2))
    lift = np.maximum(lift, 0.02)

    arc = np.clip((s - flat) / r, 0, math.pi / 2)
    fall_ = np.maximum(s - flat - r * math.pi / 2, 0)
    X = x0 + np.minimum(s, flat) + r * np.sin(arc)
    Y = top - r + r * np.cos(arc) - fall_
    X, Y = X + np.sin(arc) * lift + 0.25 * fall_ * 0.3, Y + np.cos(arc) * lift
    return np.stack([X, -(z0 + D["from"] + t), Y], -1)


def settle(room, out: Path) -> dict:
    """Where the covers lie."""
    b = room["items"]["bed"]
    (px, _, pz), (w, top, d) = b["pos"], b["size"]
    x0, z0, z1 = px - w / 2, pz - d / 2, pz + d / 2
    bed = [px, pz, w, top, d, b.get("foot_top", 0.8)]
    got = {}

    def ground():
        sc = scene.fresh()
        sc.gravity = (0, 0, -9.81)
        solid("mattress", rbox(w - 0.045, d - 0.07, top - 0.34, 0.05, 4, cuts=(4, 6, 1)).at(px, -pz, 0.34), 0.012)
        solid("rails", rbox(w - 0.03, d - 0.05, 0.05, 0.01).at(px, -pz, 0.29), 0.012)
        solid("floor", rbox(6, 6, 0.1, 0.01).at(px, -pz, -0.1))
        solid("wall", rbox(0.1, 4, 1.6, 0.01).at(-0.052, -pz, 0), 0.012)
        solid("foot", rbox(w - 0.01, 0.034, b.get("foot_top", 0.8), 0.014, 3).at(px, -z1 + 0.012, 0), 0.012)

    def grid(nu, nv):
        return np.meshgrid(np.linspace(0, 1, nu), np.linspace(0, 1, nv), indexing="ij")

    D = {"grid": [150, 150], "from": 0.60, "hang": 0.24, "round": 0.075, "puff": 0.045, "folds": 0.075, "slant": 0.5, "across": 2.2, "along": 5.4,
         "crease": 0.23, "seed": 6, **b.get("duvet_fall", {})}
    got["duvet"] = duvet(x0 + 0.02, px + w / 2, z0, z1 - 0.05, top, D)

    # The throw is thicker and gathered into soft pleats across the end of the bed.
    T = {"grid": [58, 40], "size": [1.86, 1.02], "room": 0.62, "from": 0.10, "pleats": 4.5, "bend": 9.0, "stretch": 14.0, "mass": 0.55, "frames": 70, "seed": 5, **b.get("throw_fall", {})}

    def throw():
        ground()
        solid("duvet", sheet(got["duvet"][::2, ::-2]), 0.010)
        u, v = grid(*T["grid"])
        wide, long = T["size"]
        X = x0 + T["from"] + u * wide * 0.96
        Z = z1 - 0.04 - T["room"] + v * T["room"] + 0.025 * bumps(u.shape, T["seed"], 40)
        Y = top + 0.27 + 0.045 * np.sin(v * 2 * math.pi * T["pleats"] + 1.1 * bumps(u.shape, T["seed"] + 1, 30)) + 0.02 * bumps(u.shape, T["seed"] + 7, 15)
        return fall(np.stack([X, -Z, Y], -1), T["frames"], rest=np.stack([u * wide, -v * long, 0 * u], -1), mass=T["mass"], stretch=T["stretch"], bend=T["bend"], gap=0.012, air=2.5)
    got["throw"] = kept(out, "throw", [bed, D, T, 4], throw)

    def lay(g, ang, lean, cx, cz, y):
        t, a = math.radians(lean), math.radians(ang)
        rx = np.array([[1, 0, 0], [0, math.cos(t), -math.sin(t)], [0, math.sin(t), math.cos(t)]])
        rz = np.array([[math.cos(a), -math.sin(a), 0], [math.sin(a), math.cos(a), 0], [0, 0, 1]])
        return g @ rx.T @ rz.T + [cx, -cz, y]
    pw, pl = b.get("pillow_size", [0.72, 0.46])
    for name, g in zip(("pillow_low", "pillow_low_under"), pillow(pw, pl, 0.115, 3)):
        got[name] = lay(g, 1.5, 5, px + 0.02, z0 + 0.285, top + 0.025)
    for name, g in zip(("pillow", "pillow_under"), pillow(pw * 0.98, pl * 0.98, 0.150, 8, dent=(0.045, -0.02, 0.070))):
        got[name] = lay(g, -5, 15, px + 0.045, z0 + 0.275, top + 0.155)
    return got


def covers(room, out) -> dict:
    """The covers as pieces of the bed."""
    if "bed" not in room["items"]:
        return {}
    s, got = room["items"]["bed"], settle(room, Path(out))
    P = Piece()
    P.put(sheet(got["duvet"][:, ::-1], 0.05, below=True), Fin(s.get("duvet", "#9a9993"), 0.05, kind="cloth", amount=0.4), 1.5)
    P.put(sheet(finer(calm(got["throw"], 1), 2)[:, ::-1], 0.024), Fin(s.get("throw", "#b9976d"), 0.06, kind="fleece", amount=0.8), 1.5)
    for name, col, stripe in (("pillow_low", s.get("pillow_low", "#ded9cf"), s.get("stripe")), ("pillow", s.get("pillow", "#e8e4da"), None)):
        for part, back in ((name, False), (name + "_under", True)):
            G = finer(got[part], 4, 1) if stripe else got[part] if back else finer(got[part])
            g = sheet(G[:, ::-1] if back else G)
            c = None
            if stripe:
                from furniture import lin
                u = np.repeat(np.linspace(0, 1, G.shape[0])[:, None], G.shape[1], 1).reshape(-1)
                on = (0.5 + 0.5 * np.sin(u * 2 * math.pi * 15) > 0.62) | (np.abs(np.sin(u * math.pi * 15 + 0.9)) > 0.985)
                c = np.where(on[:, None], lin(stripe), lin(col))
            P.put(g, Fin(col, 0.14, kind="cloth", amount=0.35), 1.4, c)
    return {"covers": P}

