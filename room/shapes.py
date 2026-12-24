"""The basic shapes the furniture is made of. Every edge is rounded, because nothing in a real room is perfectly sharp.

A shape is a Geo: points with the way each one faces, its place in the light texture (u, in metres, one island per flat
stretch), its place in the surface pattern (t, in metres), and triangles. Nothing here needs Blender.

Each piece is made standing on the floor at the origin, facing -y, with x to the right as you look at its front and z up.
"""
from __future__ import annotations

import math

import numpy as np

TAU = math.tau


class Geo:
    def __init__(self, p, n, u, f, isl=None, t=None):
        self.p, self.n = np.asarray(p, float).reshape(-1, 3), np.asarray(n, float).reshape(-1, 3)
        self.u = np.asarray(u, float).reshape(-1, 2)
        self.f = np.asarray(f, int).reshape(-1, 3)
        self.isl = np.zeros(len(self.p), int) if isl is None else np.asarray(isl, int)
        self.t = self.u.copy() if t is None else np.asarray(t, float).reshape(-1, 2)

    def copy(self):
        return Geo(self.p.copy(), self.n.copy(), self.u.copy(), self.f.copy(), self.isl.copy(), self.t.copy())

    def at(self, x=0.0, y=0.0, z=0.0):
        self.p = self.p + np.array([x, y, z], float)
        return self

    def turn(self, axis: str, deg: float):
        """Turn it about an axis through the origin, by the right-hand rule."""
        c, s = math.cos(math.radians(deg)), math.sin(math.radians(deg))
        m = {"x": [[1, 0, 0], [0, c, -s], [0, s, c]], "y": [[c, 0, s], [0, 1, 0], [-s, 0, c]],
             "z": [[c, -s, 0], [s, c, 0], [0, 0, 1]]}[axis]
        m = np.array(m)
        self.p, self.n = self.p @ m.T, self.n @ m.T
        return self

    def flip(self, axis: int = 0):
        """Its mirror image."""
        self.p[:, axis] *= -1
        self.n[:, axis] *= -1
        self.f = self.f[:, ::-1]
        return self

    def bend(self, fn):
        """Move its points with fn(points), and work out afresh which way they face. Points that share a place are
        treated as one, so a rounded edge stays smooth across islands."""
        self.p = fn(self.p.copy())
        a, b, c = (self.p[self.f[:, k]] for k in range(3))
        fn_ = np.cross(b - a, c - a)
        key = np.unique(np.round(self.p * 1e5).astype(np.int64), axis=0, return_inverse=True)[1].reshape(-1)
        acc = np.zeros((key.max() + 1, 3))
        for k in range(3):
            np.add.at(acc, key[self.f[:, k]], fn_)
        n = acc[key]
        self.n = n / np.maximum(np.linalg.norm(n, axis=1), 1e-12)[:, None]
        return self


def join(*gs):
    """Several shapes as one."""
    gs = [g for g in gs if g is not None and len(g.p)]
    at = np.cumsum([0] + [len(g.p) for g in gs])
    isl, k = [], 0
    for g in gs:
        isl.append(g.isl + k)
        k += int(g.isl.max()) + 1
    return Geo(np.concatenate([g.p for g in gs]), np.concatenate([g.n for g in gs]), np.concatenate([g.u for g in gs]),
               np.concatenate([g.f + o for g, o in zip(gs, at)]), np.concatenate(isl), np.concatenate([g.t for g in gs]))


def quads(nu: int, nv: int, wrap: bool = False, back: bool = False) -> np.ndarray:
    """Triangles for a grid of nu by nv points (v changes fastest)."""
    i, j = np.meshgrid(np.arange(nu if wrap else nu - 1), np.arange(nv - 1), indexing="ij")
    i2 = (i + 1) % nu
    a, b, c, d = i * nv + j, i2 * nv + j, i2 * nv + j + 1, i * nv + j + 1
    f = np.concatenate([np.stack([a, b, c], -1).reshape(-1, 3), np.stack([a, c, d], -1).reshape(-1, 3)])
    return f[:, ::-1] if back else f


def rbox(w, d, h, r=0.004, n=2, skip="", grain=None, cuts=(0, 0, 0)) -> Geo:
    """A box with rounded edges, standing on the floor. Each side carries its half of the curve at every edge, so the
    flat parts stay flat. skip leaves sides out, e.g. "-z+y" for the bottom and the back. cuts adds points along the
    flat parts, so it can be bent."""
    half = np.array([w, d, h], float) / 2
    r = min(r, *(half * 0.98))
    q = half - r
    ang = np.linspace(-math.pi / 4, 0, n + 1)
    g = int(np.argmax(half)) if grain is None else grain
    out = []
    for ax in range(3):
        ua, va = [(1, 2), (0, 2), (0, 1)][ax]
        for sg in (1, -1):
            if ("+" if sg > 0 else "-") + "xyz"[ax] in skip:
                continue
            (bu, au), (bv, av) = ((np.r_[np.full(n + 1, -q[k]), np.linspace(-q[k], q[k], cuts[k] + 2)[1:-1], np.full(n + 1, q[k])],
                                   np.r_[ang, np.zeros(cuts[k]), -ang[::-1]]) for k in (ua, va))
            U, V = np.meshgrid(np.arange(len(bu)), np.arange(len(bv)), indexing="ij")
            dirn = np.zeros(U.shape + (3,))
            dirn[..., ua], dirn[..., va], dirn[..., ax] = np.tan(au[U]), np.tan(av[V]), sg
            dirn /= np.linalg.norm(dirn, axis=-1, keepdims=True)
            base = np.zeros_like(dirn)
            base[..., ua], base[..., va], base[..., ax] = bu[U], bv[V], sg * q[ax]
            u = np.stack([bu[U] + r * au[U], bv[V] + r * av[V]], -1)
            p = base + r * dirn
            along = p[..., g] if g != ax else p[..., ua]
            t = np.stack([along, p[..., va] if g == ua else p[..., ua]], -1)
            right = (sg > 0) == (ax != 1)
            out.append(Geo(p, dirn, u, quads(len(bu), len(bv), back=not right), t=t))
    return join(*out).at(z=half[2])


def rounded(pts, r, n=3, closed=False):
    """A path of straight lines with its corners rounded. Gives the points, the way out at each (to the right of the way
    along) and the distance along. r is one radius or one for each corner."""
    pts = np.asarray(pts, float)
    m = len(pts)
    rs = np.full(m, r, float) if np.isscalar(r) else np.asarray(r, float)
    P, N = [], []

    def out(a, b):
        e = b - a
        e = e / max(np.linalg.norm(e), 1e-12)
        return np.array([e[1], -e[0]])
    for i in range(m):
        if not closed and i in (0, m - 1):
            a, b = (pts[0], pts[1]) if i == 0 else (pts[-2], pts[-1])
            P.append(pts[i]); N.append(out(a, b))
            continue
        a, c, b = pts[(i - 1) % m], pts[i], pts[(i + 1) % m]
        n0, n1 = out(a, c), out(c, b)
        e0, e1 = c - a, b - c
        l0, l1 = np.linalg.norm(e0), np.linalg.norm(e1)
        e0, e1 = e0 / l0, e1 / l1
        turn = math.atan2(e0[0] * e1[1] - e0[1] * e1[0], float(e0 @ e1))
        if abs(turn) < 1e-4:
            P.append(c); N.append(n0)
            continue
        cut = min(rs[i] * math.tan(abs(turn) / 2), 0.49 * l0, 0.49 * l1)
        rr = cut / math.tan(abs(turn) / 2)
        if rr < 1e-7:
            P += [c, c]; N += [n0, n1]
            continue
        ctr = c - e0 * cut - n0 * rr * (1 if turn > 0 else -1)
        for k in np.linspace(0, 1, n + 1):
            t = turn * k
            nn = np.array([n0[0] * math.cos(t) - n0[1] * math.sin(t), n0[0] * math.sin(t) + n0[1] * math.cos(t)])
            P.append(ctr + nn * rr * (1 if turn > 0 else -1)); N.append(nn)
    P, N = np.array(P), np.array(N)
    if closed:
        P, N = np.vstack([P, P[:1]]), np.vstack([N, N[:1]])
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))]
    return P, N, s


def fill(poly) -> np.ndarray:
    """Triangles for a flat outline (anticlockwise), by clipping its ears."""
    poly = np.asarray(poly, float)
    idx, tris = list(range(len(poly))), []

    def cross(o, a, b):
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])
    guard = 0
    while len(idx) > 3 and guard < 20000:
        best = None
        for k in range(len(idx)):
            guard += 1
            i, j, l = idx[k - 1], idx[k], idx[(k + 1) % len(idx)]
            a, b, c = poly[i], poly[j], poly[l]
            area = cross(a, b, c)
            if area <= 1e-14:
                if abs(area) <= 1e-14:
                    best = (k, None)
                    break
                continue
            rest = [q for q in idx if q not in (i, j, l)]
            if rest:
                q = poly[rest]
                ins = ((b[0] - a[0]) * (q[:, 1] - a[1]) - (b[1] - a[1]) * (q[:, 0] - a[0]) > 1e-12) & \
                      ((c[0] - b[0]) * (q[:, 1] - b[1]) - (c[1] - b[1]) * (q[:, 0] - b[0]) > 1e-12) & \
                      ((a[0] - c[0]) * (q[:, 1] - c[1]) - (a[1] - c[1]) * (q[:, 0] - c[0]) > 1e-12)
                if ins.any():
                    continue
            best = (k, (i, j, l))
            break
        if best is None:
            break
        if best[1]:
            tris.append(best[1])
        idx.pop(best[0])
    if len(idx) == 3:
        tris.append(tuple(idx))
    return np.array(tris, int).reshape(-1, 3)


def prism(poly, h, r=0.003, cr=0.0, n=2, skip="") -> Geo:
    """A flat outline (anticlockwise from above) given a thickness, with its top and bottom edges rounded by r and its
    corners by cr."""
    P, N, s = rounded(poly, cr if not np.isscalar(cr) or cr > 0 else 1e-9, 4 if np.any(np.asarray(cr) > 0) else 1, True)
    a = np.linspace(0, math.pi / 2, n + 1)
    prof = [(-r + r * math.sin(x), r - r * math.cos(x), math.sin(x), -math.cos(x)) for x in a] + \
           [(-r + r * math.cos(x), h - r + r * math.sin(x), math.cos(x), math.sin(x)) for x in a]
    prof = np.array(prof)
    v = np.r_[0, np.cumsum(np.linalg.norm(np.diff(prof[:, :2], axis=0), axis=1))]
    m, k = len(P), len(prof)
    p = np.zeros((m, k, 3)); nn = np.zeros((m, k, 3)); u = np.zeros((m, k, 2))
    p[..., :2] = P[:, None] + N[:, None] * prof[None, :, :1]
    p[..., 2] = prof[None, :, 1]
    nn[..., :2] = N[:, None] * prof[None, :, 2:3]
    nn[..., 2] = prof[None, :, 3]
    u[..., 0], u[..., 1] = s[:, None], v[None]
    out = [Geo(p, nn, u, quads(m, k))]
    ring = P[:-1] - N[:-1] * r
    tri = fill(ring)
    for z, sg, name in ((h, 1, "+z"), (0, -1, "-z")):
        if name not in skip:
            q = np.c_[ring, np.full(len(ring), z)]
            out.append(Geo(q, np.tile([0, 0, sg], (len(q), 1)), ring, tri if sg > 0 else tri[:, ::-1]))
    return join(*out)


def extrude(path, length, r=0.003, n=3, closed=True, caps=True) -> Geo:
    """An outline in (y, z) drawn out along x, centred. For a closed one, go anticlockwise as seen from +x."""
    P, N, s = rounded(path, r, n, closed)
    m = len(P)
    p = np.zeros((m, 2, 3)); nn = np.zeros((m, 2, 3)); u = np.zeros((m, 2, 2))
    p[:, 0, 0], p[:, 1, 0] = -length / 2, length / 2
    p[..., 1:], nn[..., 1:] = P[:, None], N[:, None]
    u[..., 0], u[:, 1, 1] = s[:, None], length
    out = [Geo(p, nn, u, quads(m, 2), t=np.stack([u[..., 1], u[..., 0]], -1))]
    if caps and closed:
        tri = fill(P[:-1])
        for x, sg in ((length / 2, 1), (-length / 2, -1)):
            q = np.c_[np.full(m - 1, x), P[:-1]]
            out.append(Geo(q, np.tile([sg, 0, 0], (m - 1, 1)), P[:-1], tri if sg > 0 else tri[:, ::-1]))
    return join(*out)


def lathe(prof, k=32, r=0.0, n=3, part=1.0) -> Geo:
    """An outline of (radius, height) turned on a lathe, from the bottom up the outside."""
    P, N, s = rounded(prof, r, n) if r else rounded(prof, 1e-9, 1)
    a = np.linspace(0, TAU * part, k + 1)
    c, sn = np.cos(a)[:, None], np.sin(a)[:, None]
    m = len(P)
    p = np.stack([P[None, :, 0] * c, P[None, :, 0] * sn, np.tile(P[None, :, 1], (k + 1, 1))], -1)
    nn = np.stack([N[None, :, 0] * c, N[None, :, 0] * sn, np.tile(N[None, :, 1], (k + 1, 1))], -1)
    wide = max(P[:, 0].max() * 0.75, 1e-4)
    u = np.stack([np.tile(a[:, None] * wide, (1, m)), np.tile(s[None], (k + 1, 1))], -1)
    return Geo(p, nn, u, quads(k + 1, m))


def fillet(path, r, n=6, closed=False):
    """A path in space with its corners rounded."""
    path = [np.asarray(q, float) for q in path]
    out = []
    m = len(path)
    for i in range(m):
        if not closed and i in (0, m - 1):
            out.append(path[i])
            continue
        a, c, b = path[i - 1], path[i], path[(i + 1) % m]
        e0, e1 = c - a, b - c
        l0, l1 = np.linalg.norm(e0), np.linalg.norm(e1)
        e0, e1 = e0 / l0, e1 / l1
        th = math.acos(np.clip(e0 @ e1, -1, 1))
        if th < 1e-3 or r <= 0:
            out.append(c)
            continue
        cut = min(r * math.tan(th / 2), 0.49 * l0, 0.49 * l1)
        rr = cut / math.tan(th / 2)
        side = e1 - e0 * (e0 @ e1)
        side /= np.linalg.norm(side)
        o = c - e0 * cut + side * rr
        for k in np.linspace(0, th, n + 1):
            out.append(o - side * rr * math.cos(k) + e0 * rr * math.sin(k))
    return np.array(out)


def tube(path, r, k=12, closed=False, caps=True, flat=1.0) -> Geo:
    """A rod along a path. r is one radius or one for each point; flat squashes it (0.5 = half as thick)."""
    P = np.asarray(path, float)
    if closed:
        P = np.vstack([P, P[:1]])
    m = len(P)
    rr = np.full(m, r, float) if np.isscalar(r) else np.asarray(r, float)
    T = np.gradient(P, axis=0)
    if closed:
        T[0] = T[-1] = P[1] - P[-2]
    T /= np.maximum(np.linalg.norm(T, axis=1), 1e-12)[:, None]
    ref = np.array([0, 0, 1.0]) if abs(T[0][2]) < 0.9 else np.array([0, 1.0, 0])
    A = np.zeros((m, 3))
    v = ref - T[0] * (ref @ T[0])
    A[0] = v / np.linalg.norm(v)
    for i in range(1, m):
        v = A[i - 1] - T[i] * (A[i - 1] @ T[i])
        A[i] = v / max(np.linalg.norm(v), 1e-12)
    B = np.cross(T, A)
    a = np.linspace(0, TAU, k + 1)
    ca, sa = np.cos(a), np.sin(a)
    p = P[:, None] + rr[:, None, None] * (flat * ca[None, :, None] * A[:, None] + sa[None, :, None] * B[:, None])
    nn = ca[None, :, None] * A[:, None] / max(flat, 1e-3) + sa[None, :, None] * B[:, None]
    nn /= np.linalg.norm(nn, axis=-1, keepdims=True)
    s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=1))]
    u = np.stack([np.tile(s[:, None], (1, k + 1)), np.tile(a[None] * rr.max(), (m, 1))], -1)
    out = [Geo(p, nn, u, quads(m, k + 1))]
    if caps and not closed:
        for i, sg in ((0, -1), (m - 1, 1)):
            ring = p[i, :-1]
            q = np.vstack([ring, P[i] + T[i] * sg * rr[i] * 0.35])
            nq = np.vstack([nn[i, :-1] * 0.6 + T[i] * sg * 0.8, T[i] * sg])
            nq /= np.linalg.norm(nq, axis=1, keepdims=True)
            j = np.arange(k)
            f = np.stack([j, (j + 1) % k, np.full(k, k)], -1)
            uq = np.vstack([np.c_[ca[:-1], sa[:-1]] * rr[i], [[0, 0]]])
            out.append(Geo(q, nq, uq, f if sg > 0 else f[:, ::-1]))
    return join(*out)


def border(poly, prof, r=0.0015, n=2) -> Geo:
    """A moulding run round a flat outline (anticlockwise) with mitred corners: picture frames, cornices, skirting.
    prof is (out, up), listed so that the face is on your right as you go along it: up the outside, back over the top."""
    poly = np.asarray(poly, float)
    P, N, s = rounded(prof, r, n)
    m = len(poly)
    out = []
    for i in range(m):
        a, b = poly[i], poly[(i + 1) % m]
        before, after = poly[i - 1], poly[(i + 2) % m]

        def nrm(x, y):
            e = (y - x) / np.linalg.norm(y - x)
            return np.array([e[1], -e[0]])
        n0, n1, n2 = nrm(before, a), nrm(a, b), nrm(b, after)

        def mitre(x, y):
            h = x + y
            return h / max(float(h @ x), 1e-6)
        ma, mb = mitre(n0, n1), mitre(n1, n2)
        q = np.zeros((2, len(P), 3)); nn = np.zeros((2, len(P), 3)); u = np.zeros((2, len(P), 2))
        for e, (c, mm) in enumerate(((a, ma), (b, mb))):
            q[e, :, :2] = c + mm[None] * P[:, :1]
            q[e, :, 2] = P[:, 1]
            nn[e, :, :2], nn[e, :, 2] = n1[None] * N[:, :1], N[:, 1]
        along = (b - a) / np.linalg.norm(b - a)
        u[..., 0], u[..., 1] = (q[..., :2] - a) @ along, s[None]
        out.append(Geo(q, nn, u, quads(2, len(P))))
    return join(*out)


def dome(rx, rz, deep, k=10, m=3) -> Geo:
    """Half a bead, bulging towards -y, for carved decoration."""
    a = np.linspace(0, TAU, k, endpoint=False)
    p, n, u, f = [], [], [], []
    for j in range(m):
        e = (math.pi / 2) * j / m
        c, s = math.cos(e), math.sin(e)
        p.append(np.c_[rx * c * np.cos(a), np.full(k, -deep * s), rz * c * np.sin(a)])
        n.append(np.c_[c * np.cos(a) / rx, np.full(k, -s / deep), c * np.sin(a) / rz])
    p.append([[0, -deep, 0]]); n.append([[0, -1, 0]])
    p, n = np.vstack(p), np.vstack(n)
    n /= np.linalg.norm(n, axis=1, keepdims=True)
    i = np.arange(k)
    for j in range(m - 1):
        x, y = j * k + i, j * k + (i + 1) % k
        f += [np.stack([x, y, y + k], -1), np.stack([x, y + k, x + k], -1)]
    f.append(np.stack([(m - 1) * k + i, (m - 1) * k + (i + 1) % k, np.full(k, m * k)], -1))
    return Geo(p, n, p[:, [0, 2]], np.concatenate(f))


def pad(w, h, t, e=4.0, q=5.0, crown=0.0, k=18) -> Geo:
    """A cushion lying flat, centred: a rounded outline (e higher is squarer), full in the middle and rounded off at the
    rim (q higher is flatter)."""
    a = np.linspace(-1, 1, 2 * k + 1)
    a = np.sign(a) * (1 - (1 - np.abs(a)) ** 1.6)
    U, V = np.meshgrid(a, a, indexing="ij")
    m = np.maximum(np.abs(U), np.abs(V))
    s = np.where(m < 1e-6, 1.0, m)
    f = np.where(m < 1e-6, 1.0, np.maximum(np.abs(U / s) ** e + np.abs(V / s) ** e, 1e-9) ** (-1 / e))
    x, y = U * f * w / 2, V * f * h / 2
    z = t / 2 * np.sqrt(np.clip(1 - m ** q, 0, 1)) + crown * (1 - m ** 2)
    out = []
    for sg in (1, -1):
        P = np.stack([x, y, sg * z], -1)
        out.append(Geo(P, np.zeros_like(P), np.stack([x, y], -1), quads(len(a), len(a), back=sg < 0)))
    return join(*out).bend(lambda p: p)


def ball(r, k=24, m=12) -> Geo:
    a = np.linspace(-math.pi / 2, math.pi / 2, m + 1)
    pr = [(max(r * math.cos(x), 1e-6), r * math.sin(x)) for x in a]
    g = lathe(pr, k)
    g.n = g.p / r
    return g


def sheet(P, thick=0.0, back=False, below=False) -> Geo:
    """A surface from a grid of points, e.g. cloth. With a thickness it gets a rounded hem and an underside near it. The
    points are the middle of it, or with below, its top."""
    P = np.asarray(P, float)
    nu, nv = P.shape[:2]
    du, dv = np.gradient(P, axis=0), np.gradient(P, axis=1)
    n = np.cross(du, dv)
    n /= np.maximum(np.linalg.norm(n, axis=-1, keepdims=True), 1e-12)
    lu = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P, axis=0), axis=-1).mean(1))]
    lv = np.r_[0, np.cumsum(np.linalg.norm(np.diff(P, axis=1), axis=-1).mean(0))]
    u = np.stack(np.meshgrid(lu, lv, indexing="ij"), -1)
    if below:
        P = P - n * thick / 2
    out = [Geo(P + n * thick / 2, n, u, quads(nu, nv))]
    if back:
        out.append(Geo(P - n * thick / 2, -n, u, quads(nu, nv, back=True)))
    if thick:
        ring = [(i, 0) for i in range(nu)] + [(nu - 1, j) for j in range(1, nv)] + \
               [(i, nv - 1) for i in range(nu - 2, -1, -1)] + [(0, j) for j in range(nv - 2, -1, -1)]
        ij = np.array(ring)
        c, nn = P[ij[:, 0], ij[:, 1]], n[ij[:, 0], ij[:, 1]]
        along = np.gradient(c, axis=0)
        away = np.cross(along, nn)
        away /= np.maximum(np.linalg.norm(away, axis=1, keepdims=True), 1e-12)
        a = np.linspace(0, math.pi, 7)
        d = np.cos(a)[None, :, None] * nn[:, None] + np.sin(a)[None, :, None] * away[:, None]
        s = np.r_[0, np.cumsum(np.linalg.norm(np.diff(c, axis=0), axis=1))]
        uu = np.stack([np.tile(s[:, None], (1, 7)), np.tile(a[None] * thick / 2, (len(c), 1))], -1)
        out.append(Geo(c[:, None] + d * thick / 2, d, uu, quads(len(c), 7)))
    return join(*out)
