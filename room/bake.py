"""Works the light out once and writes the finished room: room.glb, and two textures of light.

    light_lamp   what the lamp gives, as if it were plain white (red, green and blue)
    light_rest   red: the window. green: the wall screen. blue: how open each place is, for small moving lights

Both hold light arriving, not the colour of the surface: the page multiplies the first by the lamp's real colour, adds
the others in theirs, and then colours the surface. So one bake does for every lamp colour, and patterns stay sharp.
"""
from __future__ import annotations

import json
import struct
import time
from pathlib import Path

import bpy
import numpy as np

import build as bd
import scene

UNLIT = ("lamp_globe", "monitor_screen")        # these glow, or are drawn by the page
GAP = 3                                        # pixels between islands
LEAST = 2.0                                    # and no island smaller than this, or it would fall between them and get no light


def pack(w: np.ndarray, h: np.ndarray, size: int):
    """Put rectangles into a square, tallest first, in rows. None if they don't fit."""
    order = np.argsort(-h, kind="stable")
    x = np.zeros(len(w), int); y = np.zeros(len(w), int)
    rows = []                                                                 # [y, height, used width]
    top = 0
    for i in order:
        best = None
        for r in rows:
            if r[1] >= h[i] and size - r[2] >= w[i] and (best is None or r[1] < best[1]):
                best = r
                if r[1] == h[i]:
                    break
        if best is None:
            if top + h[i] > size or w[i] > size:
                return None
            best = [top, h[i], 0]
            rows.append(best)
            top += h[i]
        x[i], y[i] = best[2], best[0]
        best[2] += w[i]
    return x, y


def unwrap(U, I, D, size):
    """Lay every island out in the light texture at its own fineness, as large as will fit. Gives each point its place."""
    n = I.max() + 1
    lo, hi = np.full((n, 2), np.inf), np.full((n, 2), -np.inf)
    np.minimum.at(lo, I, U); np.maximum.at(hi, I, U)
    dens = np.zeros(n); dens[I] = D
    ext = (hi - lo) * dens[:, None]
    turn = ext[:, 1] > ext[:, 0]                                             # lie them down, so the rows pack tightly
    e = np.where(turn[:, None], ext[:, ::-1], ext)
    a, b, best = 20.0, 900.0, None
    for _ in range(18):                                                       # pixels to the metre
        s = (a + b) / 2
        w, h = (np.ceil(np.maximum(e[:, k] * s, LEAST)).astype(int) + 1 + 2 * GAP for k in (0, 1))
        got = pack(w, h, size) if (w * h).sum() < size * size else None
        if got:
            best, a = (s, *got), s
        else:
            b = s
    s, x, y = best
    q = (U - lo[I]) * D[:, None] * s
    q = np.where(turn[I][:, None], q[:, ::-1], q) * np.maximum(1, LEAST / np.maximum(e * s, 1e-6))[I]
    uv = (q + np.stack([x[I], y[I]], -1) + GAP + 0.5) / size
    print(f"  {n} islands at {s:.0f} pixels to the metre", flush=True)
    return uv


def bake(ob, size, spp, kind="DIFFUSE"):
    """Light arriving at every surface, straight and bounced."""
    im = bpy.data.images.new("light", size, size, alpha=True, float_buffer=True)
    im.colorspace_settings.name = "Non-Color"
    im.generated_color = (0, 0, 0, 0)
    ob.data.materials[0], ob.data.materials[1] = (scene.material(n, im, metal=False, cloth=n == "cloth") for n in ("bake", "cloth"))
    sc = bpy.context.scene
    sc.cycles.samples = spp
    sc.render.bake.margin, sc.render.bake.margin_type = 0, "EXTEND"
    bpy.ops.object.select_all(action="DESELECT")
    ob.select_set(True)
    bpy.context.view_layer.objects.active = ob
    t = time.time()
    if kind == "AO":
        bpy.ops.object.bake(type="AO", margin=0, use_clear=True)
    else:
        bpy.ops.object.bake(type="DIFFUSE", pass_filter={"DIRECT", "INDIRECT"}, margin=0, use_clear=True)
    px = np.empty(size * size * 4, np.float32)
    im.pixels.foreach_get(px)
    px = px.reshape(size, size, 4)
    print(f"  {kind} {spp} samples {time.time() - t:.0f} s", flush=True)
    bpy.data.images.remove(im)
    return px[..., :3].copy(), px[..., 3] > 0.5


def spread(a, on, steps=GAP + 2):
    """Carry each island's edge out into the gap round it, so nothing dark bleeds in."""
    a, on = a.copy(), on.copy()
    for _ in range(steps):
        tot, cnt = np.zeros_like(a), np.zeros(on.shape, np.float32)
        for dy, dx in ((0, 1), (0, -1), (1, 0), (-1, 0), (1, 1), (1, -1), (-1, 1), (-1, -1)):
            q, m = np.roll(a, (dy, dx), (0, 1)), np.roll(on, (dy, dx), (0, 1))
            tot += q * m[..., None]; cnt += m
        new = ~on & (cnt > 0)
        a[new] = tot[new] / cnt[new][:, None]
        on |= new
    return a


def denoise(a, out: Path):
    """Intel's denoiser, by way of Blender's compositor."""
    h, w = a.shape[:2]
    sc = bpy.data.scenes.new("clean")
    im = bpy.data.images.new("noisy", w, h, alpha=False, float_buffer=True)
    im.colorspace_settings.name = "Non-Color"
    px = np.ones((h, w, 4), np.float32); px[..., :3] = a
    im.pixels.foreach_set(px.ravel())
    im.update()
    tmp = out / "tmp-noisy.exr"
    im.filepath_raw, im.file_format = str(tmp), "OPEN_EXR"
    im.save()
    im.source = "FILE"
    sc.use_nodes = True
    t = sc.node_tree
    t.nodes.clear()
    i, d, c = t.nodes.new("CompositorNodeImage"), t.nodes.new("CompositorNodeDenoise"), t.nodes.new("CompositorNodeComposite")
    i.image, d.use_hdr = im, True
    t.links.new(i.outputs[0], d.inputs[0]); t.links.new(d.outputs[0], c.inputs[0])
    cam = bpy.data.objects.new("c", bpy.data.cameras.new("c"))
    sc.collection.objects.link(cam)
    sc.camera = cam
    r = sc.render
    r.engine, r.resolution_x, r.resolution_y, r.resolution_percentage = "CYCLES", w, h, 100
    r.image_settings.file_format, r.image_settings.color_depth, r.image_settings.color_mode = "OPEN_EXR", "32", "RGB"
    r.filepath, r.dither_intensity = str(out / "tmp-clean.exr"), 0
    r.threads_mode, r.threads = "FIXED", scene.CORES
    bpy.ops.render.render(write_still=True, scene=sc.name)
    res = bpy.data.images.load(str(out / "tmp-clean.exr"), check_existing=False)
    res.colorspace_settings.name = "Non-Color"
    q = np.empty(w * h * 4, np.float32)
    res.pixels.foreach_get(q)
    for x in (im, res):
        bpy.data.images.remove(x)
    bpy.data.scenes.remove(sc)
    for f in ("tmp-noisy.exr", "tmp-clean.exr"):
        (out / f).unlink(missing_ok=True)
    return np.maximum(q.reshape(h, w, 4)[..., :3], 0)


def unlit(nodes, lit, ao, size):
    """Names any part that no light can reach at all: nearly always a face the wrong way round, or two in the same place."""
    for n in lit:
        k = nodes[n]
        mid, isl = k["uv"][k["F"]].mean(1), k["I"][k["F"][:, 0]]               # the middle of each triangle: corners are often buried
        x, y = (np.clip((mid[:, i] * size).astype(int), 0, size - 1) for i in (0, 1))
        best = np.zeros(k["I"].max() + 1)
        np.maximum.at(best, isl, ao[y, x, 0])
        many = np.bincount(k["I"], minlength=len(best))
        span = np.linalg.norm([np.ptp(k["P"][k["I"] == i], axis=0) for i in range(len(many))], axis=1)
        dark = (best < 0.02) & (span > 0.06)
        if dark.any():
            print(f"  no light at all: {n}, {dark.sum()} of {len(many)} parts, up to {span[dark].max():.2f} m", flush=True)


def png(path: Path, a, top: float):
    """Save light as an ordinary picture: divided by top, square-rooted so the dark end keeps its steps, and dithered."""
    import PIL.Image
    v = np.sqrt(np.clip(a / top, 0, 1)) * 255
    rng = np.random.default_rng(1)
    v = np.clip(np.floor(v + rng.random(v.shape[:2])[..., None]), 0, 255).astype(np.uint8)
    PIL.Image.fromarray(v[::-1]).save(path, optimize=True)


def glb(path: Path, nodes: dict, extra: dict):
    """Write the pieces as one GLB. Numbers are packed small: places in 16 bits, directions in 16, colours in 8."""
    blob, views, accs, meshes, objs = bytearray(), [], [], [], []

    def put(arr, ctype, typ, norm=False, target=34962, lohi=None):
        while len(blob) % 4:
            blob.append(0)
        b = arr.tobytes()
        v = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(b), "target": target}
        if target == 34962:
            v["byteStride"] = arr.strides[0]
        views.append(v)
        blob.extend(b)
        a = {"bufferView": len(views) - 1, "componentType": ctype, "count": len(arr), "type": typ}
        if norm:
            a["normalized"] = True
        if lohi:
            a["min"], a["max"] = lohi
        accs.append(a)
        return len(accs) - 1
    for name, k in nodes.items():
        P = np.c_[k["P"][:, 0], k["P"][:, 2], -k["P"][:, 1]]                  # back to y up
        N = np.c_[k["N"][:, 0], k["N"][:, 2], -k["N"][:, 1]]
        lo, hi = P.min(0), P.max(0)
        c, s = (lo + hi) / 2, float(max((hi - lo).max() / 2, 1e-4))
        q = np.zeros((len(P), 4), np.int16); q[:, :3] = np.round((P - c) / s * 32767)
        n = np.zeros((len(P), 4), np.int16); n[:, :3] = np.round(N * 32767)
        L = np.clip(np.round(k["uv"] * 65535), 0, 65535).astype(np.uint16)
        T = np.clip(np.round(k["T"] * 4000), -32767, 32767).astype(np.int16)
        srgb = np.where(k["C"] <= 0.0031308, k["C"] * 12.92, 1.055 * np.power(np.maximum(k["C"], 1e-9), 1 / 2.4) - 0.055)
        col = np.zeros((len(P), 4), np.uint8); col[:, :3] = np.round(np.clip(srgb, 0, 1) * 255); col[:, 3] = np.round(k["S"][:, 0] * 255)
        fin = np.zeros((len(P), 4), np.uint8); fin[:, :3] = np.round(k["S"][:, 1:4] * np.array([255, 8, 255]))
        F = k["F"].astype(np.uint16 if len(P) < 65536 else np.uint32).reshape(-1, 1)
        prim = {"attributes": {"POSITION": put(q[:, :4], 5122, "VEC4", True), "NORMAL": put(n, 5122, "VEC4", True), "TEXCOORD_1": put(L, 5123, "VEC2", True),
                               "TEXCOORD_0": put(T, 5122, "VEC2"), "COLOR_0": put(col, 5121, "VEC4", True), "_FIN": put(fin, 5121, "VEC4")},
                "indices": put(F, 5123 if F.dtype == np.uint16 else 5125, "SCALAR", target=34963)}
        meshes.append({"name": name, "primitives": [prim]})
        objs.append({"name": name, "mesh": len(meshes) - 1, "translation": [round(float(v), 6) for v in c], "scale": [round(s, 7)] * 3})
    head = {"asset": {"version": "2.0", "generator": "sterling room"}, "scene": 0, "scenes": [{"nodes": list(range(len(objs)))}], "nodes": objs, "meshes": meshes,
            "accessors": accs, "bufferViews": views, "buffers": [{"byteLength": len(blob)}], "extras": extra}
    j = json.dumps(head, separators=(",", ":")).encode()
    j += b" " * (-len(j) % 4)
    blob += b"\0" * (-len(blob) % 4)
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(j) + 8 + len(blob)) + struct.pack("<I4s", len(j), b"JSON") + j + struct.pack("<I4s", len(blob), b"BIN\0") + bytes(blob))


def make(room, out: Path, args):
    """make ROOM OUT [size] [samples]"""
    size, spp = int(args[0]) if args else 2048, int(args[1]) if len(args) > 1 else 192
    t0 = time.time()
    soft = scene.covers(room, out)
    sc = scene.fresh()
    pieces = bd.build(room, soft)
    nodes = {n: scene.flatten(p) for n, p in pieces.items()}
    lit = [n for n in nodes if n not in UNLIT]
    U, D, I, at = [], [], [], 0
    for n in lit:
        k = nodes[n]
        U.append(k["U"]); D.append(k["D"]); I.append(k["I"] + at)
        at += k["I"].max() + 1
    uv = unwrap(np.concatenate(U), np.concatenate(I), np.concatenate(D), size)
    a = 0
    for n in nodes:
        m = len(nodes[n]["P"])
        if n in lit:
            nodes[n]["uv"] = uv[a:a + m]
            a += m
        else:
            nodes[n]["uv"] = np.zeros((m, 2))
    whole = {k: np.concatenate([nodes[n][k] for n in lit]) for k in "PNCS"}
    whole["C"] = np.maximum(whole["C"], 0.012)
    whole["F"] = np.concatenate([nodes[n]["F"] + o for n, o in zip(lit, np.cumsum([0] + [len(nodes[n]["P"]) for n in lit]))])
    ob = scene.mesh("room", whole, scene.material("bake", None, metal=False), np.concatenate([nodes[n]["uv"] for n in lit]))
    ob.data.materials.append(scene.material("cloth", None, metal=False))      # cloth has creases, which are slow to work out
    if len(ob.data.polygons) == len(whole["F"]):
        ob.data.polygons.foreach_set("material_index", np.isin(np.round(whole["S"][whole["F"][:, 0], 2] * 8), (1, 2)).astype(np.int32))
    L = scene.lights(room, (1, 1, 1), 22.0, (1, 0, 0), 1.3, (0, 1, 0), 0.9)
    sc.cycles.max_bounces, sc.cycles.diffuse_bounces = 7, 7
    sc.cycles.sample_clamp_indirect = 4
    top = {}

    def only(*on):
        for n, l in L.items():
            l.hide_render = n not in on
    only("lamp")
    lamp, on = bake(ob, size, spp) if "lamp" in L else (np.zeros((size, size, 3), np.float32), np.ones((size, size), bool))
    lamp = denoise(spread(lamp, on), out)
    only("window", "screen")
    rest, on2 = bake(ob, size, spp)
    rest = denoise(spread(rest, on2), out)
    only()
    sc.world.light_settings.distance = 0.35
    ao, on3 = bake(ob, size, max(spp // 4, 16), "AO")
    ao = denoise(spread(ao, on3), out)
    unlit(nodes, lit, ao, size)
    seen = on
    top["lamp"] = float(np.percentile(lamp[seen].max(-1), 99.5))
    top["window"], top["screen"] = (float(np.percentile(rest[seen][:, k], 99.5)) for k in (0, 1))
    png(out / "light_lamp.png", lamp, top["lamp"])
    png(out / "light_rest.png", np.stack([rest[..., 0] / top["window"], rest[..., 1] / top["screen"], np.clip(ao[..., 0], 0, 1)], -1), 1.0)
    np.savez_compressed(out / "light_raw.npz", lamp=lamp.astype(np.float16), rest=rest.astype(np.float16), ao=ao[..., 0].astype(np.float16), on=on)
    extra = {"light": top, "lamp_at": [round(float(v), 4) for v in _yup(bd.lamp_at(room))] if "ceiling_light" in room else None, "size": size, "made_from": room}
    glb(out / "room.glb", nodes, extra)
    print(f"made it in {time.time() - t0:.0f} s:", {p.name: f"{p.stat().st_size / 1e6:.1f} MB" for p in out.glob("*") if p.suffix in (".glb", ".png") and not p.name.startswith("look")}, "light", top, flush=True)


def _yup(p):
    return p[0], p[2], -p[1]
