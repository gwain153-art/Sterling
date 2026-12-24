"""The furniture. Each function makes one piece standing at the origin, facing -y, from its measured width, depth and
height, and the style his room file gives it. The defaults are plain ones: colours and extras come from the room file."""
from __future__ import annotations

import math
import random

import numpy as np

from shapes import Geo, ball, border, dome, extrude, fillet, join, lathe, pad, prism, rbox, sheet, tube

KINDS = ("plain", "cloth", "fleece", "carpet", "wood", "plaster", "mesh", "leather")


def lin(h: str) -> tuple:
    """A #rrggbb colour as light (linear)."""
    v = [int(h[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    return tuple(x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4 for x in v)


class Fin:
    """A finish: colour, how shiny, whether it's metal, and which surface pattern it has and how strongly."""

    def __init__(self, colour, gloss=0.25, metal=0.0, kind="plain", amount=0.5):
        self.c, self.s = lin(colour), (gloss, metal, KINDS.index(kind) / 8, amount)


class Piece:
    def __init__(self):
        self.parts = []

    def put(self, geo: Geo, fin: Fin, dens: float = 1.0, colours=None):
        """Add a shape. dens is how finely its light is stored; colours gives every point its own colour."""
        self.parts.append((geo, fin, dens, colours))
        return self

    def move(self, fn):
        for g, *_ in self.parts:
            fn(g)
        return self

    def add(self, other: "Piece"):
        self.parts += other.parts
        return self


BRONZE = Fin("#6b5236", 0.62, 0.85)
STEEL = Fin("#b9bbbd", 0.7, 0.9)
BLACK = Fin("#141516", 0.45)
GLASSY = Fin("#060708", 0.96)
RUBBER = Fin("#1b1c1d", 0.15)


def sway(p, seed=0, size=0.3, amp=0.01):
    """Smooth, random-looking unevenness at each point, for cloth and hand-made things."""
    rng = np.random.default_rng(seed)
    out = np.zeros(len(p))
    for k in range(7):
        d = rng.normal(size=3)
        d /= np.linalg.norm(d)
        f = 2 * math.pi / (size * (0.45 + 1.1 * rng.random()))
        out += np.sin(p @ d * f + rng.random() * 6.28) * (0.5 + rng.random())
    return out * amp / 3.2


# ---------- bedroom ----------
def bed(w, d, h, s) -> Piece:
    """A metal bed: tube frame with thin upright bars at both ends, a mattress and its sheet. The head is at +y. The
    covers are made in cloth.py. h is the top of the mattress."""
    P = Piece()
    metal = Fin(s.get("frame", "#8d8c88"), 0.5, 0.35)
    top, low = s.get("head_top", 1.25), s.get("foot_top", 0.8)
    x = w / 2 - 0.012

    def end(y, top, mid, bot, bars):
        P.put(tube(fillet([(-x, y, 0.01), (-x, y, top), (x, y, top), (x, y, 0.01)], 0.10, 9), 0.0165, 14), metal)
        for z in (mid, bot):
            P.put(tube([(-x, y, z), (x, y, z)], 0.0105, 10, caps=False), metal)
        for i in range(bars):
            bx = -x + 2 * x * (i + 1) / (bars + 1)
            P.put(tube([(bx, y, bot), (bx, y, mid)], 0.0058, 8, caps=False), metal)
            P.put(ball(0.0125, 10, 6).at(bx, y, mid), metal)
        for sx in (-x, x):
            P.put(ball(0.0225, 14, 8).bend(lambda p: p * [1, 1, 0.8]).at(sx, y, mid), metal)
            P.put(lathe([(0, 0), (0.021, 0), (0.021, 0.03), (0.0165, 0.036)], 14, 0.003).at(sx, y, 0), RUBBER)
    end(d / 2 - 0.012, top, top - 0.17, 0.42, s.get("bars", 8))
    end(-d / 2 + 0.012, low, low - 0.13, 0.32, s.get("bars", 8))
    for sx in (-1, 1):
        P.put(rbox(0.024, d - 0.05, 0.05, 0.004).at(sx * (w / 2 - 0.03), 0, 0.29), metal)
    mat = rbox(w - 0.045, d - 0.07, h - 0.34, 0.05, 5, skip="-z", cuts=(26, 34, 2)).at(0, 0, 0.34)

    def soft(p):
        up = np.clip((p[:, 2] - 0.4) / 0.2, 0, 1)
        q = p.copy()
        q[:, 2] += up * (sway(p, 3, 0.55, 0.007) + sway(p * [1, 0.35, 1], 5, 0.16, 0.0028))
        side = np.abs(p[:, 0]) > w / 2 - 0.035
        q[:, 0] += np.sign(p[:, 0]) * side * sway(p * [0, 1, 0.3], 9, 0.13, 0.005)
        return q
    P.put(mat.bend(soft), Fin(s.get("sheet", "#8a8983"), 0.12, kind="cloth", amount=0.35), 1.3)
    return P


def bead_run(P, fin, pts, sizes, y):
    for (x, z), r in zip(pts, sizes):
        P.put(dome(r, r * 1.15, r * 0.8, 8, 2).at(x, y, z), fin, 0.6)


def carving(P, fin, cx, cz, half, y):
    """A carved oval with garlands hung either side, as on old French furniture."""
    e = np.linspace(0, 2 * math.pi, 40, endpoint=False)
    P.put(tube(np.c_[cx + 0.046 * np.cos(e), np.full(40, y - 0.001), cz + 0.074 * np.sin(e)], 0.0048, 8, closed=True), fin, 0.8)
    P.put(dome(0.036, 0.062, 0.006, 24, 4).at(cx, y, cz), fin, 0.8)
    b = np.linspace(0, 2 * math.pi, 26, endpoint=False)
    bead_run(P, fin, [(cx + 0.059 * math.cos(a), cz + 0.088 * math.sin(a)) for a in b], [0.0052] * 26, y)
    P.put(dome(0.011, 0.011, 0.012, 12, 3).at(cx, y - 0.004, cz), fin, 0.8)
    for a in np.linspace(0, 2 * math.pi, 8, endpoint=False):
        P.put(dome(0.007, 0.009, 0.006, 8, 2).turn("y", -math.degrees(a)).at(cx + 0.018 * math.cos(a), y - 0.004, cz + 0.021 * math.sin(a)), fin, 0.6)
    bead_run(P, fin, [(cx, cz - 0.104 - 0.017 * i) for i in range(8)], [0.0105 - 0.001 * i for i in range(8)], y)
    for sg in (-1, 1):                                                       # the bow, and a garland each side
        P.put(dome(0.02, 0.0095, 0.009, 12, 3).turn("y", sg * 22).at(cx + sg * 0.021, y, cz + 0.112), fin, 0.7)
        t = np.linspace(0, 1, 17)
        gx, gz = cx + sg * (0.03 + t * (half - 0.03)), cz + 0.115 + 0.03 * t - 0.052 * (1 - (2 * t - 1) ** 2)
        bead_run(P, fin, list(zip(gx, gz)), 0.0052 + 0.005 * np.sin(math.pi * t), y)
        bead_run(P, fin, [(cx + sg * half, cz + 0.14 - 0.015 * i) for i in range(7)], [0.0092 - 0.0009 * i for i in range(7)], y)
    P.put(dome(0.0085, 0.0105, 0.011, 10, 3).at(cx, y, cz + 0.112), fin, 0.7)
    bead_run(P, fin, [(cx, cz + 0.13 + 0.015 * i) for i in range(4)], [0.009, 0.0078, 0.0065, 0.005], y)


def panel_line(P, fin, w, h, y, r, bite, cx=0.0, cz=0.0):
    """A raised line round a door, its corners bitten in."""
    pts = []
    for sx, sz, a0 in ((1, -1, 90), (1, 1, 180), (-1, 1, 270), (-1, -1, 0)):
        for a in np.linspace(a0, a0 + 90, 6)[:: -1]:
            t = math.radians(a)
            pts.append((cx + sx * w / 2 + bite * math.cos(t), y, cz + sz * h / 2 + bite * math.sin(t)))
    P.put(tube(pts, r, 8, closed=True), fin, 0.8)


def wardrobe(w, d, h, s) -> Piece:
    """Two tall doors, a cornice, short feet. ornate adds the carving; trunk stands an old travelling trunk on top."""
    P = Piece()
    paint = Fin(s.get("colour", "#e4ddcc"), 0.4, kind="wood", amount=0.12)
    if s.get("trunk"):
        th = s.get("trunk_height", 0.33)
        t = trunk(w * 0.92, d * 0.86, th - 0.012, {"colour": s["trunk"]})
        h -= th
        P.add(t.move(lambda g: g.at(0, 0.015, h)))
    bw, bd = w - 0.05, d - 0.04
    P.put(rbox(bw, bd, h - 0.15, 0.006, skip="-z").at(0, 0.01, 0.10), paint)
    rect = [(-bw / 2, -bd / 2 + 0.01), (bw / 2, -bd / 2 + 0.01), (bw / 2, bd / 2 + 0.01), (-bw / 2, bd / 2 + 0.01)]
    P.put(border(rect, [(0, 0), (0.007, 0), (0.010, 0.010), (0.018, 0.022), (0.024, 0.03), (0.025, 0.046), (0, 0.046)], 0.004, 3).at(z=h - 0.058), paint)
    P.put(rbox(bw + 0.056, bd + 0.056, 0.013, 0.005, 3).at(0, 0.01, h - 0.013), paint)
    P.put(border(rect, [(0, 0), (0.016, 0), (0.016, 0.022), (0.009, 0.034), (0.003, 0.046), (0, 0.046)], 0.003, 3).at(z=0.095), paint)
    dw, dh, y = bw / 2 - 0.012, h - 0.15 - 0.045 - 0.03, -bd / 2 + 0.01 - 0.011
    z0 = 0.146
    for sg in (-1, 1):
        cx = sg * (dw / 2 + 0.0018)
        P.put(rbox(dw, 0.022, dh, 0.0045, 3, skip="+y").at(cx, y, z0), paint)
        f = y - 0.011
        if s.get("ornate"):
            panel_line(P, paint, dw - 0.105, dh - 0.12, f, 0.0062, 0.036, cx, z0 + dh / 2)
            panel_line(P, paint, dw - 0.145, dh - 0.16, f, 0.0028, 0.03, cx, z0 + dh / 2)
            carving(P, paint, cx, z0 + dh * 0.77, dw * 0.33, f)
        else:
            for r_, m_ in ((0.006, 0.12), (0.0028, 0.16)):
                panel_line(P, paint, dw - m_, dh - m_, f, r_, 0.001, cx, z0 + dh / 2)
        hx, hz = sg * 0.036, z0 + dh * 0.56
        path = [(hx, f, hz - 0.055), (hx, f - 0.02, hz - 0.05), (hx + sg * 0.004, f - 0.034, hz - 0.02), (hx + sg * 0.006, f - 0.034, hz + 0.02),
                (hx, f - 0.02, hz + 0.05), (hx, f, hz + 0.055)]
        path = fillet(path, 0.02, 5)
        rr = 0.0036 + 0.0026 * np.sin(np.linspace(0, math.pi, len(path)))
        P.put(tube(path, rr, 10), BRONZE)
        for sz in (-1, 1):
            P.put(dome(0.011, 0.016, 0.006, 12, 3).at(hx, f, hz + sz * 0.058), BRONZE)
    P.put(dome(0.007, 0.013, 0.004, 10, 2).at(0.036, y - 0.011, z0 + dh * 0.56 - 0.115), BRONZE)
    side = bd - 0.12                                                          # a shallow frame down each side
    for sg in (-1, 1):
        q = Piece()
        panel_line(q, paint, side, h - 0.36, 0, 0.0045, 0.001, 0, 0)
        P.add(q.move(lambda g, sg=sg: g.turn("z", 90 * sg).at(sg * bw / 2, 0.01, 0.10 + (h - 0.15) / 2)))
    xs = np.linspace(-1, 1, 49)
    low = 0.052 + 0.022 * np.cos(xs * math.pi * 3) * (1 - 0.35 * np.abs(xs)) - 0.02 * np.exp(-(xs / 0.10) ** 2) - 0.03 * np.clip(np.abs(xs) - 0.86, 0, 1) / 0.14
    for poly, turn, at in (([(x * (bw / 2 + 0.008), z) for x, z in zip(xs, low)], 0, (0, -bd / 2 + 0.012, 0)),
                           ([(x * (bd / 2 - 0.0), z) for x, z in zip(xs, low)], 90, (bw / 2 - 0.004, 0.01, 0)),
                           ([(x * (bd / 2 - 0.0), z) for x, z in zip(xs, low)], -90, (-bw / 2 + 0.004, 0.01, 0))):
        out = poly + [(poly[-1][0], 0.10), (poly[0][0], 0.10)]
        P.put(prism(out, 0.018, 0.003, skip="-z").turn("x", 90).turn("z", turn).at(*at), paint)
    for sx in (-1, 1):
        for sy in (-1, 1):
            P.put(lathe([(0.0, 0), (0.017, 0), (0.024, 0.016), (0.018, 0.034), (0.026, 0.062), (0.028, 0.1)], 14, 0.008).at(sx * (bw / 2 - 0.022), 0.01 + sy * (bd / 2 - 0.022), 0), paint)
    if s.get("ornate"):                                                       # a little shell in the middle of the apron
        for a in range(-60, 61, 20):
            t = math.radians(a)
            P.put(dome(0.006, 0.015, 0.007, 8, 2).turn("y", a).at(0.016 * math.sin(t), -bd / 2 - 0.007, 0.066 + 0.016 * math.cos(t)), paint, 0.7)
    return P


def trunk(w, d, h, s) -> Piece:
    P = Piece()
    skin, wood, tin = Fin(s.get("colour", "#b9b6a8"), 0.35, kind="leather", amount=0.3), Fin(s.get("colour", "#b9b6a8"), 0.42, kind="wood", amount=0.2), Fin("#8f8d80", 0.55, 0.7)
    base = h * 0.6
    P.put(rbox(w, d, base, 0.012, 3).at(z=0), skin)
    P.put(rbox(w, d, h - base - 0.006, 0.016, 3).at(z=base + 0.006), skin)
    P.put(rbox(w + 0.004, d + 0.004, 0.012, 0.003).at(z=base - 0.004), tin)
    for i in range(5):
        x = -w / 2 + w * (0.06 + 0.22 * i)
        P.put(rbox(0.03, d + 0.018, base - 0.012, 0.006, 3).at(x, 0, 0.0), wood)
        P.put(rbox(0.03, d + 0.018, h - base - 0.002, 0.008, 3).at(x, 0, base + 0.01), wood)
    y = -d / 2 - 0.003
    for x in (-w * 0.33, w * 0.33):
        P.put(rbox(0.036, 0.008, 0.05, 0.003).at(x, y, base - 0.052), tin)
        P.put(rbox(0.022, 0.012, 0.06, 0.004).at(x, y - 0.003, base - 0.03), tin)
        P.put(rbox(0.036, 0.008, 0.022, 0.003).at(x, y, base + 0.022), tin)
    P.put(rbox(0.05, 0.008, 0.045, 0.003).at(0, y, base - 0.045), tin)
    P.put(dome(0.008, 0.008, 0.007, 12, 3).at(0, y - 0.004, base - 0.022), tin)
    for sx in (-1, 1):
        x = sx * w / 2
        hoop = fillet([(x, -0.07, h * 0.42), (x + sx * 0.028, -0.055, h * 0.40), (x + sx * 0.028, 0.055, h * 0.40), (x, 0.07, h * 0.42)], 0.02, 4)
        P.put(tube(hoop, 0.008, 8), Fin("#6f5a43", 0.3, kind="leather"))
        for sy in (-1, 1):
            for z in (0.0, h - 0.045):
                P.put(rbox(0.045, 0.045, 0.045, 0.014, 3).at(sx * (w / 2 - 0.0205), sy * (d / 2 - 0.0205), z + (0.002 if z else -0.001)), tin)
    return P


def chest(w, d, h, s) -> Piece:
    """A chest of drawers on short feet."""
    P = Piece()
    paint, knob = Fin(s.get("colour", "#ece9e2"), 0.42), Fin(s.get("knobs", "#2b2928"), 0.6, 0.4)
    bw, bd = w - 0.05, d - 0.045
    P.put(rbox(bw, bd, h - 0.125, 0.006, skip="-z+z").at(0, 0.008, 0.095), paint)
    rect = [(-bw / 2, -bd / 2 + 0.008), (bw / 2, -bd / 2 + 0.008), (bw / 2, bd / 2 + 0.008), (-bw / 2, bd / 2 + 0.008)]
    P.put(border(rect, [(0, 0), (0.004, 0), (0.007, 0.01), (0.014, 0.02), (0, 0.02)], 0.003, 3).at(z=h - 0.044), paint)
    P.put(rbox(w, d, 0.026, 0.011, 4).at(0, 0, h - 0.026), paint)
    P.put(border(rect, [(0, 0), (0.011, 0), (0.011, 0.016), (0.004, 0.03), (0, 0.03)], 0.003, 3).at(z=0.09), paint)
    n = s.get("drawers", 3)
    room, z = h - 0.125 - 0.045 - 0.03, 0.128
    share = np.linspace(1.12, 0.82, n)
    share = share / share.sum() * (room - 0.008 * (n - 1))
    for hh in share:
        P.put(rbox(bw - 0.05, 0.02, hh, 0.0065, 3, skip="+y").at(0, -bd / 2, z), paint)
        for x in (-bw * 0.27, bw * 0.27):
            P.put(lathe([(0.0055, 0), (0.0055, 0.012), (0.0145, 0.018), (0.0165, 0.026), (0.012, 0.032), (0, 0.033)], 18, 0.003).turn("x", 90).at(x, -bd / 2 - 0.009, z + hh / 2), knob)
        z += hh + 0.008
    xs = np.linspace(-1, 1, 33)
    low = 0.062 - 0.012 * np.cos(xs * math.pi * 2) - 0.045 * np.clip(np.abs(xs) - 0.82, 0, 1) / 0.18
    for half, turn, at in ((bw / 2 + 0.004, 0, (0, -bd / 2 + 0.012, 0)), (bd / 2, 90, (bw / 2 - 0.006, 0.008, 0)), (bd / 2, -90, (-bw / 2 + 0.006, 0.008, 0)), (bw / 2, 180, (0, bd / 2, 0))):
        poly = [(x * half, zz) for x, zz in zip(xs, low)]
        P.put(prism(poly + [(half, 0.096), (-half, 0.096)], 0.016, 0.003, skip="-z").turn("x", 90).turn("z", turn).at(*at), paint)
    for sx in (-1, 1):
        for sy in (-1, 1):
            P.put(rbox(0.036, 0.036, 0.08, 0.007).bend(lambda p: p * np.c_[0.72 + 3.5 * p[:, 2:], 0.72 + 3.5 * p[:, 2:], np.ones(len(p))]).at(sx * (bw / 2 - 0.02), 0.008 + sy * (bd / 2 - 0.02), 0), paint)
    return P


def bookshelf(w, d, h, s) -> Piece:
    """Open shelves, full of books."""
    P = Piece()
    wood = Fin(s.get("colour", "#a9713f"), 0.33, kind="wood", amount=0.55)
    t = 0.019
    for sx in (-1, 1):                                                        # the sides, their top front corner curved
        poly = [(-d / 2, 0), (d / 2, 0), (d / 2, h), (-d / 2, h)]
        g = prism(poly, t, 0.004, cr=[0.002, 0.002, 0.004, 0.07]).turn("x", 90).turn("z", 90)
        P.put(g.at(sx * (w / 2 - t / 2) - t / 2, 0, 0), wood)
    n = s.get("shelves", 3)
    inner = w - 2 * t
    zs = [0.055 + i * (h - 0.055 - 0.04) / n for i in range(n)] + [h - 0.04]
    for i, z in enumerate(zs):
        P.put(rbox(inner, d - 0.012, 0.018, 0.0035).at(0, 0.004, z), wood)
    P.put(rbox(inner, 0.008, h - 0.03, 0.001).at(0, d / 2 - 0.008, 0.01), Fin(s.get("colour", "#a9713f"), 0.2, kind="wood", amount=0.4))
    P.put(rbox(inner, 0.014, 0.052, 0.002).at(0, -d / 2 + 0.028, 0.002), wood)
    P.put(rbox(inner, 0.014, 0.045, 0.004).at(0, d / 2 - 0.014, h - 0.03), wood)
    rng = random.Random(s.get("seed", 7))
    cols = s.get("books") or ["#2f5d73", "#7d3b32", "#c9b48a", "#39424e", "#8a8d86", "#a8643a", "#51694f", "#d8d2c2", "#23272c", "#6c4660"]

    def book(x, y, z, bw, bh, bd, lean=0.0, flat=False):
        c = rng.choice(cols)
        g = [rbox(bw, bd, bh, min(0.0035, bw * 0.3), 2, skip="+y")]
        m = [Fin(c, 0.3 if rng.random() < 0.6 else 0.55)]
        page = rbox(bw * 0.86, bd - 0.004, 0.003, 0.0005, 1, skip="-z+y").at(0, 0.0, bh - 0.0022)
        g.append(page); m.append(Fin("#d9d0bb", 0.05))
        light = sum(lin(c)) / 3 > 0.2
        band = Fin("#3a3530" if light else "#cdb887", 0.4)
        if bw > 0.014 and rng.random() < 0.8:                                # a plain band or two on the spine, no words
            for zz in ([0.84, 0.78] if rng.random() < 0.5 else [0.7]):
                g.append(rbox(bw * 0.8, 0.0008, bh * (0.012 if zz != 0.7 else 0.13), 0.0002, 1, skip="+y").at(0, -bd / 2 - 0.0002, bh * zz)); m.append(band)
        for q, mm in zip(g, m):
            if flat:
                q.turn("y", 90).at(-bh / 2, 0, bw / 2)
                q.at(x, y, z)
            else:
                if lean:
                    q.at(-bw / 2, 0, 0).turn("y", lean).at(bw / 2, 0, 0)
                q.at(x + bw / 2, y, z)
            P.put(q, mm, 0.8)
    for i in range(n):
        z, space = zs[i] + 0.018, zs[i + 1] - zs[i] - 0.018
        x, end = -inner / 2 + 0.004, inner / 2 - 0.004
        pile = rng.random() < 0.55
        if pile:                                                              # a few lying flat at the end
            end -= 0.225
            zz = z
            for _ in range(rng.randint(3, 5)):
                bt = rng.uniform(0.016, 0.032)
                if zz + bt > z + space - 0.03:
                    break
                bh = rng.uniform(0.19, 0.215)
                book(end + 0.11 + rng.uniform(-0.004, 0.004), -d / 2 + 0.082 + rng.uniform(0, 0.008), zz, bt, bh, 0.135, flat=True)
                zz += bt + 0.0006
        while True:
            bt = rng.choice([0.013, 0.018, 0.022, 0.027, 0.034, 0.042]) * rng.uniform(0.9, 1.1)
            bh = min(rng.uniform(0.165, 0.225), space - 0.012)
            if x + bt > end - 0.012:
                break
            bd = rng.uniform(0.112, 0.14)
            last = x + bt + 0.05 > end - 0.012
            book(x, -d / 2 + 0.012 + bd / 2 + rng.uniform(0, 0.008), z, bt, bh, bd, lean=-9 if last and bt < 0.03 else 0.0)
            x += bt + rng.uniform(0.0004, 0.0016)
    for x, hh, r in s.get("candles", []):
        P.put(lathe([(0, 0), (r, 0), (r * 1.01, hh * 0.5), (r, hh), (r * 0.82, hh - 0.004), (r * 0.6, hh - 0.012), (0, hh - 0.014)], 24, 0.006).at(x, 0, h - 0.022), Fin("#e6d9b8", 0.3))
        P.put(tube([(x, 0, h - 0.022 + hh - 0.014), (x + 0.002, 0, h - 0.022 + hh + 0.004)], 0.0011, 6), BLACK)
    return P


# ---------- desk ----------
def desk(poly, top, thick, s) -> Piece:
    """A desk from its outline as seen from above (anticlockwise), with square legs and a panel at one end."""
    P = Piece()
    board = Fin(s.get("colour", "#2a2a2b"), 0.42, kind="wood", amount=0.25)
    leg = Fin(s.get("legs", "#1d1e1f"), 0.45, 0.4)
    poly = np.asarray(poly, float)
    P.put(prism(poly, thick, 0.004, cr=0.012, n=3).at(z=top - thick), board, 1.2)
    ins = []
    m = len(poly)
    for i in range(m):
        a, c, b = poly[i - 1], poly[i], poly[(i + 1) % m]
        e0, e1 = (a - c) / np.linalg.norm(a - c), (b - c) / np.linalg.norm(b - c)
        v = e0 + e1
        ins.append(c + v / max(abs(e0[0] * e1[1] - e0[1] * e1[0]), 0.35) * 0.034)
    panel = s.get("panel")                                                    # which edge has a panel down to the floor
    z = top - thick
    for i, c in enumerate(ins):
        if panel is not None and i in (panel, (panel + 1) % m):
            continue
        P.put(rbox(0.032, 0.032, z - 0.008, 0.004).at(c[0], c[1], 0.008), leg)
        P.put(lathe([(0, 0), (0.014, 0), (0.014, 0.009)], 12, 0.002).at(c[0], c[1], 0), RUBBER)
    for i in range(m):
        a, b = ins[i], ins[(i + 1) % m]
        v = b - a
        L, ang = np.linalg.norm(v), math.degrees(math.atan2(v[1], v[0]))
        c = (a + b) / 2
        if i == panel:
            P.put(rbox(L + 0.03, 0.018, z, 0.004).turn("z", ang).at(c[0], c[1], 0), board)
        else:
            P.put(rbox(L, 0.022, 0.03, 0.003).turn("z", ang).at(c[0], c[1], z - 0.03), leg)
    return P


def keyboard(w, d, h, s) -> Piece:
    P = Piece()
    P.put(rbox(w, d, h * 0.55, 0.004, 3), Fin("#1a1b1d", 0.3))
    u = (w - 0.016) / 22.5
    rows = [[1, -1, 1, 1, 1, 1, -.5, 1, 1, 1, 1, -.5, 1, 1, 1, 1, -.25, 1, 1, 1, -.25, 1, 1, 1, 1],
            [1] * 13 + [2, -.25, 1, 1, 1, -.25, 1, 1, 1, 1], [1.5] + [1] * 12 + [1.5, -.25, 1, 1, 1, -.25, 1, 1, 1, 1],
            [1.75] + [1] * 11 + [2.25, -3.5, 1, 1, 1, 1], [2.25] + [1] * 10 + [2.75, -1.25, 1, -1.25, 1, 1, 1, 1],
            [1.25, 1.25, 1.25, 6.25, 1.25, 1.25, 1.25, 1.25, -.25, 1, 1, 1, -.25, 2, 1, 1]]
    pitch = (d - 0.018) / 6.25
    cap = Fin("#26282a", 0.28)
    for i, row in enumerate(rows):
        x, y = -w / 2 + 0.008, d / 2 - 0.009 - pitch * (i + 0.5 + (0.25 if i else 0))
        for k in row:
            if k > 0:
                P.put(rbox(k * u - 0.0026, pitch - 0.0026, h * 0.5, 0.0022, 1, skip="-z").at(x + k * u / 2, y, h * 0.52), cap, 0.35)
            x += abs(k) * u
    return P


def mouse(w, d, h, s) -> Piece:
    P = Piece()
    g = pad(w, d, h * 1.5, e=2.6, q=2.4).bend(lambda p: np.c_[p[:, 0], p[:, 1], np.maximum(p[:, 2], -h * 0.2) * (1 - 0.9 * (p[:, 1] / d) * -0.55) + h * 0.2])
    P.put(g, Fin("#1c1d1f", 0.35), 0.7)
    P.put(rbox(0.007, 0.02, 0.008, 0.003).at(0, -d * 0.24, h * 0.74), Fin("#4a4d50", 0.4), 0.5)
    return P


def chair(w, d, h, s) -> Piece:
    """An office chair: five legs on castors, a gas stem, padded seat, back and arms. h is the height of its back."""
    P = Piece()
    shell, pads = Fin(s.get("shell", "#1b1a1a"), 0.4, kind="leather", amount=0.35), Fin(s.get("colour", "#34465c"), 0.16, kind="cloth", amount=0.5)
    frame = Fin("#161718", 0.38)
    for i in range(5):
        a = math.radians(90 + 72 * i)
        c, sn = math.cos(a), math.sin(a)
        path = [(c * r, sn * r, z) for r, z in ((0.0, 0.098), (0.07, 0.096), (0.17, 0.084), (0.275, 0.066))]
        P.put(tube(path, [0.026, 0.024, 0.018, 0.0135], 12, flat=0.72), frame)
        P.put(tube([(c * 0.268, sn * 0.268, 0.07), (c * 0.268, sn * 0.268, 0.034)], 0.007, 8), STEEL)
        t = Piece()
        for sd in (-1, 1):
            t.put(lathe([(0, 0), (0.019, 0), (0.0245, 0.004), (0.0245, 0.015), (0.021, 0.019), (0, 0.019)], 20, 0.003).turn("x", 90).at(0, sd * 0.0125 + 0.0095, 0.0245), RUBBER, 0.7)
        t.put(tube(fillet([(-0.021, 0, 0.022), (-0.012, 0, 0.047), (0.014, 0, 0.047), (0.022, 0, 0.026)], 0.012, 4), 0.0045, 8, flat=2.6), frame, 0.7)
        t.move(lambda g, i=i, c=c, sn=sn: g.turn("z", 72 * i + 40).at(c * 0.272, sn * 0.272, 0))
        P.add(t)
    P.put(lathe([(0.030, 0.082), (0.030, 0.125), (0.0255, 0.13), (0.0255, 0.25), (0.0225, 0.255)], 24, 0.003), frame)
    P.put(lathe([(0.0145, 0.25), (0.0145, 0.40)], 18), STEEL)
    seat = s.get("seat", 0.47)
    P.put(rbox(0.2, 0.28, 0.045, 0.012, 3).at(0, 0.0, seat - 0.115), frame)
    P.put(tube([(0.1, -0.02, seat - 0.09), (0.25, -0.03, seat - 0.095)], 0.0055, 8), frame)
    P.put(ball(0.012, 10, 6).at(0.25, -0.03, seat - 0.095), RUBBER)

    def dish(p):
        q = p.copy()
        y = p[:, 1] / (d / 2)
        q[:, 2] += -0.035 * np.clip(-y - 0.45, 0, 1) ** 1.6 + 0.012 * np.clip(y - 0.2, 0, 1) + 0.014 * (np.abs(p[:, 0]) / (w / 2)) ** 3 + sway(p, 4, 0.22, 0.002)
        return q
    P.put(pad(w, d, 0.055, 4.2, 9, 0.004).bend(dish).at(0, 0, seat - 0.052), shell)
    P.put(pad(w - 0.018, d - 0.018, 0.09, 4.0, 5, 0.012).bend(dish).at(0, -0.002, seat - 0.022), pads, 1.2)

    def curve(p):
        """The back wraps round a little and leans back."""
        q = p.copy()
        z = p[:, 2]
        q[:, 1] += -1.05 * p[:, 0] ** 2 + 0.17 * z + 0.10 * np.clip(z - 0.08, 0, 1) ** 2 - 0.045 * np.exp(-((z + 0.09) / 0.12) ** 2)
        q[:, 0] *= 1 - 0.22 * np.clip(z / 0.25, 0, 1) ** 2
        return q
    bh = h - seat + 0.02
    zc = seat + 0.035 + bh / 2
    P.put(pad(w * 0.98, bh, 0.05, 3.4, 7).turn("x", 90).bend(curve).at(0, d / 2 + 0.028, zc), shell, 1.1)
    P.put(pad(w * 0.90, bh * 0.93, 0.085, 3.4, 4.5, 0.008).turn("x", 90).bend(curve).at(0, d / 2 + 0.002, zc), pads, 1.2)
    P.put(tube(fillet([(0, 0.1, seat - 0.09), (0, d / 2 + 0.05, seat - 0.085), (0, d / 2 + 0.075, zc - 0.02)], 0.06, 6), 0.022, 12, flat=0.45), frame)
    if s.get("arms", True):
        for sx in (-1, 1):
            x = sx * (w / 2 + 0.035)
            P.put(tube(fillet([(sx * 0.12, 0.03, seat - 0.085), (x, 0.03, seat - 0.075), (x, 0.0, seat + 0.17)], 0.05, 6), 0.02, 12, flat=0.5), frame)
            P.put(pad(0.075, 0.29, 0.045, 3.2, 4, 0.006, 10).at(x, -0.02, seat + 0.185), shell)
    return P


# ---------- screens and sound ----------
def flat_screen(w, d, h, s, face: Piece | None = None) -> Piece:
    """A television or monitor. The lit part goes into face when it's given, so it can glow."""
    P = Piece()
    case = Fin("#17181a", 0.42)
    slim = min(0.026, d)
    P.put(rbox(w, slim, h, 0.0055, 3).at(0, 0, 0), case)
    P.put(rbox(w * 0.66, max(d - slim, 0.012) + 0.01, h * 0.6, 0.012, 3, skip="-y").at(0, slim / 2 + max(d - slim, 0.012) / 2 - 0.004, h * 0.14), case)
    for i in range(12):
        P.put(rbox(0.0035, 0.002, h * 0.09, 0.0006, 1).at(-w * 0.2 + w * 0.4 * i / 11, slim / 2 + max(d - slim, 0.012) + 0.0005, h * 0.58), Fin("#050505", 0.1), 0.4)
    b = s.get("bezel", 0.011)
    lit = rbox(w - 2 * b, 0.0016, h - 2 * b - 0.006, 0.0006, 1, skip="+y").at(0, -slim / 2 - 0.0004, b + 0.006)
    (face or P).put(lit, GLASSY)
    st = s.get("stand", 0)
    if st:
        e = np.linspace(0, 2 * math.pi, 40, endpoint=False)
        P.put(prism(np.c_[0.13 * np.cos(e), 0.085 * np.sin(e)], 0.012, 0.004, n=3).at(0, 0.02, -st), Fin("#101112", 0.75), 1.2)
        P.put(rbox(0.09, 0.022, st + 0.1, 0.006, 3).at(0, 0.03, -st + 0.006), case)
    return P


def wall_arm(plate, back, front, s) -> Piece:
    """The bracket between a wall and the back of a screen: a plate, two links and an elbow. Both ends are places in the
    room; plate also says which way the wall faces, and front which way the screen does."""
    P = Piece()
    arm = Fin("#1a1b1c", 0.42, 0.5)
    a, b, n = np.asarray(plate[0], float), np.asarray(back, float), np.asarray(plate[1], float)
    ang = math.degrees(math.atan2(-n[0], n[1])) + 180
    P.put(rbox(0.075, 0.012, 0.2, 0.004).turn("z", ang).at(*(a + n * 0.006 - [0, 0, 0.1])), arm)
    hip = a + n * 0.045
    mid = (hip + b) / 2
    v = (b - hip)
    side = np.array([-v[1], v[0], 0]) / max(np.linalg.norm(v[:2]), 1e-6)
    elbow = mid - side * math.copysign(s.get("elbow", 0.06), float(side[:2] @ np.asarray(front, float)[:2]))   # it folds up behind the screen
    for z in (-0.045, 0.045):
        for p, q in ((hip, elbow), (elbow, b)):
            P.put(tube([p + [0, 0, z], q + [0, 0, z]], 0.011, 10, flat=1.5), arm)
    for c in (hip, elbow, b):
        P.put(lathe([(0, 0), (0.015, 0), (0.015, 0.135), (0, 0.135)], 18, 0.003).at(*(c - [0, 0, 0.0675])), arm)
    return P


def soundbar(w, d, h, s) -> Piece:
    P = Piece()
    body = Fin("#1a1b1d", 0.38)
    y = d / 2
    shape = [(-y + 0.006, 0.004), (y, 0.004), (y, h), (-y + 0.022, h), (-y, h * 0.72)]
    P.put(extrude(shape, w - 0.02, 0.012, 5), body, 1.6)
    big = [(-y + 0.003, 0.002), (y + 0.002, 0.002), (y + 0.002, h + 0.002), (-y + 0.021, h + 0.002), (-y - 0.003, h * 0.73)]
    for sx in (-1, 1):
        P.put(extrude(big, 0.012, 0.013, 5).at(sx * (w / 2 - 0.006), 0, 0), Fin("#101113", 0.85), 1.6)
    g = [(-y - 0.0008, h * 0.12), (-y + 0.004, h * 0.09), (-y + 0.004, h * 0.79), (-y - 0.0025, h * 0.72)]
    P.put(extrude(g, w - 0.03, 0.003, 3), Fin("#222427", 0.12, kind="mesh", amount=0.9), 1.8)
    for i in range(4):
        P.put(lathe([(0, 0), (0.0055, 0), (0.0055, 0.0012), (0, 0.0014)], 16, 0.0006).at(w * 0.28 + i * 0.019, 0.006, h - 0.0002), Fin("#33363a", 0.5), 0.8)
    for sx in (-1, 1):
        P.put(rbox(0.05, 0.05, 0.006, 0.002).at(sx * w * 0.36, 0, 0), RUBBER, 0.6)
    return P


# ---------- the room itself ----------
def radiator(w, d, h, s) -> Piece:
    """A panel radiator with deep upright ribs, a grille along the top and plain ends."""
    P = Piece()
    paint = Fin(s.get("colour", "#e9e6df"), 0.45)
    n = s.get("ribs", 20)
    inside = w - 0.032
    step = inside / n
    prof = []
    for i in range(n):
        x = -inside / 2 + i * step
        prof += [(x + step * 0.06, -d / 2 + 0.024), (x + step * 0.2, -d / 2), (x + step * 0.72, -d / 2), (x + step * 0.86, -d / 2 + 0.024)]
    prof = [(-inside / 2, -d / 2 + 0.024)] + prof + [(inside / 2, -d / 2 + 0.024)]
    body = h - 0.07
    g = extrude([(b, -a) for a, b in prof], body, 0.0045, 3, closed=False).turn("y", -90)
    lo = g.p[:, 2].min()
    g.at(z=0.035 - lo)
    P.put(g, paint, 1.25)
    P.put(rbox(w - 0.02, 0.022, h - 0.03, 0.003, skip="-y").at(0, d / 2 - 0.022, 0.015), paint)
    for sx in (-1, 1):
        P.put(rbox(0.016, d, h, 0.0065, 3).at(sx * (w / 2 - 0.008), 0, 0), paint)
    for y in (-d / 2 + 0.008, d / 2 - 0.008):
        P.put(rbox(w - 0.02, 0.016, 0.032, 0.0055, 3).at(0, y, h - 0.033), paint)
    P.put(rbox(w - 0.02, 0.02, 0.034, 0.006, 3).at(0, -d / 2 + 0.012, 0.002), paint)
    P.put(rbox(w - 0.03, d - 0.03, 0.004, 0.001).at(0, 0, h - 0.055), Fin("#4b4a47", 0.1))
    k = int((w - 0.05) / 0.017)
    for i in range(k):
        P.put(rbox(0.0065, d - 0.026, 0.01, 0.002, 1).at(-(w - 0.05) / 2 + (i + 0.5) * (w - 0.05) / k, 0, h - 0.014), paint, 0.7)
    return P


def picture(w, d, h, s) -> Piece:
    """A framed print: an evening sky over a row of trees. Nothing in it can be read, and nobody's in it."""
    P = Piece()
    f = 0.018
    rect = [(-w / 2 + f, f), (w / 2 - f, f), (w / 2 - f, h - f), (-w / 2 + f, h - f)]
    P.put(border(rect, [(f, 0), (f, d + 0.006), (0, d + 0.006), (0, 0.004)], 0.002, 2).turn("x", 90).at(0, d / 2, 0), Fin(s.get("frame", "#191919"), 0.45))
    iw, ih = w - 2 * f, h - 2 * f
    nx, nz = 9, 41
    X, Z = np.meshgrid(np.linspace(-iw / 2, iw / 2, nx), np.linspace(0, ih, nz), indexing="ij")
    G = np.stack([X, np.full_like(X, 0), Z], -1)
    t = Z.reshape(-1) / ih
    stops = [lin(c) for c in s.get("sky", ["#1c1d2b", "#6b4a4a", "#c98a56", "#e3bd7c", "#8f97a0", "#4d5a70"])]
    at = np.linspace(0.18, 1.0, len(stops))
    col = np.stack([np.interp(t, at, [q[k] for q in stops]) for k in range(3)], -1)
    P.put(sheet(G).at(0, -d * 0.2, f), Fin("#808080", 0.5), 1.0, col)
    ink, rng = Fin("#0d0e14", 0.5), random.Random(3)
    y = -d * 0.2 - 0.0009
    hill = [(-iw / 2, 0)] + [(iw / 2, 0)] + [(x, ih * (0.2 + 0.03 * math.sin(x * 21) + 0.018 * math.sin(x * 47 + 1))) for x in np.linspace(iw / 2, -iw / 2, 15)]
    P.put(prism(hill, 0.0006, 0.0001, n=1, skip="-z").turn("x", 90).at(0, y, f), ink, 0.6)
    for x, hh in ((-0.32, 0.62), (-0.2, 0.5), (0.12, 0.72), (0.27, 0.56), (0.38, 0.44)):
        x, top, lean = x * iw, hh * ih, rng.uniform(-0.03, 0.03)
        trunk_ = [(x - 0.0016, ih * 0.15), (x + 0.0016, ih * 0.15), (x + lean + 0.0011, top), (x + lean - 0.0011, top)]
        P.put(prism(trunk_, 0.0006, 0.0001, n=1, skip="-z").turn("x", 90).at(0, y, f), ink, 0.5)
        for a in range(-20, 201, 22):
            L, ang = rng.uniform(0.028, 0.04), math.radians(a + rng.uniform(-6, 6))
            u = np.linspace(0, 1, 7)
            cx, cz = x + lean + np.cos(ang) * L * u, top + np.sin(ang) * L * u - 0.028 * u ** 2
            nn = np.array([-np.sin(ang), np.cos(ang)])
            wd = 0.0034 * np.sin(np.pi * np.clip(u, 0.06, 0.97)) + 0.0002
            leaf = [(px + nn[0] * q, pz + nn[1] * q) for px, pz, q in zip(cx, cz, -wd)] + [(px + nn[0] * q, pz + nn[1] * q) for px, pz, q in list(zip(cx, cz, wd))[::-1]]
            if sum(leaf[i - 1][0] * leaf[i][1] - leaf[i][0] * leaf[i - 1][1] for i in range(len(leaf))) < 0:
                leaf = leaf[::-1]
            P.put(prism(leaf, 0.0005, 0.0001, n=1, skip="-z").turn("x", 90).at(0, y, f), ink, 0.4)
    return P


def socket(w, d, h, s) -> Piece:
    P = Piece()
    white = Fin("#efede8", 0.5)
    P.put(rbox(w, d, h, 0.003, 3, skip="+y"), white)
    for sx in (-1, 1):
        P.put(rbox(0.012, 0.004, 0.018, 0.0015).at(sx * w * 0.36, -d / 2, h * 0.68), white, 0.7)
        for dx, z, a, b in ((0, 0.52, 0.003, 0.008), (-0.011, 0.3, 0.007, 0.003), (0.011, 0.3, 0.007, 0.003)):
            P.put(rbox(a, 0.001, b, 0.0004, 1).at(sx * w * 0.2 + dx, -d / 2 - 0.0002, h * z), Fin("#1a1a1a", 0.1), 0.4)
    return P


def ceiling_light(w, d, h, s, globe: Piece) -> Piece:
    """A plain fitting on the ceiling. The part that glows goes into globe. It hangs down from its own top."""
    P = Piece()
    r = w / 2
    P.put(lathe([(0, 0), (r * 0.62, 0), (r * 0.62, 0.012), (r * 0.5, 0.02), (0, 0.02)], 40, 0.004, 4).at(z=-0.02), Fin("#eceae5", 0.45))
    P.put(lathe([(r * 0.34, -0.02), (r * 0.34, 0.0)], 32).at(z=-0.018), Fin("#d9d7d0", 0.5, 0.2))
    globe.put(ball(r, 48, 28).at(z=-0.03 - r * 0.96), Fin("#f4f2ec", 0.6), 0.5)
    return P


def window(x0, x1, y0, y1, deep, s) -> Piece:
    """Two casements side by side in a white frame, set into the wall by deep, with a sill board and a roller blind. Made
    where it stands: x across, z up from the floor, y from the wall (0) out to the glass (deep)."""
    P = Piece()
    white, seal = Fin("#eceae6", 0.5), Fin("#33363a", 0.2)
    w, h, cx = x1 - x0, y1 - y0, (x0 + x1) / 2
    P.put(rbox(w + 0.07, deep + 0.05, 0.03, 0.012, 4).at(cx, deep / 2 - 0.02, y0 - 0.0275), white, 1.3)
    f = 0.05

    def frame(a, b, lo, hi, wide, thick, y):
        rect = [(a + wide, lo + wide), (b - wide, lo + wide), (b - wide, hi - wide), (a + wide, hi - wide)]
        P.put(border(rect, [(wide, 0), (wide, thick), (0.008, thick), (0.0, thick * 0.55), (0, 0)], 0.004, 3).turn("x", 90).at(0, y, 0), white)
    frame(x0, x1, y0, y1, f, 0.05, deep + 0.02)
    P.put(rbox(0.05, 0.05, h - 2 * f, 0.005).at(cx, deep - 0.004, y0 + f), white)
    for a, b, sg in ((x0 + f - 0.006, cx - 0.02, 1), (cx + 0.02, x1 - f + 0.006, -1)):
        frame(a, b, y0 + f - 0.006, y1 - f + 0.006, 0.042, 0.032, deep - 0.004)
        r2 = [(a + 0.042, y0 + f + 0.036), (b - 0.042, y0 + f + 0.036), (b - 0.042, y1 - f - 0.036), (a + 0.042, y1 - f - 0.036)]
        P.put(border(r2, [(0.002, 0.006), (-0.004, 0.006), (-0.004, 0.001)], 0.001, 1).turn("x", 90).at(0, deep - 0.012, 0), seal, 0.6)
        hx = b - 0.021 if sg > 0 else a + 0.021
        P.put(rbox(0.022, 0.01, 0.06, 0.004).at(hx, deep - 0.04, y0 + 0.13), white)
        P.put(tube(fillet([(hx, deep - 0.044, y0 + 0.175), (hx, deep - 0.07, y0 + 0.175), (hx, deep - 0.072, y0 + 0.075)], 0.012, 4), 0.0055, 8, flat=1.4), white)
    if s.get("blind_bottom") is not None:
        bb, by, fab = s["blind_bottom"], deep - 0.095, Fin(s.get("blind", "#a39a91"), 0.1, kind="cloth", amount=0.4)
        X, Z = np.meshgrid(np.linspace(x0 + 0.014, x1 - 0.014, 15), np.linspace(y1 - 0.045, bb + 0.012, 30), indexing="ij")
        t = (Z - bb) / (y1 - bb)
        Y = by + 0.0035 * np.sin(np.pi * t) * np.cos((X - cx) / w * np.pi) + 0.0012 * np.sin(X * 23 + 2 * Z)
        P.put(sheet(np.stack([X, Y, Z], -1)[:, ::-1], 0.0012), fab, 1.1)
        P.put(tube([(x0 + 0.012, by + 0.02, y1 - 0.04), (x1 - 0.012, by + 0.02, y1 - 0.04)], 0.021, 18), fab)
        P.put(extrude([(-0.005, 0), (0.005, 0), (0.005, 0.024), (-0.005, 0.024)], w - 0.03, 0.004, 3).at(cx, by, bb - 0.006), Fin(s.get("blind", "#a39a91"), 0.25))
        cxn = x1 - 0.02
        P.put(tube(fillet([(cxn, by, y1 - 0.05), (cxn - 0.002, by - 0.004, bb - 0.12), (cxn + 0.006, by + 0.006, bb - 0.13), (cxn + 0.006, by + 0.012, y1 - 0.05)], 0.006, 4), 0.0014, 5), white, 0.5)
    return P
