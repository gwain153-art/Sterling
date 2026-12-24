"""Builds the 3D room from a room file.

    python build.py look  ROOM.json OUT   a quick picture, to see how the shapes are coming on
    python build.py make  ROOM.json OUT   the finished room: room.glb and its two light textures

The room file gives the shape of the room and where everything is, in metres: x across, y up, z from the headboard wall
towards the window. Blender has z up, so a place (x, y, z) there is (x, -z, y) here.
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

import furniture as fu
from furniture import Fin, Piece
from shapes import Geo, border, fill, quads

TURN = {"+z": 0, "+x": 90, "-z": 180, "-x": -90}
WALL_T = 0.09


def flat(w, h, nx=2, ny=2) -> Geo:
    """An upright sheet facing -y, its bottom left corner at the origin."""
    x, z = np.meshgrid(np.linspace(0, w, nx), np.linspace(0, h, ny), indexing="ij")
    p = np.stack([x, np.zeros_like(x), z], -1)
    return Geo(p, np.tile([0, -1, 0], (nx * ny, 1)), np.stack([x, z], -1), quads(nx, ny))


def facing(room: dict, it: dict) -> str:
    """Which way a piece faces: what the file says, or away from the wall it's nearest to."""
    if it.get("faces", "")[:2] in TURN:
        return it["faces"][:2]
    xs, zs = [p[0] for p in room["outline"]], [p[1] for p in room["outline"]]
    (x, _, z), (sx, _, sz) = it["pos"], it["size"]
    gaps = {"+x": x - sx / 2 - min(xs), "-x": max(xs) - x - sx / 2, "+z": z - sz / 2 - min(zs), "-z": max(zs) - z - sz / 2}
    return min(gaps, key=gaps.get)


def place(room: dict, it: dict, make, *a) -> Piece:
    """Make a piece to its measured size and stand it where it goes."""
    (px, py, pz), (sx, sy, sz) = it["pos"], it["size"]
    if "rot_y" in it:
        w, d, ang = sx, sz, it["rot_y"]
    else:
        f = facing(room, it)
        w, d = (sz, sx) if f[1] == "x" else (sx, sz)
        ang = TURN[f]
    p = make(w, d, sy, it, *a)
    for q in (p, *[x for x in a if isinstance(x, Piece)]):
        q.move(lambda g: g.turn("z", ang).at(px, -pz, py - sy / 2))
    return p


def shell(room: dict) -> dict:
    """Walls, floor, ceiling, skirting and window. Each wall is its own piece, seen only from inside the room."""
    st = room.get("style", {})
    H, out = room["height"], {}
    wall = Fin(st.get("walls", "#e6e3db"), 0.12, kind="plaster", amount=0.12)
    poly = [(x, -z) for x, z in room["outline"]]
    if sum(poly[i - 1][0] * poly[i][1] - poly[i][0] * poly[i - 1][1] for i in range(len(poly))) < 0:
        poly = poly[::-1]
    win = room.get("window")
    for i, a in enumerate(poly):
        a, b = np.array(a), np.array(poly[(i + 1) % len(poly)])
        L, ang = np.linalg.norm(b - a), math.degrees(math.atan2(b[1] - a[1], b[0] - a[0]))
        P = Piece()

        def bit(x0, z0, w, h):
            P.put(flat(w, h).at(x0, 0, z0).turn("z", ang + 180).at(b[0], b[1], 0), wall, 0.55)
        if win and abs(a[1] + win["wall_z"]) < 0.02 and abs(b[1] + win["wall_z"]) < 0.02:
            r = 0.03
            x0, x1 = -win["x"][1] + b[0], -win["x"][0] + b[0]                 # along the wall from its left end, seen from inside
            (y0, y1), deep = win["y"], win["glass_z"] - win["wall_z"]
            bit(0, 0, x0 - r, H); bit(x1 + r, 0, L - x1 - r, H)
            bit(x0 - r, 0, x1 - x0 + 2 * r, y0 - r); bit(x0 - r, y1 + r, x1 - x0 + 2 * r, H - y1 - r)
            hole = border([(x0, y0), (x1, y0), (x1, y1), (x0, y1)], [(r, 0), (0, 0), (0, -deep - 0.02)], 0.022, 5).turn("x", 90)
            P.put(hole.turn("z", ang + 180).at(b[0], b[1], 0), wall, 0.9)
            q = fu.window(x0, x1, y0, y1, deep, {**st, "blind_bottom": win.get("blind_bottom")})
            out["window"] = q.move(lambda g: g.turn("z", ang + 180).at(b[0], b[1], 0))
        else:
            bit(0, 0, L, H)
        out[f"wall_{i}"] = P
    p2 = np.array(poly, float)
    tri = fill(p2)
    top = lambda z, n: Geo(np.c_[p2, np.full(len(p2), z)], np.tile([0, 0, n], (len(p2), 1)), p2, tri)
    out["floor"] = Piece().put(top(0, 1), Fin(st.get("carpet", "#5a5350"), 0.02, kind="carpet", amount=0.9), 0.75)
    out["ceiling"] = Piece().put(top(H, -1), Fin(st.get("ceiling", "#e4e2dc"), 0.05, kind="plaster", amount=0.5), 0.5)
    out["skirting"] = Piece().put(border(p2, [(0, 0.098), (-0.005, 0.098), (-0.012, 0.082), (-0.015, 0.07), (-0.015, 0)], 0.004, 3), Fin(st.get("skirting", "#ebe8e1"), 0.45), 0.7)
    return out


def build(room: dict, covers=None) -> dict:
    """Every piece in the room by name."""
    I = room["items"]
    out = shell(room)
    simple = {"wardrobe": fu.wardrobe, "chest": fu.chest, "bookshelf": fu.bookshelf, "radiator": fu.radiator, "picture": fu.picture,
              "soundbar": fu.soundbar, "keyboard": fu.keyboard, "mouse": fu.mouse, "socket": fu.socket, "bed": fu.bed}
    for name, it in I.items():
        kind = it.get("kind", name)
        if kind in simple:
            out[name] = place(room, it, simple[kind])
        elif kind in ("tv", "monitor"):
            face = Piece()
            out[name] = place(room, it, fu.flat_screen, face)
            out[name + "_screen"] = face
        elif kind == "desk":
            poly = [(x, -z) for x, z in it["polygon"]]
            if sum(poly[i - 1][0] * poly[i][1] - poly[i][0] * poly[i - 1][1] for i in range(len(poly))) < 0:
                poly = poly[::-1]
            out[name] = fu.desk(poly, it["top"], it["thick"], it)
        elif kind == "chair":
            back = I.get("chair_back", it)
            f = it.get("faces") or max(TURN, key=lambda k: {"+x": it["pos"][0] - back["pos"][0], "-x": back["pos"][0] - it["pos"][0],
                                                              "+z": it["pos"][2] - back["pos"][2], "-z": back["pos"][2] - it["pos"][2]}[k])
            top = back["pos"][1] + back["size"][1] / 2
            q = fu.chair(0.47, 0.45, top, {"seat": it["pos"][1] + it["size"][1] / 2, **it})
            out[name] = q.move(lambda g: g.turn("z", it.get("rot_y", TURN[f[:2]])).at(it["pos"][0], -it["pos"][2], 0))
    if "monitor" in I and "bracket" in I["monitor"]:
        m = I["monitor"]
        t = math.radians(m["rot_y"])
        back = np.array([m["pos"][0] - math.sin(t) * m["size"][2] / 2, -(m["pos"][2] - math.cos(t) * m["size"][2] / 2), m["pos"][1]])
        bx, by, bz = m["bracket"]["pos"]
        n = {"-z": (0, 1, 0), "+z": (0, -1, 0), "+x": (1, 0, 0), "-x": (-1, 0, 0)}[m["bracket"]["faces"]]
        out["monitor"].add(fu.wall_arm(((bx, -bz, by), n), back, (math.sin(t), -math.cos(t)), m["bracket"]))
    if "ceiling_light" in room:
        x, _, z = room["ceiling_light"]["pos"]
        globe = Piece()
        w = room["ceiling_light"].get("width", 0.15)
        q = fu.ceiling_light(w, w, 0, room["ceiling_light"], globe)
        for g in (q, globe):
            g.move(lambda k: k.at(x, -z, room["height"]))
        out["lamp"], out["lamp_globe"] = q, globe
    if covers:
        out.update(covers)
    return out


def lamp_at(room: dict) -> tuple:
    c = room["ceiling_light"]
    r = c.get("width", 0.15) / 2
    return c["pos"][0], -c["pos"][2], room["height"] - 0.03 - r * 0.96


if __name__ == "__main__":
    job, src, dst = sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3])
    import bake
    import scene
    {"look": scene.look, "drop": scene.drop, "make": bake.make}[job](json.loads(src.read_text()), dst, sys.argv[4:])
