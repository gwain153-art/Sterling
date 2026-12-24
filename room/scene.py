"""The Blender side: turns the pieces into a scene, takes test pictures, and works out the light."""
from __future__ import annotations

import math
import time

import bpy
import numpy as np

import build as bd

CORES = 4            # the box is also listening for its name while this runs


def flatten(piece) -> dict:
    """One piece as plain arrays, with every triangle wound to match the way its points face."""
    P, N, U, T, C, S, F, I, D = [], [], [], [], [], [], [], [], []
    at = isl = 0
    for g, fin, dens, colours in piece.parts:
        a, b, c = (g.p[g.f[:, k]] for k in range(3))
        fn = np.cross(b - a, c - a)
        size = np.linalg.norm(fn, axis=1)
        keep = size > 1e-13
        f = g.f[keep]
        wrong = (fn[keep] * g.n[f].sum(1)).sum(1) < 0
        f = np.where(wrong[:, None], f[:, ::-1], f)
        P.append(g.p); N.append(g.n); U.append(g.u); T.append(g.t); F.append(f + at)
        C.append(np.tile(fin.c, (len(g.p), 1)) if colours is None else colours)
        S.append(np.tile(fin.s, (len(g.p), 1)))
        I.append(g.isl + isl); D.append(np.full(len(g.p), dens))
        at += len(g.p); isl += int(g.isl.max()) + 1
    k = {n: np.concatenate(v) for n, v in zip("PNUTCSFID", (P, N, U, T, C, S, F, I, D))}
    n = np.linalg.norm(k["N"], axis=1, keepdims=True)
    k["N"] = k["N"] / np.maximum(n, 1e-9)
    return k


def material(name="all", image=None, metal=True, cloth=False):
    m = bpy.data.materials.get(name) or bpy.data.materials.new(name)
    m.use_nodes = True
    t = m.node_tree
    t.nodes.clear()
    o, b = t.nodes.new("ShaderNodeOutputMaterial"), t.nodes.new("ShaderNodeBsdfPrincipled")
    t.links.new(b.outputs[0], o.inputs[0])
    col, fin = t.nodes.new("ShaderNodeAttribute"), t.nodes.new("ShaderNodeAttribute")
    col.attribute_name, fin.attribute_name = "col", "fin"
    t.links.new(col.outputs["Color"], b.inputs["Base Color"])
    sep, inv = t.nodes.new("ShaderNodeSeparateColor"), t.nodes.new("ShaderNodeMath")
    t.links.new(fin.outputs["Color"], sep.inputs[0])
    inv.operation = "SUBTRACT"
    inv.inputs[0].default_value = 1.0
    t.links.new(sep.outputs[0], inv.inputs[1])
    t.links.new(inv.outputs[0], b.inputs["Roughness"])
    if metal:
        t.links.new(sep.outputs[1], b.inputs["Metallic"])
    if image:
        tex = t.nodes.new("ShaderNodeTexImage")
        tex.image = image
        uv = t.nodes.new("ShaderNodeUVMap")
        uv.uv_map = "light"
        t.links.new(uv.outputs[0], tex.inputs[0])
        t.nodes.active = tex
    if cloth:
        creases(t, sep.outputs[2], b)
    return m


def creases(t, kind, skin):
    """The small creases in cloth, too fine to build. They go into the light, so folds don't look like moulded plastic."""
    place = t.nodes.new("ShaderNodeNewGeometry")
    last = None
    for which, kinds, scale, stretch, detail, height in (("RIDGED_MULTIFRACTAL", 1, 5.5, (1.0, 0.45, 1.0), 5.0, 0.026), ("FBM", 1, 38.0, (1, 1, 1), 2.0, 0.004),
                                                          ("FBM", 2, 46.0, (1, 1, 1), 4.0, 0.012)):
        turn, tex, is_it, b = (t.nodes.new(f"ShaderNode{n}") for n in ("Mapping", "TexNoise", "Math", "Bump"))
        turn.inputs["Scale"].default_value, turn.inputs["Rotation"].default_value = stretch, (0.2, 0.1, 0.5)
        tex.noise_type = which
        tex.inputs["Scale"].default_value, tex.inputs["Detail"].default_value, tex.inputs["Distortion"].default_value = scale, detail, 0.9 if which != "FBM" else 0.2
        is_it.operation = "COMPARE"
        is_it.inputs[1].default_value, is_it.inputs[2].default_value = kinds / 8, 0.03
        b.inputs["Distance"].default_value = height
        t.links.new(place.outputs["Position"], turn.inputs[0]); t.links.new(turn.outputs[0], tex.inputs[0])
        t.links.new(kind, is_it.inputs[0]); t.links.new(is_it.outputs[0], b.inputs["Strength"]); t.links.new(tex.outputs[0], b.inputs["Height"])
        if last:
            t.links.new(last.outputs[0], b.inputs["Normal"])
        last = b
    t.links.new(last.outputs[0], skin.inputs["Normal"])


def mesh(name: str, k: dict, mat, uv=None, cloth=None):
    """Arrays into a Blender object. cloth: a second material, for the triangles that are cloth or fleece."""
    me = bpy.data.meshes.new(name)
    nv, nf = len(k["P"]), len(k["F"])
    me.vertices.add(nv); me.vertices.foreach_set("co", k["P"].astype(np.float32).ravel())
    me.loops.add(nf * 3); me.loops.foreach_set("vertex_index", k["F"].astype(np.int32).ravel())
    me.polygons.add(nf); me.polygons.foreach_set("loop_start", np.arange(0, nf * 3, 3, dtype=np.int32))
    me.polygons.foreach_set("use_smooth", np.ones(nf, bool))
    me.materials.append(mat)
    if cloth:                                                                 # before validate, which can drop a triangle
        me.materials.append(cloth)
        me.polygons.foreach_set("material_index", np.isin(np.round(k["S"][k["F"][:, 0], 2] * 8), (1, 2)).astype(np.int32))
    for a, v in (("col", k["C"]), ("fin", k["S"])):
        q = np.ones((nv, 4), np.float32)
        q[:, :min(v.shape[1], 4)] = v[:, :4]
        me.attributes.new(a, "FLOAT_COLOR", "POINT").data.foreach_set("color", q.ravel())
    if uv is not None:
        me.uv_layers.new(name="light").data.foreach_set("uv", uv[k["F"].ravel()].astype(np.float32).ravel())
    me.update()
    me.validate(clean_customdata=False)
    if len(me.polygons) == nf:
        me.normals_split_custom_set_from_vertices(k["N"].astype(np.float32))
    ob = bpy.data.objects.new(name, me)
    bpy.context.scene.collection.objects.link(ob)
    return ob


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    sc = bpy.context.scene
    sc.render.engine = "CYCLES"
    sc.cycles.device = "CPU"
    sc.render.threads_mode, sc.render.threads = "FIXED", CORES
    sc.world = bpy.data.worlds.new("w")
    sc.world.use_nodes = True
    sc.world.node_tree.nodes["Background"].inputs[0].default_value = (0, 0, 0, 1)
    sc.view_settings.view_transform = "AgX"
    return sc


def light(kind, name, at, power, colour=(1, 1, 1), size=(0.07,), aim=None):
    l = bpy.data.lights.new(name, kind)
    l.energy, l.color = power, colour
    if kind == "POINT":
        l.shadow_soft_size = size[0]
    else:
        l.shape, l.size, l.size_y = "RECTANGLE", size[0], size[1]
    o = bpy.data.objects.new(name, l)
    o.location = at
    if aim is not None:
        import mathutils
        o.rotation_euler = mathutils.Vector(aim).to_track_quat("-Z", "Y").to_euler()
    bpy.context.scene.collection.objects.link(o)
    return o


def lights(room, lamp=(1, 1, 1), power=22.0, window=(0.35, 0.5, 1.0), sky=1.3, screen=(0.85, 0.9, 1.0), glow=0.9):
    """The three things that can light the room."""
    out = {}
    if "ceiling_light" in room:
        out["lamp"] = light("POINT", "lamp", bd.lamp_at(room), power, lamp, (room["ceiling_light"].get("width", 0.15) / 2,))
    w = room.get("window")
    if w:
        lo, hi = w["y"][0] + 0.06, w.get("blind_bottom", w["y"][1]) - 0.01
        out["window"] = light("AREA", "window", (sum(w["x"]) / 2, -(w["glass_z"] - 0.13), (lo + hi) / 2), sky, window, (w["x"][1] - w["x"][0] - 0.12, hi - lo), (0, 1, -0.05))
    m = room["items"].get("monitor")
    if m:
        t = math.radians(m["rot_y"])
        f = (math.sin(t), -math.cos(t))
        x, y, z = m["pos"]
        out["screen"] = light("AREA", "screen", (x + f[0] * 0.03, -z + f[1] * 0.03, y), glow, screen, (m["size"][0] * 0.94, m["size"][1] * 0.9), (f[0], f[1], 0))
    return out


def camera(at, to, fov, w, h):
    import mathutils
    sc = bpy.context.scene
    c = bpy.data.cameras.new("cam")
    c.sensor_fit = "VERTICAL"
    c.angle = math.radians(fov)
    c.clip_start = 0.02
    o = bpy.data.objects.new("cam", c)
    o.location = (at[0], -at[2], at[1])
    d = mathutils.Vector((to[0] - at[0], -(to[2] - at[2]), to[1] - at[1]))
    o.rotation_euler = d.to_track_quat("-Z", "Y").to_euler()
    sc.collection.objects.link(o)
    sc.camera = o
    sc.render.resolution_x, sc.render.resolution_y = w, h


def look(room, out, args):
    """look ROOM OUT [name|fov|ax,ay,az|tx,ty,tz|hidden,pieces|WxH] ...   With no pictures asked for: the one the wall shows."""
    t0 = time.time()
    soft = covers(room, out)
    sc = fresh()
    mat = material()
    hid = set()
    pieces = bd.build(room, soft)
    tris = 0
    obs = {}
    for name, p in pieces.items():
        k = flatten(p)
        tris += len(k["F"])
        obs[name] = mesh(name, k, mat)
    glow = bpy.data.materials.new("glow"); glow.use_nodes = True
    if "lamp_globe" in obs:
        n = glow.node_tree.nodes; n.clear()
        e, o = n.new("ShaderNodeEmission"), n.new("ShaderNodeOutputMaterial")
        glow.node_tree.links.new(e.outputs[0], o.inputs[0])
        e.inputs[1].default_value = 40
        e.inputs[0].default_value = (1, 0.62, 0.3, 1)
        obs["lamp_globe"].data.materials[0] = glow
        obs["lamp_globe"].visible_shadow = obs["lamp_globe"].visible_diffuse = False
    lights(room, (1, 0.62, 0.3))
    print("built", len(pieces), "pieces", tris, "triangles in", round(time.time() - t0, 1), "s", flush=True)
    sc.cycles.samples, sc.cycles.use_denoising = 24, True
    sc.cycles.max_bounces = 6
    sc.view_settings.exposure = 0.6
    if not args:                                                       # from outside the nearest wall, as in web/shared/look.js
        xs, zs = zip(*room["outline"])
        put = lambda x, y, z: f"{min(xs) + (max(xs) - min(xs)) * x},{room['height'] * y},{min(zs) + (max(zs) - min(zs)) * z}"
        near = [n for n, o in obs.items() if n.startswith("wall_") and all(abs(v.co.y + min(zs)) < 0.02 for v in o.data.vertices)]
        args = [f"room|42|{put(0.536, 0.683, -0.526)}|{put(0.496, 0.493, 0.553)}|{','.join(near)}|1600x900"]
    for shot in args:
        v = shot.split("|")
        name, fov = v[0], float(v[1])
        at, to = ([float(q) for q in v[k].split(",")] for k in (2, 3))
        W, H = (int(q) for q in (v[5] if len(v) > 5 else "960x540").split("x"))
        hid = set(v[4].split(",")) if len(v) > 4 else set()
        for n, o in obs.items():
            o.visible_camera = n not in hid
        camera(at, to, fov, W, H)
        sc.render.image_settings.file_format = "PNG"
        sc.render.filepath = str(out / f"look_{name}.png")
        t = time.time()
        bpy.ops.render.render(write_still=True)
        print("shot", name, round(time.time() - t, 1), "s", flush=True)


def covers(room, out):
    import cloth
    return cloth.covers(room, out)


def drop(room, out, args):
    """drop ROOM OUT   just settle the covers"""
    covers(room, out)
