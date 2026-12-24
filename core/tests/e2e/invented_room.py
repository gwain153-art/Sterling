"""A made-up room for the browser tests: 5 by 4 metres, a box for each piece, and flat grey light. It's written when the
tests run and thrown away after them, in the same files room/build.py makes for the real one:

    python invented_room.py OUT"""
import json
import struct
import sys
import zlib
from pathlib import Path

ROOM = {
    "invented": True, "height": 3.0, "outline": [[0, 0], [5, 0], [5, 4], [0, 4]],
    "window": {"x": [1.5, 3.5], "y": [1.0, 2.2], "wall_z": 4.0, "glass_z": 4.2, "blind_bottom": 1.6},
    "ceiling_light": {"pos": [2.5, 2.8, 2.0], "width": 0.3},
    "items": {
        "bed": {"pos": [3.6, 0.3, 1.2], "size": [1.6, 0.6, 2.0]}, "desk": {"pos": [0.5, 0.36, 3.0], "size": [0.8, 0.72, 1.6], "top": 0.72},
        "monitor": {"pos": [0.2, 1.3, 3.0], "size": [0.9, 0.5, 0.05], "rot_y": 90}, "soundbar": {"pos": [2.5, 1.05, 4.05], "size": [0.6, 0.08, 0.1]},
        "radiator": {"pos": [2.5, 0.5, 3.9], "size": [1.4, 0.6, 0.1]},
    },
}


def box(c, s, inside=False, turned=False):
    """24 corners and 12 triangles. inside: seen from within, like a room."""
    s = (s[2], s[1], s[0]) if turned else s
    pos, nor, idx = [], [], []
    for axis in range(3):
        for sign in (-1, 1):
            u, v = [a for a in range(3) if a != axis]
            n, k = len(pos), sign * (-1 if inside else 1)
            for du, dv in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
                p = list(c); p[axis] += sign * s[axis] / 2; p[u] += du * s[u] / 2; p[v] += dv * s[v] / 2
                pos.append(p); nor.append([k if a == axis else 0 for a in range(3)])
            tri = [0, 1, 2, 0, 2, 3]
            idx += [n + t for t in (tri if (k > 0) == (axis != 1) else tri[::-1])]
    return pos, nor, idx


def glb(pieces, extras) -> bytes:
    """The parts of a .glb file the screens read: each piece's corners, which way they face, their colour and where their light is."""
    blob, views, acc, meshes, nodes = b"", [], [], [], []

    def add(rows, kind, code, fmt):
        nonlocal blob
        flat = [x for r in rows for x in (r if isinstance(r, (list, tuple)) else (r,))]
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(flat) * 4})
        acc.append({"bufferView": len(views) - 1, "componentType": code, "count": len(rows), "type": kind})
        blob += struct.pack(f"<{len(flat)}{fmt}", *flat)
        return len(acc) - 1
    for name, (pos, nor, idx), colour in pieces:
        n = len(pos)
        at = {"POSITION": add(pos, "VEC3", 5126, "f"), "NORMAL": add(nor, "VEC3", 5126, "f"), "TEXCOORD_0": add([[p[0], p[1]] for p in pos], "VEC2", 5126, "f"),
              "TEXCOORD_1": add([[0.5, 0.5]] * n, "VEC2", 5126, "f"), "COLOR_0": add([[*colour, 1]] * n, "VEC4", 5126, "f"), "_FIN": add([[0.2, 0, 0, 0]] * n, "VEC4", 5126, "f")}
        meshes.append({"primitives": [{"attributes": at, "indices": add(idx, "SCALAR", 5125, "I")}]})
        nodes.append({"name": name, "mesh": len(meshes) - 1, "translation": [0, 0, 0], "scale": [1, 1, 1]})
    j = json.dumps({"asset": {"version": "2.0"}, "nodes": nodes, "meshes": meshes, "accessors": acc, "bufferViews": views, "buffers": [{"byteLength": len(blob)}], "extras": extras}).encode()
    j += b" " * (-len(j) % 4)
    return struct.pack("<4sII", b"glTF", 2, 28 + len(j) + len(blob)) + struct.pack("<I4s", len(j), b"JSON") + j + struct.pack("<I4s", len(blob), b"BIN\0") + blob


def png(rgba, size=8) -> bytes:
    chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 6, 0, 0, 0)) + chunk(b"IDAT", zlib.compress((b"\0" + bytes(rgba) * size) * size)) + chunk(b"IEND", b"")


def write(out, room=ROOM):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    it, w, h, d = room["items"], 5, room["height"], 4
    part = lambda name, **kw: box(it[name]["pos"], it[name]["size"], **kw)
    lamp = room["ceiling_light"]["pos"]
    pieces = [("walls", box([w / 2, h / 2, d / 2], [w, h, d], inside=True), (0.75, 0.74, 0.7)), ("covers", part("bed"), (0.4, 0.42, 0.45)), ("desk", part("desk"), (0.3, 0.2, 0.12)),
              ("monitor", part("monitor", turned=True), (0.03, 0.03, 0.03)), ("monitor_screen", box([it["monitor"]["pos"][0] + 0.03, *it["monitor"]["pos"][1:]], [0.01, 0.48, 0.86]), (0, 0, 0)),
              ("soundbar", part("soundbar"), (0.05, 0.05, 0.05)), ("radiator", part("radiator"), (0.8, 0.8, 0.8)),
              ("lamp", box([lamp[0], lamp[1] + 0.15, lamp[2]], [0.2, 0.05, 0.2]), (0.9, 0.9, 0.9)), ("lamp_globe", box(lamp, [0.25, 0.25, 0.25]), (1, 1, 1))]
    (out / "room.glb").write_bytes(glb(pieces, {"light": {"lamp": 1, "window": 1, "screen": 1}, "lamp_at": lamp, "size": 8, "made_from": room}))
    (out / "room.json").write_text(json.dumps(room))
    (out / "light_lamp.png").write_bytes(png((150, 150, 150, 40)))
    (out / "light_rest.png").write_bytes(png((60, 60, 20, 255)))


if __name__ == "__main__":
    write(sys.argv[1])
