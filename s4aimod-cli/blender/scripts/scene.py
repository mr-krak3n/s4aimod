"""Runs INSIDE Blender (3.3 to 4.1): neutral mesh <-> .blend. Does not import s4aimod.

    blender --background ... --python scene.py -- job.json

The job is {"mode", "input", "output", "result"}; the response goes to the "result" file.
See «Blender script rules» in `.claude/docs/knowledge/knowledge-meshes.md`.

Data of its own in the .blend:
- scene `s4aimod_doc`: JSON with key, kind, lod, state and exported indices.
- object `s4aimod_index`, `s4aimod_name`, `s4aimod_info` (JSON: layers, normals, weights and
  the data of the unused vertices).
- corners `s4_vertex` (original vertex + 1), `s4_normal` (original normal) and `s4_baked`
  (the one Blender gave on export: if it has not changed, the original is returned).
- vertices `s4_point` (original vertex + 1 of those no triangle uses).
"""

import json
import math
import re
import sys

import bpy
from mathutils import Matrix, Vector

BONE = re.compile(r"0x[0-9a-fA-F]{1,8}\Z")


class SceneError(Exception):
    """The scene or the document are not usable."""


def flat(collection, attr, width, kind=float):
    out = [kind()] * (len(collection) * width)
    collection.foreach_get(attr, out)
    return out


def corner_normals(mesh):
    if bpy.app.version >= (4, 1, 0):  # in 4.0 `corner_normals` exists, but empty
        return flat(mesh.corner_normals, "vector", 3)
    mesh.calc_normals_split()
    return flat(mesh.loops, "normal", 3)


def to_blender(v):
    return (v[0], -v[2], v[1])


def to_game(v):
    return (v[0], v[2], -v[1])


def weight_table(g):
    """Per vertex, {bone: weight}."""
    n = len(g["positions"]) // 3
    if g.get("weights") is None:
        return [{} for _ in range(n)]
    names = []
    for b in g["bones"]:
        if not BONE.match(b):
            raise SceneError("grupo %d: nombre de hueso no válido: %s" % (g["index"], b))
        names.append("0x%08X" % int(b, 16))
    out = []
    for pairs in g["weights"]:
        w = {}
        for bone, value in pairs:
            if value > 0:
                w[names[bone]] = w.get(names[bone], 0) + value
        out.append(w)
    return out


# --- Neutral mesh -> .blend ---

def topology(g, weights):
    """(original vertex of each Blender vertex, faces, Blender vertex of the loose ones).

    Vertices with equal position and weights are merged. If a face would end up degenerate or repeated, it uses
    a copy («layer») of those vertices.
    """
    p, tris = g["positions"], g["triangles"]
    welds = {}
    weld = [welds.setdefault((tuple(p[3 * i:3 * i + 3]), tuple(sorted(weights[i].items()))), i)
            for i in range(len(p) // 3)]
    index, origin, faces, seen = {}, [], [], set()
    for t in range(0, len(tris), 3):
        keys = []
        for i in tris[t:t + 3]:
            layer = 0
            while (weld[i], layer) in keys:
                layer += 1
            keys.append((weld[i], layer))
        while frozenset(keys) in seen:
            keys = [(w, layer + 1) for w, layer in keys]
        seen.add(frozenset(keys))
        face = []
        for key in keys:
            if key not in index:
                index[key] = len(origin)
                origin.append(key[0])
            face.append(index[key])
        faces.append(face)
    used = set(tris)
    loose = {}
    for i in range(len(p) // 3):
        if i not in used:
            loose[i] = len(origin)
            origin.append(i)
    return origin, faces, loose


def make_object(g):
    n, tris = len(g["positions"]) // 3, g["triangles"]
    if len(g["uvs"]) > 8:
        raise SceneError("grupo %d: Blender admite como mucho 8 capas de UV" % g["index"])
    weights = weight_table(g)
    origin, faces, loose = topology(g, weights)
    positions, normals = g["positions"], g.get("normals")

    name = str(g.get("name") or "grupo %d" % g["index"])
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([to_blender(positions[3 * i:3 * i + 3]) for i in origin], [], faces)
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)

    if faces:
        for i, layer in enumerate(g["uvs"]):
            data = []
            for v in tris:
                data += (layer[2 * v], 1.0 - layer[2 * v + 1])
            mesh.uv_layers.new(name="UVMap%d" % i, do_init=False).data.foreach_set("uv", data)
        for i, layer in enumerate(g["colors"]):
            data = []
            for v in tris:
                data += layer[4 * v:4 * v + 4]
            mesh.color_attributes.new("Color%d" % i, "FLOAT_COLOR", "CORNER").data.foreach_set("color", data)
        mesh.attributes.new("s4_vertex", "INT", "CORNER").data.foreach_set("value", [v + 1 for v in tris])
        mesh.polygons.foreach_set("use_smooth", [True] * len(faces))

    if loose:
        data = [0] * len(origin)
        for i, v in loose.items():
            data[v] = i + 1
        mesh.attributes.new("s4_point", "INT", "POINT").data.foreach_set("value", data)

    if faces and normals is not None:
        corners = [to_blender(normals[3 * v:3 * v + 3]) for v in tris]
        if hasattr(mesh, "use_auto_smooth"):  # up to 4.0
            mesh.use_auto_smooth = True
            mesh.auto_smooth_angle = math.pi
        mesh.normals_split_custom_set(corners)
        baked = corner_normals(mesh)
        mesh.attributes.new("s4_normal", "FLOAT_VECTOR", "CORNER").data.foreach_set(
            "vector", [x for c in corners for x in c])
        mesh.attributes.new("s4_baked", "FLOAT_VECTOR", "CORNER").data.foreach_set("vector", baked)

    groups = {}
    for bone in g["bones"]:
        key = "0x%08X" % int(bone, 16) if BONE.match(bone) else None
        if key is None:
            raise SceneError("grupo %d: nombre de hueso no válido: %s" % (g["index"], bone))
        if key not in groups:
            groups[key] = obj.vertex_groups.new(name=key)
    batches = {}
    for v, i in enumerate(origin):
        for bone, value in weights[i].items():
            batches.setdefault((bone, value), []).append(v)
    for (bone, value), verts in batches.items():
        groups[bone].add(verts, value, "REPLACE")

    info = {"uvs": len(g["uvs"]), "colors": len(g["colors"]), "normals": normals is not None,
            "weights": g.get("weights") is not None,
            "loose": {str(i): {"normal": to_blender(normals[3 * i:3 * i + 3]) if normals is not None else None,
                               "uvs": [layer[2 * i:2 * i + 2] for layer in g["uvs"]],
                               "colors": [layer[4 * i:4 * i + 4] for layer in g["colors"]]} for i in loose}}
    obj["s4aimod_index"] = g["index"]
    obj["s4aimod_name"] = str(g.get("name") or "")
    obj["s4aimod_info"] = json.dumps(info)


def export(job):
    with open(job["input"], encoding="utf-8") as f:
        doc = json.load(f)
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for g in doc["groups"]:
        make_object(g)
    meta = {k: doc.get(k) for k in ("key", "kind", "lod", "state")}
    meta["groups"] = [g["index"] for g in doc["groups"]]
    bpy.context.scene["s4aimod_doc"] = json.dumps(meta)
    bpy.ops.wm.save_as_mainfile(filepath=job["output"], check_existing=False)
    return {}


# --- .blend -> neutral mesh ---

def near(a, b, tolerance):
    return all(abs(x - y) <= tolerance for x, y in zip(a, b))


class Vertex:
    """Output vertex: the corners that have turned out to be the same."""

    def __init__(self, pos, uvs, colors, weights):
        self.pos, self.uvs, self.colors, self.weights = pos, uvs, colors, weights
        # normals: the original unchanged ones, the new ones and those of faces with no area (unreliable)
        self.kept, self.strong, self.weak = [], [], []

    def matches(self, pos, uvs, colors, weights, normal, tolerance):
        return (near(self.pos, pos, 1e-5)
                and all(near(a, b, 1e-5) for a, b in zip(self.uvs, uvs))
                and all(near(a, b, 1e-3) for a, b in zip(self.colors, colors))
                and set(self.weights) == set(weights)
                and all(abs(self.weights[k] - weights[k]) <= 1e-3 for k in weights)
                and (normal is None or not (self.kept or self.strong)
                     or near((self.kept or self.strong)[0], normal, tolerance)))

    def normal(self):
        # if any corner keeps the original one, it wins: on odd meshes Blender does not reproduce its own
        found = self.kept or self.strong or self.weak
        if not found:
            return (0.0, 0.0, 0.0)
        if all(n == found[0] for n in found):
            return found[0]
        total = Vector((0.0, 0.0, 0.0))
        for n in found:
            total += Vector(n)
        return tuple(total.normalized())


def read_group(obj, mesh, warnings):
    index = obj["s4aimod_index"]
    try:
        info = json.loads(obj["s4aimod_info"])
        uv_count, color_count = info["uvs"], info["colors"]
        has_normals, has_weights, stored = info["normals"], info["weights"], info["loose"]
    except (KeyError, TypeError, ValueError):
        raise SceneError("el objeto «%s» ha perdido sus datos de s4aimod-cli" % obj.name) from None

    matrix = obj.matrix_world.copy()
    moved = matrix != Matrix.Identity(4)
    flipped = matrix.determinant() < 0
    normal_matrix = matrix.to_3x3().inverted_safe().transposed()

    def normal_out(n):
        if moved:
            n = tuple((normal_matrix @ Vector(n)).normalized())
        return to_game(n)

    bones, slot = [], {}
    for vg in obj.vertex_groups:
        if BONE.match(vg.name):
            name = "0x%08X" % int(vg.name, 16)
            if name not in bones:
                bones.append(name)
            slot[vg.index] = bones.index(name)
        else:
            warnings.append("«%s»: el grupo de vértices «%s» no es un hueso y se ignora" % (obj.name, vg.name))

    positions, weights = [], []
    for v in mesh.vertices:
        co = v.co
        positions.append(to_game(matrix @ co if moved else co))
        w = {}
        for element in v.groups:
            if element.group in slot and element.weight > 0:
                bone = slot[element.group]
                w[bone] = w.get(bone, 0.0) + element.weight
        weights.append(w)

    loop_count = len(mesh.loops)
    if loop_count:
        uv_count, color_count = len(mesh.uv_layers), len(mesh.color_attributes)
    uv_data = [flat(layer.data, "uv", 2) for layer in mesh.uv_layers] if loop_count else []
    color_data = [(flat(a.data, "color", 4), a.domain == "POINT") for a in mesh.color_attributes] \
        if loop_count else []
    loop_vertex = flat(mesh.loops, "vertex_index", 1, int)

    def attribute(name, field, width, domain, kind=float):
        a = mesh.attributes.get(name)
        if a is None or a.domain != domain or not len(a.data):
            return None
        return flat(a.data, field, width, kind)

    origin = attribute("s4_vertex", "value", 1, "CORNER", int)
    point = attribute("s4_point", "value", 1, "POINT", int)
    original = attribute("s4_normal", "vector", 3, "CORNER")
    baked = attribute("s4_baked", "vector", 3, "CORNER")
    current = corner_normals(mesh) if has_normals and loop_count else None

    triangles = []  # (loops, zero area)
    mesh.calc_loop_triangles()
    ngons = {}
    for t in mesh.loop_triangles:
        ngons.setdefault(t.polygon_index, []).append(tuple(t.loops))
    for i, poly in enumerate(mesh.polygons):
        start, flat_face = poly.loop_start, poly.area < 1e-12
        # a triangle is taken as is, so as not to depend on how Blender splits it
        found = [(start, start + 1, start + 2)] if poly.loop_total == 3 else ngons.get(i, [])
        for a, b, c in found:
            triangles.append(((a, c, b) if flipped else (a, b, c), flat_face))

    def corner(loop):
        v = loop_vertex[loop]
        uvs = [(d[2 * loop], 1.0 - d[2 * loop + 1]) for d in uv_data]
        colors = []
        for d, per_vertex in color_data:
            at = 4 * (v if per_vertex else loop)
            colors.append(tuple(min(1.0, max(0.0, x)) for x in d[at:at + 4]))
        normal, kept = None, False
        if current:
            normal = tuple(current[3 * loop:3 * loop + 3])
            if original and baked and near(normal, baked[3 * loop:3 * loop + 3], 2e-3):
                normal, kept = tuple(original[3 * loop:3 * loop + 3]), True
            normal = normal_out(normal)
        return v, positions[v], uvs, colors, weights[v], normal, kept

    def original_of(loop):
        oid = origin[loop] if origin else 0
        if oid <= 0 and point:
            oid = point[loop_vertex[loop]]
        return oid

    primary, extra = {}, []  # by original vertex; the rest
    by_origin, by_vertex, of_loop = {}, {}, {}

    def place(loop, flat_face, oid):
        v, pos, uvs, colors, w, normal, kept = corner(loop)
        check = None if flat_face else normal
        if oid > 0:
            # the same original vertex: only a really hard edge splits it
            candidates, tolerance = by_origin.get(oid, []), 0.5
        else:
            candidates, tolerance = by_vertex.get(v, []), 0.02
        for out in candidates:
            if out.matches(pos, uvs, colors, w, check, tolerance):
                break
        else:
            out = Vertex(pos, uvs, colors, w)
            if oid > 0 and oid not in primary:
                primary[oid] = out
            else:
                extra.append(out)
            if oid > 0:
                by_origin.setdefault(oid, []).append(out)
        if out not in by_vertex.setdefault(v, []):
            by_vertex[v].append(out)
        if normal is not None:
            (out.kept if kept else out.weak if flat_face else out.strong).append(normal)
        of_loop[loop] = out

    # first the original corners, so the new ones can join them
    for new in (False, True):
        for loops, flat_face in triangles:
            for loop in loops:
                oid = original_of(loop)
                if loop not in of_loop and (oid <= 0) == new:
                    place(loop, flat_face, oid)

    # vertices that never had triangles and still have none
    if point:
        used = set(loop_vertex)
        for v, oid in enumerate(point):
            data = stored.get(str(oid - 1))
            if v in used or data is None or oid in primary:
                continue
            uvs = (data["uvs"] + data["uvs"][:1] * uv_count)[:uv_count]
            colors = (data["colors"] + data["colors"][:1] * color_count)[:color_count]
            out = primary[oid] = Vertex(positions[v], uvs or [(0.0, 0.0)] * uv_count,
                                        colors or [(1.0, 1.0, 1.0, 1.0)] * color_count, weights[v])
            if data["normal"] is not None:
                out.strong.append(normal_out(data["normal"]))

    verts = [primary[k] for k in sorted(primary)] + extra
    number = {out: i for i, out in enumerate(verts)}
    if any(weights):
        has_weights = True
    return {"index": index, "name": obj.get("s4aimod_name", obj.name),
            "positions": [x for o in verts for x in o.pos],
            "normals": [x for o in verts for x in o.normal()] if has_normals else None,
            "uvs": [[x for o in verts for x in o.uvs[i]] for i in range(uv_count)],
            "colors": [[x for o in verts for x in o.colors[i]] for i in range(color_count)],
            "bones": bones,
            "weights": [[[b, w] for b, w in sorted(o.weights.items())] for o in verts] if has_weights else None,
            "triangles": [number[of_loop[loop]] for loops, _ in triangles for loop in loops]}


def import_(job):
    try:
        done = bpy.ops.wm.open_mainfile(filepath=job["input"], load_ui=False, use_scripts=False)
    except RuntimeError as e:
        raise SceneError("Blender no puede abrir el fichero: %s" % str(e).strip()) from None
    if "FINISHED" not in done:
        raise SceneError("Blender no puede abrir el fichero")
    if bpy.context.object is not None and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    scenes = [bpy.context.scene] + list(bpy.data.scenes)
    scene = next((s for s in scenes if "s4aimod_doc" in s), None)
    if scene is None:
        raise SceneError("este .blend no se creó con s4aimod-cli")
    meta = json.loads(scene["s4aimod_doc"])

    warnings, objects = [], {}
    for obj in scene.objects:
        if "s4aimod_index" not in obj:
            if obj.type == "MESH":
                warnings.append("«%s» no es un grupo de la malla y se ignora" % obj.name)
            continue
        index = obj["s4aimod_index"]
        if not isinstance(index, int):
            raise SceneError("«%s»: s4aimod_index no es un número" % obj.name)
        if obj.type != "MESH":
            raise SceneError("«%s» ya no es una malla" % obj.name)
        if index in objects:
            raise SceneError("«%s» y «%s» son del mismo grupo (%d): deja solo uno (une o borra el otro)"
                             % (objects[index].name, obj.name, index))
        objects[index] = obj
    for index in meta.get("groups", []):
        if index not in objects:
            warnings.append("falta el objeto del grupo %d: se queda como estaba" % index)

    # a hidden object is not evaluated: it is made visible (the file is not saved)
    shown = bpy.data.collections.new("s4aimod_import")
    scene.collection.children.link(shown)
    layer = scene.view_layers[0]
    for obj in objects.values():
        shown.objects.link(obj)
        obj.hide_viewport = False
    layer.update()
    for obj in objects.values():
        obj.hide_set(False, view_layer=layer)
    layer.update()
    depsgraph = layer.depsgraph
    depsgraph.update()

    groups = []
    for index in sorted(objects):
        evaluated = objects[index].evaluated_get(depsgraph)
        mesh = evaluated.to_mesh(preserve_all_data_layers=True, depsgraph=depsgraph)
        try:
            groups.append(read_group(evaluated, mesh, warnings))
        finally:
            evaluated.to_mesh_clear()
    doc = {"format": "s4aimod-mesh", "version": 1, "kind": meta.get("kind"), "key": meta.get("key"),
           "lod": meta.get("lod"), "state": meta.get("state"), "groups": groups}
    return {"doc": doc, "warnings": warnings}


def main():
    with open(sys.argv[sys.argv.index("--") + 1], encoding="utf-8") as f:
        job = json.load(f)
    try:
        result = {"export": export, "import": import_}[job["mode"]](job)
    except SceneError as e:
        result = {"error": str(e)}
    with open(job["result"], "w", encoding="utf-8") as f:
        json.dump(result, f)


main()
